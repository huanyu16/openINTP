"""Private, framed local IPC. The Mac application owns both ends of the pipe."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bridge
from engine import Brain, MODEL
from lab import Lab
import research


class Desktop:
    def __init__(self, path, brain):
        self.lab = Lab(path, brain)
        self.wake = threading.Event()
        self.stop = threading.Event()
        self.lab.interrupt = self.stop
        research.initialize(self.lab)
        with self.lab.edit('personal') as d:
            if 'desktop' not in d:
                # Inherit research, never inherit consent to system notifications.
                d['desktop'] = dict(onboarded=False)
                d['research'].update(notify=False, muted_through=d['seq'])
                for t in d['research']['threads']:
                    if t['kind']=='simulation':
                        t['reason']=t['reason'].replace('上次聊到导航和食堂时，留下了一个疑问。','导航和食堂都有同一个小麻烦。')
        self.model = 'bundled' if all((MODEL/f).is_file() for f in
                                     ('model.safetensors','config.json','tokenizer.json')) else 'missing'

    def summary(self):
        with self.lab.edit('personal',False) as d:
            r=d['research']
            current=next((t for t in r['threads'] if t['id']==r['active_id']),None)
            pending=[(p['id'],t['id']) for t in r['threads'] if t['status']!='paused'
                     for p in t['posts'] if not p['read'] and p['meaningful']]
            candidate=bridge.snapshot(d).get('candidate') if d['desktop']['onboarded'] else None
            return dict(unread=len(pending), latest=max(pending)[1] if pending else None,
                        enabled=r['enabled'], notify=r['notify'], active=r['active_id'],
                        topic=('你的问题' if current['kind']=='question' else current['title']) if current else '', candidate=candidate,
                        onboarded=d['desktop']['onboarded'])

    def handle(self, req):
        op=req['op']
        if op=='summary':
            return self.summary()
        if op in ('export','state'):
            data=self.lab.state(req.get('space','personal'))
            prefs=data.pop('desktop',None)
            if op=='state':
                data['desktop']=dict(**prefs,version='0.4.1',model=self.model)
            return data
        if op=='onboarded':
            with self.lab.edit('personal') as d:d['desktop']['onboarded']=True
            return dict(ok=True)
        if op=='reserve':
            # Validate candidate and rate limit again inside the same transaction.
            with self.lab.edit('personal') as d:
                r=d['research']
                candidate=bridge.snapshot(d).get('candidate')
                if not candidate:raise ValueError('没有待发送的发现')
                thread=next(t for t in r['threads'] if t['id']==candidate['thread'])
                previous=thread.get('sent_through',0)
                result=bridge.mark(d,req['id'])
                r['outreach'][-1].update(previous=previous,status='scheduled')
                return result
        if op=='release':
            # A rejected OS request must not consume a daily reminder.
            with self.lab.edit('personal') as d:
                r=d['research']
                last=r['outreach'][-1] if r['outreach'] else {}
                if last.get('post')==req['id'] and last.get('status')=='scheduled':
                    for thread in r['threads']:
                        if thread['id']==last['thread'] and thread.get('sent_through')==req['id']:
                            thread['sent_through']=last['previous']
                    r['outreach'].pop()
                return dict(ok=True)
        if op=='setNotify':
            return self.lab.action(dict(space='personal',action='research',command='notify',value=req['enabled']))
        if op=='action':
            body=req['body']
            if not isinstance(body,dict) or body.get('command')=='notify':
                raise ValueError('请通过系统通知设置更改提醒')
            result=self.lab.action(body)
            self.wake.set()
            return result
        raise ValueError('无法识别的操作')

    def run(self):
        brain=self.lab.brain
        next_scan=0
        last_used=time.monotonic()
        while not self.stop.is_set():
            self.wake.clear()
            try:
                if self.lab.work_once() or research.pump(self.lab):
                    last_used=time.monotonic()
                    continue
                if time.monotonic()>=next_scan:
                    self.lab.tick()
                    next_scan=time.monotonic()+20
                if brain.process and time.monotonic()-last_used>600:
                    brain.stop()
                    brain.status='standby'
            except Exception as exc:
                print('Background work postponed:',type(exc).__name__,file=sys.stderr)
            self.wake.wait(4)


def main():
    os.umask(0o077)
    out=sys.stdout
    sys.stdout=sys.stderr
    parser=argparse.ArgumentParser()
    parser.add_argument('--data',required=True,type=Path)
    folder=parser.parse_args().data
    folder.mkdir(parents=True,exist_ok=True)
    lock=(folder/'desktop.lock').open('a')
    try:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit(73)
    brain=Brain()
    brain.status='standby'
    session=Desktop(folder/'openintp.sqlite3',brain)
    worker=threading.Thread(target=session.run,name='research',daemon=True)
    worker.start()
    try:
        for line in sys.stdin:
            rid=None
            try:
                req=json.loads(line)
                rid=req['rid']
                if req['op']=='shutdown':break
                response=session.handle(req)
            except (ValueError,RuntimeError) as exc:
                response=dict(error=str(exc)[:200])
            except Exception as exc:
                print('Request error:',type(exc).__name__,file=sys.stderr)
                response=dict(error='未能读取或保存本机记录，请稍后重试。')
            out.write(json.dumps(dict(rid=rid,result=response),ensure_ascii=False,allow_nan=False)+'\n')
            out.flush()
    finally:
        session.stop.set()
        session.wake.set()
        child=brain.process
        if child and child.poll() is None:child.terminate()
        worker.join(timeout=1.5)
        if not worker.is_alive():brain.stop()


if __name__=='__main__':
    main()
