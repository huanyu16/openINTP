"""Local event store and bounded curiosity scheduler. No I/O during inference transactions."""
import json, re, sqlite3, time
from datetime import datetime
from contextlib import contextmanager,closing
from pathlib import Path

SPACES=('personal',)
ACTIVE=('review','waiting')
def now(): return datetime.now().astimezone().isoformat(timespec='milliseconds')
def valid(t,maximum=1500,empty=False):
    if not isinstance(t,str) or len(t)>maximum or (not t.strip() and not empty) or '\x00' in t:raise ValueError('内容为空、包含不支持的字符或长度超限')
    return t.strip()
def key(t):return ''.join(t.split()).casefold()
def find(rows,id):
    for row in rows:
        if type(id) is int and row['id']==id:return row
    raise ValueError('找不到此条记录，请刷新')
def bylink(d,i):
    for q in d['questions']:
        for link in q['links']:
            if type(i) is int and link['id']==i:return q,link
    raise ValueError('关联已不可用')
def number(d):
    d['seq']+=1
    return d['seq']
def log(q,body,eid=None):
    q['updated']=now()
    q['history'].insert(0,dict(created=q['updated'],body=body,event_id=eid))
def status(q):
    if q['status'] in ACTIVE:
        q['status']='review' if any(l['verdict']=='pending' for l in q['links']) else 'waiting'
def enqueue(d,op,target,label):
    if len(d['jobs'])>=64:raise ValueError('队列已满，请先处理已有任务')
    d['jobs'].append(dict(id=number(d),op=op,target=target,label=label,status='queued',error='',created=now()))
def new_question(d,text,source,origin='user',parent=None,from_event=None):
    for q in d['questions']:
        if key(q['text'])==key(text):return q,False
    stamp=now()
    q=dict(id=number(d),text=text,source=source,origin=origin,parent_id=parent,from_event=from_event,created=stamp,updated=stamp,
           status='waiting',title=text[:64],cue='',h1='',h2='',prediction1='',prediction2='',test='',links=[],history=[])
    d['questions'].insert(0,q)
    log(q,{'user':'记录了原始问题','auto':'从观察中提出候选问题，仍需验证','branch':'从一条线索中拆出新问题'}[origin],from_event)
    enqueue(d,'question',q['id'],'整理问题与两种解释')
    return q,True

def new_link(d,q,e,mapping,limit,probe,quote,kind):
    if not quote or quote not in e['text']:return
    if any(l['event_id']==e['id'] for l in q['links']):return
    q['links'].insert(0,dict(id=number(d),event_id=e['id'],kind=kind,mapping=mapping,limit=limit,probe=probe,
                               quote=quote,verdict='pending',note='',created=now()))
    status(q)
    log(q,'收到直接材料，等待判断' if kind=='evidence' else '发现一个可能的类比，等待核对',e['id'])

WORDS={'useful':'有启发，保留线索','irrelevant':'排除这一关联','supports1':'倾向解释一','supports2':'倾向解释二','inconclusive':'暂不能区分'}

def progress(q):
    reviewed=[l for l in q['links'] if l['verdict'] in WORDS]
    if not reviewed:return None
    latest=max(reviewed,key=lambda l:(l.get('order',0),l.get('updated',l['created'])))
    direct=[l['verdict'] for l in reviewed if l['kind']=='evidence']
    a,b=direct.count('supports1'),direct.count('supports2')
    if a and b:summary=f'直接证据有分歧。你标记了 {a} 条支持 A，{b} 条支持 B，需要核对两次观察的条件。'
    elif a or b:summary=f'你标记了 {a or b} 条直接证据支持 {"A" if a else "B"}，另一种解释仍需检验。'
    elif direct:summary='你已看过直接材料，暂时没有选定支持哪种解释。'
    else:summary='目前只有你对类比的判断，原问题还缺少直接证据。'
    if latest['kind']=='analogy':summary+=('最近一条类比已排除。' if latest['verdict']=='irrelevant' else '最近一条类比被保留。')
    return dict(summary=summary,link_id=latest['id'],**latest.get('reflection',{}))

