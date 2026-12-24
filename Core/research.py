"""Persistent research agenda. Expensive work runs outside SQLite transactions."""
from datetime import datetime
import hashlib
import json
import time
import secrets

from lab import now, number, find, valid, ACTIVE

PERIOD = 4*3600
MAX_ROUNDS = 8
MAX_QUEUE = 14
PUBLIC = ('simulation', 'audit', 'reading')


def iso(ts):
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec='seconds')


def new_thread(d, kind, title, reason, qid=None):
    r=d['research']
    t=dict(id=number(d),title=title,kind=kind,reason=reason,status='waiting',
           question_id=qid,updated=now(),next=title,posts=[],preferred=False,
           visits=0,last=0,exhausted=False,revision=0)
    r['threads'].append(t)
    return t


def initialize(lab):
    with lab.edit('personal') as d:
        if 'research' not in d:
            r=d['research']=dict(enabled=True,notify=True,active_id=None,threads=[],
                due=0,rounds=[],queue=[],running=None,message='',outreach=[],seen=[],last_read=0)
            first=new_thread(d,'simulation','提示完全准确，大家照着走还会排得更久吗？',
                '导航和食堂都有同一个小麻烦。是信息过期了，还是很多人同时采纳它，就足以让结果变差？我想把两件事拆开试。')
            new_thread(d,'audit','我为什么会把相似的词当成相同的机制？',
                '第一轮内置盲测里，我错过了一些真正的联系，也认错了另外一些。我想查清问题发生在选候选，还是在最后复核。')
            activate(r,first)
        r=d['research']
        # The server holds an exclusive DB lock. An interrupted request can be replayed once.
        if r['running']:
            job=r['running']
            r['running']=None
            if job['auto']:
                r['due']=0
            else:
                r['queue'].insert(0,job)


def activate(r,t):
    for old in r['threads']:
        if old['status']=='active':old['status']='waiting'
    t['status']='active'
    r['active_id']=t['id']


def invalidate(r,t):
    t['revision']+=1
    r['queue']=[x for x in r['queue'] if x['id']!=t['id']]
    if r.get('running') and r['running']['id']==t['id']:r['running']=None
    if r['active_id']==t['id']:r['active_id']=None


def sync(d,withdrawn=None):
    """Invalidate derived work when a source, including an ancestor, disappears."""
    r=d.get('research')
    if not r:return
    live={q['id']:q for q in d['questions']}
    for t in r['threads'][:]:
        if t['kind']!='question':continue
        q=live.get(t['question_id'])
        if not q:
            invalidate(r,t)
            r['threads'].remove(t)
            continue
        if withdrawn is not None:
            # The model may have used earlier observations in a later response.
            used=any(withdrawn in p.get('refs',[]) for p in t['posts'])
            if used:
                invalidate(r,t)
                t['posts']=[p for p in t['posts'] if p['kind']=='user']
                t.update(next=q['text'],last_input='',updated=now(),status='paused' if t['status']=='paused' else 'waiting')
        if q['status'] not in ACTIVE and t['status']!='paused':
            invalidate(r,t)
            t['status']='paused'


def view(d):
    r=d.get('research')
    if not r:return
    # d is a transient read snapshot.
    r['busy']=bool(r['running'] or r['queue'])
    r['next_at']=iso(max(time.time(),r['due'])) if r['enabled'] else ''
    r['threads'].sort(key=lambda t:(t['id']==r['active_id'],t['updated']),reverse=True)
    for t in r['threads']:
        for p in t['posts']:
            if p['kind']=='simulation' and 'means' in p.get('data',{}):
                p['means']=p['data']['means']
            p.pop('data',None)
    for k in ('running','queue','outreach','seen','rounds'):r.pop(k,None)


def add_post(d,t,kind,title,result,design='',limit='',next='',meaningful=False,url='',**extra):
    p=dict(id=number(d),created=now(),kind=kind,title=title,result=result,design=design,limit=limit,
           next=next,url=url,meaningful=bool(meaningful),read=not meaningful,**extra)
    t['posts'].insert(0,p)
    t['updated']=p['created']
    if next:t['next']=next
    return p


def queue(r,t,op='work'):
    if t['status']=='paused':raise ValueError('请先恢复这个研究方向')
    if len(r['queue'])>=MAX_QUEUE:raise ValueError('正在处理前面的研究，请稍后再试')
    if any(x and x['id']==t['id'] and x['op']==op for x in [r['running'],*r['queue']]):
        raise ValueError('这个问题正在处理，请等本轮完成')
    r['queue'].append(dict(id=t['id'],op=op,auto=False))


