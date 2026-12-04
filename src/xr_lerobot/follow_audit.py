"""Bounded asynchronous diagnostic audit for non-recording source teleoperation."""
import copy,json,os,queue,threading

class DiagnosticAudit:
    def __init__(self,folder):
        self.folder=folder;self.queue=queue.Queue(256);self.failed=threading.Event();self.stop=threading.Event();self.error=None
        self.dropped=0
        self.thread=threading.Thread(target=self._write,daemon=True,name='follow-diagnostic-audit');self.thread.start()
    def append(self,value):
        if self.failed.is_set():raise OSError(self.error or '诊断日志写入失败')
        try:self.queue.put_nowait(copy.deepcopy(value))
        except queue.Full:self.dropped+=1
    def _write(self):
        try:
            self.folder.mkdir(exist_ok=True)
            with (self.folder/'accepted-actions.jsonl').open('a') as out:
                while not self.stop.is_set() or not self.queue.empty():
                    batch=[]
                    try:batch.append(self.queue.get(timeout=.05))
                    except queue.Empty:continue
                    while len(batch)<256:
                        try:batch.append(self.queue.get_nowait())
                        except queue.Empty:break
                    out.write(''.join(json.dumps(v,allow_nan=False)+'\n' for v in batch));out.flush();os.fsync(out.fileno())
        except Exception as exc:self.error=str(exc)[:300];self.failed.set()
    def close(self):
        self.stop.set();self.thread.join(2)
        if self.thread.is_alive():self.error='诊断日志刷新超时';self.failed.set()
        try:
            self.folder.mkdir(parents=True,exist_ok=True)
            (self.folder/'summary.json').write_text(json.dumps({'dropped':self.dropped},ensure_ascii=False))
        except Exception as exc:
            if not self.failed.is_set():self.error=str(exc)[:300];self.failed.set()