def depends_on(d,q,eid):
    if not q.get('parent_id'):return q.get('from_event')==eid
    index={item['id']:item for item in d['questions']}
    while q:
        if q.get('from_event')==eid:return True
        q=index.get(q.get('parent_id'))
    return False

def fresh(d,e):
    # Only compare unseen pairs. Never test a question on its own originating observation.
    return [q for q in d['questions'] if q['status'] in ACTIVE and q['cue'] and not depends_on(d,q,e['id'])
             and q['id'] not in e['checked'] and not any(l['event_id']==e['id'] for l in q['links'])]

def plan(d,manual):
    if any(j['op']=='review' and j['status']!='error' for j in d['jobs']):return False
    blocked={j['target'] for j in d['jobs'] if j['op']=='review'}
    choices=[]
    for e in d['events']:
        if not e['cue'] or e['target'] or e.get('detached') or e['id'] in blocked:continue
        cand=fresh(d,e)
        if cand:choices.append((min(q['updated'] for q in cand),len(e['checked']),e['id']))
    if not choices:return False
    target=min(choices)[-1]
    enqueue(d,'review',target,'复查旧材料与新问题' if manual else '空闲时复查旧材料')
    d['jobs'][-1]['background']=not manual
    return True

def deepen(d,q=None):
    """One counter-hypothesis per open question. A suggestion never creates descendants by itself."""
    pending={j['target'] for j in d['jobs'] if j['op']=='deepen'}
    choices=[r for r in ([q] if q else d['questions']) if r['status'] in ACTIVE and r['test']
             and (q or r['status']=='waiting') and not r.get('inquiry') and r['id'] not in pending]
    if not choices:return False
    chosen=min(choices,key=lambda r:(r['origin']=='auto',r['updated']))
    enqueue(d,'deepen',chosen['id'],'寻找两种解释可能都漏掉的条件')
    d['jobs'][-1]['background']=q is None
    return True

def attach(d,e,target):
    q=find(d['questions'],target)
    if depends_on(d,q,e['id']):raise ValueError('问题及其上游来源不能用来验证它自己')
    if any(l['event_id']==e['id'] and l['kind']=='analogy' for l in q['links']):raise ValueError('该材料已有类比记录，请提供原问题中的独立观察')
    if e.get('target') not in (None,target):raise ValueError('材料已指定到其他问题，请单独记录新的观察')
    e.update(target=target,detached=False)
    new_link(d,q,e,'你指定了这份材料与问题直接相关。','材料本身不能排除其他解释。',q['test'] or '比对两种解释的预期结果。',e['text'][:150],'evidence')

def withdraw(d,eid):
    e=find(d['events'],eid)
    d['events'].remove(e)
    # Remove dependent questions and their descendants, not just a badge.
    removed={q['id'] for q in d['questions'] if q.get('from_event')==eid}
    while True:
        old=len(removed)
        removed.update(q['id'] for q in d['questions'] if q['parent_id'] in removed)
        if old==len(removed):break
    removed.update(l['id'] for q in d['questions'] for l in q['links'] if l['event_id']==eid or q['id'] in removed)
    d['questions']=[q for q in d['questions'] if q['id'] not in removed]
    for q in d['questions']:
        before=len(q['links'])
        q['links']=[l for l in q['links'] if l['event_id']!=eid]
        q['history']=[h for h in q['history'] if h.get('event_id')!=eid]
        if len(q['links'])<before:
            status(q);log(q,'一份材料已撤回，相关判断已移除')
    for x in d['events']:
        if x['target'] in removed:x.update(target=None,detached=True)
        x['checked']=[i for i in x['checked'] if i not in removed]
    d['jobs']=[j for j in d['jobs'] if not (j['target']==eid or j['target'] in removed)]
    d['focus']=None
    d['notice']='材料及依赖它的线索和派生问题已撤回'

def blank(space):
    return dict(space=space,seq=0,auto=True,questions=[],events=[],jobs=[],notice='',
                revision=0,scans=[],last_scan=time.time())
