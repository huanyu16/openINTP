"""A local Codex heartbeat can exchange public research only. No model calls or network I/O."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
from ipaddress import ip_address
from lab import Lab, valid, find
from research import PUBLIC, add_post, new_thread, digest
DATA=Path.home()/'Library'/'Application Support'/'openINTP'
STOP=DATA/'stopped'

LIMIT=86400
LINK='openintp://thread/'
PUBLIC_POSTS=('simulation','audit','source')


def database(path=None):
    # Do not construct Lab here, a live server may be processing a job.
    lab=object.__new__(Lab)
    lab.db=Path(path or DATA/'openintp.sqlite3')
    if not lab.db.is_file():raise ValueError('工作台尚未初始化')
    return lab


def canonical(url):
    u=urlsplit(valid(url,700))
    if (u.scheme!='https' or not u.hostname or '.' not in u.hostname
        or u.username or u.password or re.search(r'[\s\\<>]',url)
        or u.hostname.endswith(('.local','.internal')) or u.port not in (None,443)):
        raise ValueError('只接受公开 HTTPS 来源')
    host=u.hostname.lower().removeprefix('www.')
    host=host.rstrip('.')
    try:
        addr=ip_address(host)
    except ValueError:
        if not re.fullmatch(r'(?:[a-z0-9-]+\.)+[a-z]{2,}',host) or host.endswith(('.localhost','.local','.internal','.home','.lan','.test')):
            raise ValueError('需要公开域名')
    else:
        if not addr.is_global:raise ValueError('不接受本地或保留地址')
    path=u.path.rstrip('/')
    if host in ('arxiv.org','export.arxiv.org'):
        host='arxiv.org'
        path=re.sub(r'v\d+$','',path.replace('/pdf/','/abs/').removesuffix('.pdf'))
    params=sorted((k,v) for k,v in parse_qsl(u.query,keep_blank_values=True)
                  if not k.lower().startswith('utm_') and k.lower() not in ('fbclid','gclid'))
    return urlunsplit(('https',host,path,urlencode(params),''))


def eligible(r):
    return [t for t in r['threads'] if t['kind'] in PUBLIC and t['status']!='paused']


def public(p):
    return {k:p.get(k,'') for k in ('id','kind','title','design','result','limit','next','url','created')}


def snapshot(d,stamp=None):
    stamp=time.time() if stamp is None else stamp
    r=d['research']
    if not r['enabled']:return dict(enabled=False)
    rows=eligible(r)
    if not rows:return dict(enabled=True,topics=[],candidate=None)
    def freshness(t):
        return max([p['id'] for p in t['posts'] if p['kind']=='source'] or [0])
    def topic(t):
        posts=[public(p) for p in t['posts'] if p['kind'] in PUBLIC_POSTS]
        return dict(id=t['id'],title=t['title'],kind=t['kind'],preferred=t['preferred'],
            notes=posts[:3],last_source=freshness(t),finished=t['exhausted'])
    rows.sort(key=lambda t:(not t['preferred'],freshness(t),t['id']!=r['active_id']))
    recent=[x for x in r['outreach'] if stamp-x['time']<LIMIT]
    window=9<=datetime.fromtimestamp(stamp).hour<21
    can_notify=r['notify'] and window and not recent
    candidates=[]
    for t in rows:
        floor=max(t.get('sent_through',0),t.get('quiet_through',0),r.get('muted_through',0))
        pending=[p for p in t['posts'] if p['id']>floor and p['kind'] in PUBLIC_POSTS
            and p['meaningful'] and not p['read'] and stamp-datetime.fromisoformat(p['created']).timestamp()<3*LIMIT]
        if pending:
            p=pending[0]
            candidates.append(((int(t['preferred']),p['id']),dict(thread=t['id'],url=LINK+str(t['id']),
                                   title=t['title'],post=public(p))))
    candidate=max(candidates,key=lambda row:row[0])[1] if candidates and can_notify else None
    return dict(enabled=True,topics=[topic(t) for t in rows[:7]],candidate=candidate,
        may_research=stamp-r.get('last_read',0)>=6*3600,may_contact=can_notify,
        sources=[x['source'] for x in r['seen'][-80:]])


def publish(d,body,stamp=None):
    stamp=time.time() if stamp is None else stamp
    r=d['research']
    if not r['enabled']:raise ValueError('自主研究已停用')
    parent=find(eligible(r),body.get('thread'))
    if stamp-r['last_read']<6*3600:raise ValueError('已查过一轮资料，等待下次研究')
    url=valid(body.get('url'),700)
    src=canonical(url)
    fields={k:valid(body.get(k),n) for k,n in (
        ('title',140),('design',400),('result',500),('limit',300),('next',200))}
    if type(body.get('meaningful'))!=bool:raise ValueError('缺少是否值得主动提及的判断')
    key=digest(re.sub(r'\W+','',fields['result']).lower())
    if any(x['source']==src or x['key']==key for x in r['seen']):
        raise ValueError('已有这个来源或相同结论')
    t=parent
    if body.get('branch'):
        title=valid(body['branch'],120)
        if len([x for x in r['threads'] if x['kind']=='reading' and x['status']!='paused'])>=5:
            raise ValueError('开放的研读方向已足够，请继续当前题目')
        if any(x['title']==title for x in r['threads']):raise ValueError('已有相同研究题目')
        t=new_thread(d,'reading',title,'这个方向来自「'+parent['title']+'」。我想通过另一个场景找出解释失效的条件。')
        t['parent']=parent['id']
    p=add_post(d,t,'source',url=url,meaningful=body['meaningful'],**fields)
    t['review_source']=True
    r['seen'].append(dict(source=src,key=key))
    r['last_read']=stamp
    return dict(stored=p['id'],thread=t['id'],url=LINK+str(t['id']))


def mark(d,post_id,stamp=None):
    stamp=time.time() if stamp is None else stamp
    candidate=snapshot(d,stamp).get('candidate')
    if not candidate or candidate['post']['id']!=post_id:
        raise ValueError('候选已变更、已读、已被选取或处于免打扰时间')
    r=d['research']
    t=find(r['threads'],candidate['thread'])
    t['sent_through']=post_id
    r['outreach'].append(dict(time=stamp,thread=t['id'],post=post_id,status='selected'))
    return dict(selected=post_id,thread=t['id'])


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('operation',choices=('brief','publish','select'))
    ap.add_argument('id',type=int,nargs='?')
    args=ap.parse_args()
    if STOP.exists():
        print('{"enabled":false}')
        return
    lab=database()
    with lab.edit('personal',write=args.operation!='brief') as d:
        if args.operation=='brief':output=snapshot(d)
        elif args.operation=='publish':
            payload=json.loads(sys.stdin.read(16384))
            if not isinstance(payload,dict):raise ValueError('请传入一条结构化记录')
            output=publish(d,payload)
        else:output=mark(d,args.id)
    print(json.dumps(output,ensure_ascii=False,indent=2))
if __name__=='__main__':
    try:main()
    except (ValueError,KeyError) as exc:raise SystemExit(str(exc))