def act(d,body):
    if d['space']!='personal' or 'research' not in d:raise ValueError('请在我的研究中操作')
    r=d['research']; cmd=body.get('command'); i=body.get('id')
    if cmd in ('enabled','notify'):
        value=body.get('value')
        if type(value)!=bool:raise ValueError('开关无效')
        if r[cmd]!=value:r['muted_through']=d['seq']
        r[cmd]=value
        if cmd=='enabled':
            if not value and r['running'] and r['running']['auto']:r['running']=None
            if value:r['due']=0
        r['message']=''
        return dict(ok=True,message='设置已更新')
    if cmd=='follow':
        q=find(d['questions'],i)
        if q['status'] not in ACTIVE:raise ValueError('请先恢复原问题')
        t=next((v for v in r['threads'] if v['question_id']==i),None)
        if not t:
            t=new_thread(d,'question',q['title'],'来自你交给我的问题。我会对照原始记录、预测和后来补充的证据，材料不足时先等一等。',i)
        t['preferred']=True
        activate(r,t)
        queue(r,t)
        return dict(ok=True,id=t['id'],message='已加入我的研究方向')
    t=find(r['threads'],i if i is not None else r['active_id'])
    if cmd=='pause':
        invalidate(r,t)
        t.update(status='paused',updated=now(),preferred=False)
        t['quiet_through']=d['seq']
        msg='已暂停这个方向'
    elif cmd in ('prefer','resume'):
        if t['question_id'] and find(d['questions'],t['question_id'])['status'] not in ACTIVE:
            raise ValueError('原问题已暂停或归档，请先恢复原问题')
        t['preferred']=cmd=='prefer'
        activate(r,t)
        r['due']=min(time.time()+20,r['due'])
        msg='将优先研究这个方向' if cmd=='prefer' else '已恢复'
    elif cmd=='read':
        for p in t['posts']:p['read']=True
        msg='已读'
    elif cmd=='advance':
        queue(r,t)
        msg='已安排下一步'
    elif cmd=='reply':
        text=valid(body.get('text'),1000)
        queue(r,t,'reply')
        add_post(d,t,'user','我的回应',text)
        t['preferred']=True
        for p in t['posts']:p['read']=True
        msg='收到了，我会结合前面的记录想一想'
    else:raise ValueError('未知研究操作')
    r['message']=''
    return dict(ok=True,id=t['id'],message=msg)


def q_context(d,t):
    if not t['question_id']:return {},[]
    q=find(d['questions'],t['question_id'])
    facts={k:q.get(k) for k in ('text','h1','h2','test','prediction1','prediction2','inquiry')}
    events={e['id']:e for e in d['events']}
    links=[l for l in q['links'] if l['event_id'] in events and l['verdict']!='irrelevant'][:8]
    facts['记录']=[dict(类型='类比' if l['kind']=='analogy' else '直接材料',
                       内容=events[l['event_id']]['text'][:300],判断=l['verdict'],备注=l['note'][:150]) for l in links]
    return facts,[l['event_id'] for l in links]


def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def choose(d,stamp):
    r=d['research']
    # Directly observable disagreement and open tests beat repeated speculation.
    for q in d['questions']:
        if q['status'] not in ACTIVE or not q.get('test'):continue
        if any(x['question_id']==q['id'] for x in r['threads']):continue
        verdicts={l['verdict'] for l in q['links'] if l['kind']=='evidence'}
        if q['origin']=='auto' or {'supports1','supports2'}<=verdicts:
            new_thread(d,'question',q['title'],'这条观察产生了未解的问题，或两份直接证据指向不同解释，值得单独追踪。',q['id'])
            break
    options=[]
    for t in r['threads']:
        if t['status']=='paused':continue
        if t['kind']=='question':
            ctx,_=q_context(d,t)
            if t.get('last_input')==digest(ctx) or not ctx['test']:continue
            score=8+2*bool(ctx['记录'])
        elif t['kind']=='reading':
            if not t.get('review_source'):continue
            score=7
        else:
            if t['exhausted']:continue
            score=6 if t['kind']=='simulation' else 5
        score+=4*int(t.get('preferred',False))+int(t['id']==r['active_id'])
        # Give a promising line two consecutive attempts, then make room for others.
        score+=min(5,(stamp-t['last'])/(2*PERIOD)) if t['last'] else 3
        if r.get('streak')==1 and r.get('previous')==t['id']:score+=2
        if r.get('streak',0)>=2 and r.get('previous')==t['id']:score-=5
        options.append((score,-t['visits'],-t['id'],t))
    return max(options)[-1] if options else None


def claim(lab,stamp):
    with lab.edit('personal') as d:
        r=d.get('research')
        if not r or r['running']:return None
        if r['queue']:
            job=r['queue'].pop(0)
            t=find(r['threads'],job['id'])
        else:
            if not r['enabled'] or stamp<r['due']:return None
            r['rounds']=[x for x in r['rounds'] if stamp-x<86400]
            if len(r['rounds'])>=MAX_ROUNDS:
                r['due']=r['rounds'][0]+86401
                return None
            t=choose(d,stamp)
            if not t:
                r.update(due=stamp+PERIOD,message='在等新材料。下一轮会先看有没有反例或新的线索。')
                return None
            job=dict(id=t['id'],op='work',auto=True)
            r['rounds'].append(stamp)
            r['due']=stamp+(90 if sum(v['visits'] for v in r['threads'])==0 else PERIOD)
        job['token']=secrets.token_hex(12)
        job['revision']=t['revision']
        r['running']=job
        r['message']=''
        return d,t,job


