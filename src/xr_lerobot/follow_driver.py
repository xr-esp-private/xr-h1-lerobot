"""Execution backends. Only SystemDriver may reach the existing Driver1 writer."""
import json
import select
import subprocess
import threading
import time
from .action_adapter import JOINT_NAMES, finite


def vector(values):
    if not isinstance(values,list) or len(values)!=14: raise ValueError("需要14维逻辑弧度")
    return list(map(finite,values))


class SystemDriver:
    def __init__(self,p):
        self.p=p;self.proc=None;self.lock=threading.RLock();self.err=None;self.closed=False

    def call(self,operation,timeout_s=3,**body):
        with self.lock:
            if self.closed:raise ValueError("Driver1桥接已关闭")
            if self.proc is None:
                self.err=(self.p.var/'logs/follow-bridge.log').open('a')
                self.proc=subprocess.Popen(['/usr/bin/python3',str(self.p.root/'tools/driver_bridge.py'),'serve'],
                    stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self.err,text=True,bufsize=1)
            if self.proc.poll() is not None: raise ValueError("Driver1桥接进程已退出")
            self.proc.stdin.write(json.dumps({'operation':operation,**body},allow_nan=False)+'\n');self.proc.stdin.flush()
            if not select.select([self.proc.stdout],[],[],timeout_s)[0]:
                self.close();raise ValueError("Driver1确认超时；由驱动watchdog结束")
            reply=json.loads(self.proc.stdout.readline())
            if not reply.get('ok'): raise ValueError(reply.get('error','Driver1拒绝'))
            return reply['result']

    def snapshot(self):return self.call('snapshot')
    def begin(self,sid,positions,velocity,ttl_ms,dynamic=False):return self.call('stream_begin',id=sid,positions=positions,velocity=velocity,ttl_ms=ttl_ms,dynamic=dynamic)
    def update(self,sid,seq,positions,velocities=None,gripper=None):
        body={'id':sid,'seq':seq,'positions':positions}
        if velocities is not None:body['velocities']=velocities
        if gripper is not None:body['gripper']=gripper
        return self.call('stream_update',**body)
    def finish(self,sid):return self.call('stream_finish',id=sid)
    def close(self):
        with self.lock:
            self.closed=True
            if self.proc:
                self.proc.terminate()
                try:self.proc.wait(3)
                except subprocess.TimeoutExpired:self.proc.kill();self.proc.wait()
                self.proc=None
            if self.err:self.err.close();self.err=None


class FakeDriver:
    """Deterministic logical driver for software rehearsal; never imports Gio/CAN."""
    def __init__(self,clock=time.monotonic):
        self.clock=clock;self.active=None;self.q=[0.]*14;self.target=self.q[:];self.at=clock();self.seq=0;self.gripper=[0.,0.];self.begins=0
        self.contract={'version':1,'robot_model':'xr-aih1','coordinate_space':'logical_joint','unit':'rad',
            'representation':'absolute','joint_names':JOINT_NAMES,'gripper':'separate_opening_0_1','calibration_sha256':'synthetic'}
    def _tick(self):
        now=self.clock();dt=max(0,min(now,self.deadline)-self.at) if self.active else 0
        for i in range(14):self.q[i]+=max(-self.velocity*dt,min(self.velocity*dt,self.target[i]-self.q[i])) if self.active else 0
        self.at=now
        if self.active and now>=self.deadline:self.active=None
    def snapshot(self):
        self._tick()
        return {'contract':self.contract,'position_rad':self.q[:],'valid':True,'feedback_age_s':0.,
            'stream_protocol':1,'stream_velocity_protocol':1,'stream_dynamic_protocol':1,'stream_gripper_protocol':1,
            'gripper_opening':list(self.gripper),
            'gripper_valid':[True,True],'gripper_feedback_age_s':[0.,0.],
            'joint_limits':[{'minimum_rad':-1.,'maximum_rad':1.} for _ in range(14)],'active_id':self.active,'stream_sequence':self.seq,'synthetic':True}
    def begin(self,sid,positions,velocity,ttl_ms,dynamic=False):
        self._tick()
        if self.active:raise ValueError('driver_busy')
        self.begins+=1
        q=vector(positions)
        if any(abs(v)>1 for v in q):raise ValueError('stream_target_invalid')
        if max(abs(a-b) for a,b in zip(q,self.q))>0.05:
            raise ValueError('stream_start_misaligned')  # 与原生一致：开流位置须在当前实际位置0.05rad内
        self.target=q;self.velocity=30. if dynamic else finite(velocity);self.active=sid;self.seq=0;self.ttl=ttl_ms/1000;self.deadline=self.clock()+self.ttl
        return {'accepted':True,'seq':0}
    def update(self,sid,seq,positions,velocities=None,gripper=None):
        if velocities is not None:vector(velocities)
        if gripper is not None:
            if not isinstance(gripper,list) or len(gripper)!=2:raise ValueError('爪子目标需左右各一项')
            self.gripper=[(-1. if g==-1 else min(1.,max(0.,finite(g)))) for g in gripper]
        self._tick();q=vector(positions)
        if self.active!=sid:raise ValueError('stream_not_active')
        if seq<self.seq or (seq==self.seq and q!=self.target):raise ValueError('stream_sequence_conflict')
        if any(abs(v)>1 for v in q):raise ValueError('synthetic_limit')
        if seq>self.seq:self.target=q;self.seq=seq;self.deadline=self.clock()+self.ttl
        return {'accepted':True,'seq':self.seq}
    def finish(self,sid):
        self._tick()
        if self.active==sid:self.active=None
        return {'accepted':True}
    def close(self):pass


def rehearsal_observation(q,cameras):
    image='/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wAARCABAAEADASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDxuiiitjIKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooA//9k='
    return {'position_rad':vector(q),'joint_names':JOINT_NAMES,'valid':True,
        'contract':FakeDriver().contract,'images':{c:image for c in cameras},'synthetic':True}