class Lab:
    def __init__(self,db,brain):
        self.db=Path(db)
        self.brain=brain
        self.interrupt=None
        self.db.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(self.db)) as c,c:
            c.execute('CREATE TABLE IF NOT EXISTS workspaces (name TEXT PRIMARY KEY, body TEXT NOT NULL)')
            for s in SPACES:
                c.execute('INSERT OR IGNORE INTO workspaces VALUES (?,?)',(s,json.dumps(blank(s))))
        for s in SPACES:
            with self.edit(s) as d:
                for j in d['jobs']:
                    if j['status']=='running':j['status']='queued'
    @contextmanager
    def edit(self,space,write=True):
        if space not in SPACES:raise ValueError('找不到这个研究空间')
        with closing(sqlite3.connect(self.db,timeout=5)) as c,c:
            c.execute('PRAGMA secure_delete=ON')
            if write:c.execute('BEGIN IMMEDIATE')
            original=c.execute('SELECT body FROM workspaces WHERE name=?',(space,)).fetchone()[0]
            d=json.loads(original)
            yield d
            if write and d!=json.loads(original):
                d['revision']+=1
                c.execute('UPDATE workspaces SET body=? WHERE name=?',(json.dumps(d,ensure_ascii=False),space))
    def state(self,space):
        with self.edit(space,False) as d:
            for q in d['questions']:q['next']=progress(q)
            if 'research' in d:
                from research import view
                view(d)
            d['model']=self.brain.status
            if d['model']=='offline':d['focus']=None;d['notice']=self.brain.error or '模型离线，已保存资料'
            return d
    def action(self,body):
        if not isinstance(body,dict):raise ValueError('请求格式错误')
        a=body.get('action')
        i=body.get('id')
        result={'ok':True}
        with self.edit(body.get('space')) as d:
            if a=='quick':
                from research import act
                q,added=new_question(d,valid(body.get('text')),'快速提问')
                thread=next((t for t in d.get('research',{}).get('threads',[]) if t['question_id']==q['id']),None)
                if thread:return dict(ok=True,id=thread['id'],message='已打开原来的研究')
                return act(d,dict(command='follow',id=q['id']))
            if a=='research':
                from research import act
                return act(d,body)
            if a=='add':
                t=valid(body.get('text'))
                src=valid(body.get('source',''),180,True) or '手动录入'
                kind=body.get('kind')
                if kind=='question':
                    q,added=new_question(d,t,src)
                    result.update(id=q['id'],message='正在整理问题' if added else '相同问题已存在')
                elif kind=='event':
                    target=body.get('question_id')
                    if target is not None and find(d['questions'],target)['status'] not in ACTIVE:raise ValueError('请先恢复问题')
                    e=next((r for r in d['events'] if key(t)==key(r['text'])),None)
                    if not e:
                        e=dict(id=number(d),text=t,source=src,created=now(),target=target,cue='',checked=[],quote='')
                        d['events'].insert(0,e)
                        enqueue(d,'observe',e['id'],'提取观察和检索线索')
                        result['message']='已保存，正在研究'
                    else:result['message']='相同材料已记录，不重复计算'
                    if target:
                        if find(d['questions'],target).get('from_event')==e['id']:raise ValueError('不能用问题的来源验证它自己')
                        attach(d,e,target)
                    result.update(id=e['id'])
                else:raise ValueError('请选择问题或材料')
            elif a=='status':
                q=find(d['questions'],i)
                st=body.get('status')
                if st not in ('paused','closed','waiting'):raise ValueError('未知状态')
                q['status']=st;status(q)
                if st not in ACTIVE:
                    d['jobs']=[j for j in d['jobs'] if not (j['op']=='deepen' and j['target']==i)]
                log(q,{'paused':'暂停追踪','closed':'已结束追踪','waiting':'恢复追踪'}[st])
            elif a=='feedback':
                q,l=bylink(d,i)
                v=body.get('verdict')
                words=WORDS
                if v in ('supports1','supports2') and not (q['h1'] and q['h2']):raise ValueError('请先等待两种假设生成')
                if v not in words or (l['kind']!='evidence' and v not in ('useful','irrelevant')):raise ValueError('类比不能验证原假设')
                note=valid(body.get('note',''),600,True)
                if (v,note)!=(l['verdict'],l['note']):
                    l.update(verdict=v,note=note,updated=now(),order=number(d))
                    l.pop('reflection',None)
                    d['jobs']=[j for j in d['jobs'] if not (j['op']=='reflect' and j['target']==i)]
                    if q['status'] in ACTIVE and len(d['jobs'])<64:
                        enqueue(d,'reflect',i,'根据判断，整理下一次要留意的现象')
                    if d.get('focus')==q['id']:d.update(focus=None,notice='')
                    status(q);log(q,'你的判断 · '+words[v]+(' · '+note if note else ''),l['event_id'])
            elif a=='deepen':
                q=find(d['questions'],i)
                result['message']='已安排追问' if deepen(d,q) else '这条问题暂时无需再次追问'
            elif a=='fork':
                q=find(d['questions'],i)
                if not q.get('inquiry'):raise ValueError('还没有可供追问的内容')
                child,added=new_question(d,valid(body.get('text')),'追问分支','branch',i)
                if added:log(q,'从两种解释以外的可能性提出新问题')
                result.update(id=child['id'],message='已创建分支' if added else '相同问题已存在')
            elif a=='branch':
                q,l=bylink(d,i)
                child,added=new_question(d,valid(body.get('text')),'线索分支','branch',q['id'],l['event_id'])
                if added:log(q,'从这条线索拆出一个独立问题',l['event_id'])
                result.update(id=child['id'],message='已创建分支' if added else '相同问题已存在')
            elif a=='withdraw':withdraw(d,i)
            elif a=='review':
                result['message']='已安排一次复查' if plan(d,True) else '暂时没有未比较的材料和问题'
                d['focus']=None;d['notice']=result['message']
            elif a=='retry':
                j=find(d['jobs'],i)
                if j['status']!='error':raise ValueError('该任务没有失败')
                j.update(status='queued',error='')
            elif a=='auto':
                if type(body.get('enabled')) is not bool:raise ValueError('无效的开关')
                d['auto']=body['enabled']
                if not d['auto']:
                    d['jobs']=[j for j in d['jobs'] if not j.get('background')]
            else: raise ValueError('未知操作')
            if 'research' in d and a in ('withdraw','status'):
                from research import sync
                sync(d, i if a=='withdraw' else None)
        return result
    def tick(self):
        stamp=time.time()
        for s in SPACES:
            with self.edit(s) as d:
                if not d['auto'] or any(j['status']!='error' for j in d['jobs']) or len(d['jobs'])>=64 or stamp-d['last_scan']<600:continue
                d['scans']=[x for x in d['scans'] if stamp-x<86400]
                d['last_scan']=stamp
                if len(d['scans'])<6 and (plan(d,False) or deepen(d)):d['scans'].append(stamp)
    def run(self,d,j):
        if j['op']=='deepen':
            q=find(d['questions'],j['target'])
            return self.brain('deepen',problem=q['text'],hypotheses='A '+q['h1']+' / B '+q['h2'],test=q['test'])
        if j['op']=='question':
            q=find(d['questions'],j['target'])
            text=q['text']
            if q.get('parent_id'):
                parent=find(d['questions'],q['parent_id'])
                text+='\n父问题，仅提供场景，聚焦首行追问：'+parent['text'][:450]
            if q.get('from_event'):
                src=find(d['events'],q['from_event'])
                text+='\n提出问题的背景材料（不能用于验证）：'+src['text'][:550]
            return {'draft':self.brain('question',text=text)}
        if j['op']=='reflect':
            q,l=bylink(d,j['target'])
            e=find(d['events'],l['event_id'])
            return self.brain('reflect',problem=q['text'],hypotheses='A '+q['h1']+' / B '+q['h2'],
                              observation=e['text'],kind='跨领域类比' if l['kind']=='analogy' else '指定的直接材料',
                              judgment=WORDS[l['verdict']]+' '+l['note'])
        e=find(d['events'],j['target'])
        r={}
        if j['op']=='observe':
            r['obs']=self.brain('observe',text=e['text'])
            e.update(cue=r['obs']['cue'])
        if e['target'] or e.get('detached'):return r
        items=sorted(fresh(d,e),key=lambda q:(q['origin']=='auto',q['updated']))[:8]
        if not items:return r
        qs=[{k:q[k] for k in ('title','text','cue')} for q in items]
        # A new watch can affect the supplementary ranking prompt only, never the source text.
        for row,q in zip(qs,items):
            watch=(progress(q) or {}).get('watch')
            if watch:row['cue']=q['cue'][:44]+' 留意 '+watch[:60]
        r['watches']={q['id']:progress(q) for q in items}
        v=self.brain('route',questions=qs,text=e['text'],cue=e['cue'])
        q=items[v['index']]
        r.update(checked=[q['id'] for q in items],candidate=q['id'])
        if v['admit']:
            m=self.brain('connect',question={k:q[k] for k in ('title','text','cue','test','h1','h2','prediction1','prediction2')},event={'text':e['text'],'cue':e['cue']})
            if m.get('related') and m.get('quote') and m['quote'] in e['text']:r['match']=m
        return r
    def commit(self,d,j,r):
        if j['op']=='deepen':
            q=find(d['questions'],j['target'])
            if q['status'] in ACTIVE:
                q['inquiry']=dict(created=now(),**{k:r[k] for k in ('gap','signal','question')})
                log(q,'模型提出了一个可能被两种解释共同忽略的条件')
                d.update(focus=q['id'],notice='有一条新追问，看看两种解释可能漏掉了什么')
            return
        if j['op']=='reflect':
            q,l=bylink(d,j['target'])
            if q['status'] in ACTIVE:l['reflection']={k:r[k] for k in ('watch','caution','question')}
            return
        if j['op']=='question':
            q=find(d['questions'],j['target'])
            q.update({k:r['draft'][k] for k in ('title','h1','h2','cue','test','prediction1','prediction2')})
            for t in d.get('research',{}).get('threads',[]):
                if t['question_id']==q['id']:t['title']=q['title']
            log(q,'本地模型提出两个待验证解释，已记录各自的预测')
            return
        e=find(d['events'],j['target'])
        if 'obs' in r:
            o=r['obs'];e.update(cue=o['cue'],quote=o.get('quote',''))
        live={q['id']:q for q in d['questions'] if q['status'] in ACTIVE}
        if any(i not in live or progress(live[i])!=old for i,old in r.get('watches',{}).items()):
            # Source withdrawal, pause or new feedback invalidates the in-flight ranking.
            return
        e['checked'].extend(k for k in r.get('checked',[]) if k in live and k not in e['checked'])
        if e['target'] or e.get('detached'):return
        if 'match' in r and r['candidate'] in live:
            m=r['match']
            new_link(d,live[r['candidate']],e,m['mapping'],m['limit'],m['probe'],m['quote'],'analogy')
            d['focus']=r['candidate']
            d['notice']='发现一条候选联系，等待你核对'
        else:
            d['focus']=None
            d['notice']='未发现足够可靠的关联，保留材料等待后续线索'
            idea=r.get('obs',{}).get('question','')
            # Do not turn ordinary updates into unlimited speculation.
            anomaly=re.search(r'却|反而|仍|没[有能]|相反|不同|但是|然而|冲突|差异|不一致|异常|矛盾|未能|不符|下降|降低|减少|涨|退回|[？?]',e['text'])
            if d['auto'] and idea and anomaly and e['quote'] and e['quote'] in e['text'] and len(d['jobs'])<63:
                if sum(q['origin']=='auto' and q['created'][:10]==now()[:10] for q in d['questions'])<4:
                    q,created=new_question(d,idea,'由观察生成','auto',None,e['id'])
                    if created:d.update(focus=q['id'],notice='从新观察中提出了一个待研究的问题')
    def work_once(self):
        for s in SPACES:
            with self.edit(s) as d:
                j=next((x for x in d['jobs'] if x['status']=='queued'),None)
                if j:j.update(status='running')
            if not j:continue
            try:
                r=self.run(d,j)
                with self.edit(s) as current:
                    if not any(x['id']==j['id'] for x in current['jobs']):return True
                    self.commit(current,j,r)
                    current['jobs']=[x for x in current['jobs'] if x['id']!=j['id']]
            except Exception as exc:
                if self.interrupt and self.interrupt.is_set():return True
                with self.edit(s) as current:
                    for job in current['jobs']:
                        if j['id']==job['id']:
                            job.update(status='error',error=str(exc)[:160] if isinstance(exc,RuntimeError) else '处理异常，请重试')
            return True
        return False