def investigate(lab,d,t,job):
    kind=t['kind']
    if job['op']=='reply' or kind in ('question','reading'):
        context,refs=q_context(d,t)
        if job['op']!='reply' and kind=='reading' and not t.get('review_source'):return None
        if job['op']!='reply' and kind=='question' and t.get('last_input')==digest(context):
            return None
        prompt=dict(题目=t['title'],原始材料=context,目前追问=t['next'],上次讨论=[
            dict(类型=p['kind'],问题=p['title'],内容=p['result'][:420],方法=p['design'][:270],限制=p['limit'][:130]) for p in t['posts'][:6][::-1]])
        if job['op']=='reply':
            last_user=next(p['result'] for p in t['posts'] if p['kind']=='user')
            prompt.pop('目前追问')
            prompt['上次讨论']=[p for p in prompt['上次讨论'] if p['类型']!='reply' and p['类型']!='hypothesis']
            prompt['有依据的近期结果']=[dict(方法=p['design'][:240],观察=p['result'][:320]) for p in t['posts'] if p['kind'] in ('source','simulation','audit')][:2]
            prompt['本次提问']=last_user
        answer=lab.brain('discuss' if job['op']=='reply' else 'pursue',
                         text=json.dumps(prompt,ensure_ascii=False))
        return dict(kind='reply' if job['op']=='reply' else 'hypothesis',title=answer['title'],
                    design='本机模型根据现有记录提出，未增加独立证据。',result=answer['result'],
                    limit=answer['limit'],next=answer['next'],refs=refs,input_hash=digest(context))
    if t['exhausted']:return None
    prior=[{k:p[k] for k in ('key','title','design','result','limit','next','meaningful','data')}
           for p in reversed(t['posts']) if p['kind']==kind and 'key' in p]
    if kind=='simulation':
        from experiments import next_experiment
        result=next_experiment(prior)
    elif kind=='audit':
        from selfstudy import next_study
        result=next_study(prior)
    else:return None
    if not result or any(p['key']==result['key'] for p in prior):return None
    if not all(isinstance(result.get(k),str) and result[k].strip() for k in ('title','result','limit','design','key')):
        raise ValueError('实验记录不完整')
    return dict(result,kind=kind)


def pump(lab,stamp=None):
    stamp=time.time() if stamp is None else stamp
    item=claim(lab,stamp)
    if not item:return False
    d,t,job=item
    error=''
    try:
        outcome=investigate(lab,d,t,job)
        json.dumps(outcome,allow_nan=False)
    except Exception as exc:
        if lab.interrupt and lab.interrupt.is_set():return True
        error=str(exc)[:140] if isinstance(exc,RuntimeError) else '本轮研究没有完成，稍后可重试。'
        print('research:',job['op'],type(exc).__name__,flush=True)
        outcome=None
    with lab.edit('personal') as current:
        r=current['research']
        if (r.get('running') or {}).get('token')!=job['token']:return True
        r['running']=None
        thread=find(r['threads'],job['id'])
        if thread['status']=='paused' or thread['revision']!=job['revision']:return True
        if thread['question_id'] and q_context(current,thread)!=q_context(d,t):return True
        if thread['kind']=='reading' and job['op']=='work':
            old=[p['id'] for p in t['posts'] if p['kind']=='source']
            if old!=[p['id'] for p in thread['posts'] if p['kind']=='source']:return True
        if error:
            if job['op']=='reply':
                add_post(current,thread,'reply','这一次没有生成可靠回应',
                         '你的话已经保存。'+error,limit='这次没有新增证据。')
            r['message']=error
            if job['auto']:r['due']=stamp+3600
            return True
        if outcome is None:
            if thread['kind'] in ('simulation','audit'):
                thread.update(exhausted=True,status='waiting')
            else:thread['status']='waiting'
            if r['active_id']==thread['id']:r['active_id']=None
            r['message']='现有材料没有带来新判断。我会等新的证据。'
            return True
        if outcome['kind']=='hypothesis':
            thread['last_input']=outcome['input_hash']
            thread['review_source']=False
        if outcome.get('meaningful') and any(p['result']==outcome['result'] for p in thread['posts']):
            outcome['meaningful']=False
        add_post(current,thread,**outcome)
        thread['last']=stamp
        thread['visits']+=1
        r['streak']=r.get('streak',0)+1 if r.get('previous')==thread['id'] else 1
        r['previous']=thread['id']
        activate(r,thread)
        if outcome['kind'] in ('simulation','audit') and not outcome['next']:
            thread.update(exhausted=True,next='',status='finished')
            r['active_id']=None
        r['message']=''
    return True
