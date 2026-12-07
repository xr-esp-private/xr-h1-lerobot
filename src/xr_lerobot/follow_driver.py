"""Shared joint validation, image processing, and software rehearsal backend."""
# 注意:driver_bridge 以 python -S 运行并导入本模块的vector——顶层只能用标准库,
# httpx/math/base64 等在需要它们的函数内延迟导入。
import json
import os
import shlex
from pathlib import Path
import select
import subprocess
import threading
import time
from .action_adapter import JOINT_NAMES, finite


def vector(values):
    if not isinstance(values,list) or len(values)!=14: raise ValueError("需要14维逻辑弧度")
    return list(map(finite,values))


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
    image='/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAoHBwgHBgoICAgLCgoLDhgQDg0NDh0VFhEYIx8lJCIfIiEmKzcvJik0KSEiMEExNDk7Pj4+JS5ESUM8SDc9Pjv/2wBDAQoLCw4NDhwQEBw7KCIoOzs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozv/wAARCAAIAAgDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwAooooA/9k='
    return {'position_rad':vector(q),'joint_names':JOINT_NAMES,'valid':True,
        'contract':FakeDriver().contract,'images':{c:image for c in cameras},'synthetic':True,
        # 16维策略的worker会从观测读取夹爪反馈(policy_schema.feedback);演练观测
        # 带合成夹爪字段,与FakeDriver.snapshot声明的能力保持一致。
        'gripper_opening':[.5,.5],'gripper_valid':[True,True],'gripper_feedback_age_s':[0.,0.]}


def _feed_frames(feed,names,timeout=.4,size=None):
    """Read raw frames; return their ages at the shared fetched instant."""
    out={}
    for name in names:
        fr=feed.frame(name,timeout=timeout)
        if not isinstance(fr,dict):return None
        jpeg=fr.get('jpeg')
        if not isinstance(jpeg,(bytes,bytearray)) or len(jpeg)>4*1024*1024 or not bytes(jpeg).startswith(b'\xff\xd8'):return None
        if not isinstance(fr.get('recv_mono'),(int,float)):return None
        out[name]={'jpeg':bytes(jpeg),'seq':fr.get('seq'),'recv_mono':fr['recv_mono'],'pipeline_s':float(fr.get('pipeline_s') or 0.)}
    fetched=time.monotonic()
    ages={n:max(0.,fetched-fr['recv_mono']+fr['pipeline_s']) for n,fr in out.items()}
    return out,ages


def _resize_jpeg(jpeg,size,strict=False):
    """缩放到模型输入尺寸(宽,高)再编码:跨网负载降6~8倍,且推理端免全幅解码。
    PIL缺失或解码失败时原样返回(不阻断观测)。"""
    try:
        from PIL import Image
        import io
        with Image.open(io.BytesIO(jpeg)) as im:
            if im.size==size:return jpeg
            # JPEG decoder downsamples before allocating a full-resolution RGB image.
            im.draft('RGB',size)
            im=im.convert('RGB').resize(size)
            out=io.BytesIO();im.save(out,format='JPEG',quality=85)
            return out.getvalue()
    except Exception as exc:
        if strict:raise ValueError('相机预览缩放失败，未发送原始大图') from exc
        return jpeg
