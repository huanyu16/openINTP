"""Isolated line protocol for a single on-device MLX worker."""
import json, os, subprocess, sys, threading, select, time
from pathlib import Path
ROOT=Path(__file__).resolve().parent
PY=Path(sys.executable)
MODEL=ROOT.parent/'Model'

class Brain:
    def __init__(self):
        self.lock=threading.Lock()
        self.process=None
        self.status='loading'
        self.error=''
    def start(self):
        if not PY.is_file() or not (MODEL/'model.safetensors').is_file():
            raise RuntimeError('本地模型未连接，请检查应用包是否完整。')
        env={k:v for k,v in os.environ.items() if k in ('HOME','PATH','TMPDIR','LANG','USER','LOGNAME','LC_ALL')}
        env.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',TOKENIZERS_PARALLELISM='false',HF_HUB_DISABLE_TELEMETRY='1',DO_NOT_TRACK='1')
        self.process=subprocess.Popen([str(PY),'-I','-B','-u',str(ROOT/'brain.py'),'--model',str(MODEL)],cwd=ROOT,
             env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,encoding='utf-8',bufsize=1)
    def stop(self):
        p=self.process
        if p:
            if p.poll() is None:
                p.terminate()
                try:p.wait(4)
                except subprocess.TimeoutExpired:p.kill();p.wait()
            p.stdin.close();p.stdout.close()
        self.process=None
    def __call__(self,op,**data):
        with self.lock:
            try:
                if self.process is None or self.process.poll() is not None:
                    self.status='loading'
                    self.stop();self.start()
                p=self.process
                self.status='busy' if op!='ping' else 'loading'
                p.stdin.write(json.dumps(dict(op=op,**data),ensure_ascii=False)+'\n')
                p.stdin.flush()
                if not select.select([p.stdout],[],[],140)[0]:
                    self.stop(); raise RuntimeError('本地模型超时，已停止本次推理。')
                line=p.stdout.readline()
                if not line:raise RuntimeError('本地模型中断，请检查可用内存或重新打开应用。')
                result=json.loads(line)
                if result.get('error') and (op=='ping' or result.get('offline')):
                    raise RuntimeError('本地模型不可用。'+str(result['error'])[:125])
                self.status='ready'; self.error=''
            except Exception as ex:
                self.stop();self.status='offline'
                self.error=str(ex) if isinstance(ex,RuntimeError) else '本地推理进程不可用'
                raise RuntimeError(self.error) from ex
            if result.get('error'):raise RuntimeError('本地推理未完成。'+str(result['error'])[:140])
            return result
