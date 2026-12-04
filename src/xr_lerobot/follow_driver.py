"""Execution backends. Only SystemDriver may reach the existing 官方网关 writer."""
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


class SystemDriver:
    def __init__(self,p):
        self.p=p;self.proc=None;self.lock=threading.RLock();self.err=None;self.closed=False

    def call(self,operation,timeout_s=3,**body):
        with self.lock:
            if self.closed:raise ValueError("官方网关桥接已关闭")
            if self.proc is None:
                self.err=(self.p.var/'logs/follow-bridge.log').open('a')
                setup=Path(os.environ.get('XR_GATEWAY_SETUP',self.p.config.get('gateway_ros_setup','/opt/xrlab/ros2/current/ros2/setup.bash')))
                if not setup.is_file():raise ValueError('缺少网关ROS环境，请配置gateway_ros_setup或XR_GATEWAY_SETUP')
                command='source /opt/ros/jazzy/setup.bash && source /opt/wlab/robot/setup.bash && source '+shlex.quote(str(setup))+' && exec /usr/bin/python3 '+shlex.quote(str(self.p.root/'tools/driver_bridge.py'))+' serve --ready-handshake'
                env={**os.environ,'ROS_DOMAIN_ID':'0','RMW_IMPLEMENTATION':'rmw_zenoh_cpp'}
                env.pop('CYCLONEDDS_URI',None)
                self.proc=subprocess.Popen(['/bin/bash','-c',command],env=env,
                    stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self.err,text=True,bufsize=1)
                try:
                    if not select.select([self.proc.stdout],[],[],15.)[0]:
                        raise ValueError("官方网关 ROS worker 启动超时")
                    if json.loads(self.proc.stdout.readline()) != {'ready': True}:
                        raise ValueError("官方网关 ROS worker 启动确认无效")
                except Exception:
                    self.close()
                    raise
            if self.proc.poll() is not None: raise ValueError("官方网关桥接进程已退出")
            self.proc.stdin.write(json.dumps({'operation':operation,**body},allow_nan=False)+'\n');self.proc.stdin.flush()
            if not select.select([self.proc.stdout],[],[],timeout_s)[0]:
                self.close();raise ValueError("官方网关确认超时；由驱动watchdog结束")
            reply=json.loads(self.proc.stdout.readline())
            if not reply.get('ok'): raise ValueError(reply.get('error','官方网关拒绝'))
            return reply['result']

    def snapshot(self):return self.call('snapshot')
    def streaming_snapshot(self):return self.call('snapshot',prefer_cached=True)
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
    image='/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAoHBwgHBgoICAgLCgoLDhgQDg0NDh0VFhEYIx8lJCIfIiEmKzcvJik0KSEiMEExNDk7Pj4+JS5ESUM8SDc9Pjv/2wBDAQoLCw4NDhwQEBw7KCIoOzs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozv/wAARCAAIAAgDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwAooooA/9k='
    return {'position_rad':vector(q),'joint_names':JOINT_NAMES,'valid':True,
        'contract':FakeDriver().contract,'images':{c:image for c in cameras},'synthetic':True,
        # 16维策略的worker会从观测读取夹爪反馈(policy_schema.feedback);演练观测
        # 带合成夹爪字段,与FakeDriver.snapshot声明的能力保持一致。
        'gripper_opening':[.5,.5],'gripper_valid':[True,True],'gripper_feedback_age_s':[0.,0.]}


def lift_state(p):
    """Read the whole-robot lift height from the console; 1s cache, absent on failure.

    2026-10-27 用户要求：升降高度影响抓取几何，必须随采集起点绑定。
    """
    import httpx,math
    cached=getattr(p,'_lift_cache',None)
    now=time.monotonic()
    if cached and now-cached[0]<1.:return cached[1]
    value={}
    try:
        with httpx.Client(base_url=p.config.get('console_url','http://127.0.0.1:8088'),timeout=2,trust_env=False) as client:
            data=client.get('/api/lift/status').json()
        position=data.get('position_m')
        if isinstance(position,(int,float)) and math.isfinite(position):
            value={'lift_position_m':float(position),
                'lift_fresh':bool(data.get('fresh') and data.get('received'))}
    except Exception:
        value={}
    p._lift_cache=(now,value)
    return value


def head_state(p):
    """Read the whole-robot head pan/tilt from the console; 1s cache, absent on failure.

    2026-10-29 用户要求：头部角度是采集初始环境的一部分，随起点记录并在
    启用时恢复（固定环境，不入训练数据）。
    """
    import httpx
    cached=getattr(p,'_head_cache',None)
    now=time.monotonic()
    if cached and now-cached[0]<1.:return cached[1]
    value={}
    try:
        with httpx.Client(base_url=p.config.get('console_url','http://127.0.0.1:8088'),timeout=2,trust_env=False) as client:
            data=client.get('/api/body/head/status').json()
        pitch=data.get('pitch_deg');yaw=data.get('yaw_deg')
        if isinstance(pitch,(int,float)) and isinstance(yaw,(int,float)):
            value={'head_pitch_deg':float(pitch),'head_yaw_deg':float(yaw),
                'head_fresh':bool(data.get('fresh')),'head_commands_enabled':bool(data.get('commands_enabled'))}
    except Exception:
        value={}
    p._head_cache=(now,value)
    return value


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


def _read_camera_frames(p,names):
    """One camera source for inference and preview, including idle resubscription."""
    import httpx
    from .camera_feed import ensure
    feed=ensure(p)
    if feed is not None:
        feed.last_observation_at=time.monotonic()
        got=_feed_frames(feed,names)
        # A disabled subscriber retains old frames. A nonempty stale cache is
        # just as unready as an empty cache and must reopen the subscription.
        if got is None or any(age>.2 for age in got[1].values()):
            feed.set_subscription(True,cameras=names)
            for attempt in range(12):
                got=_feed_frames(feed,names)
                if got is not None and all(age<=.2 for age in got[1].values()):break
                time.sleep(.05)
        if got is not None and all(age<=.2 for age in got[1].values()):
            frames,ages=got
            return frames,ages,time.monotonic(),'ros'
    frames={};ages={}
    with httpx.Client(base_url=p.config.get('console_url','http://127.0.0.1:8088'),timeout=1,trust_env=False) as client:
        for name in names:
            before=time.monotonic();response=client.get('/api/cameras/'+name+'/frame.jpg');response.raise_for_status()
            age=float(response.headers['X-XR-Frame-Age'])+time.monotonic()-before
            if age<0 or age>.2 or len(response.content)>4*1024*1024 or not response.content.startswith(b'\xff\xd8'):
                raise ValueError('相机缓存陈旧/格式错误')
            frames[name]={'jpeg':bytes(response.content),'seq':response.headers.get('X-XR-Frame-Sequence')}
            ages[name]=(age,time.monotonic())
    fetched=time.monotonic()
    return frames,{n:age+fetched-at for n,(age,at) in ages.items()},fetched,'http'


def hardware_observation(p,names,size=None):
    """Real state and images; preview uses the same camera source, never a second stack."""
    started=time.monotonic()
    frames,ages,fetched,transport=_read_camera_frames(p,names)
    # P0(wsl-closed-loop-next-plan): 保留每路源帧序号，供入模记录与新鲜度核验
    seqs={n:fr.get('seq') for n,fr in frames.items()}
    return _finish_observation(p,{n:fr['jpeg'] for n,fr in frames.items()},ages,fetched,started,transport,size,seqs)


def camera_preview(p,name,size=(480,360)):
    """Bound the preview payload on the collector before crossing the network."""
    if name not in ('left','right','head'):raise ValueError('相机名称错误')
    if size not in ((480,360),(640,480)):raise ValueError('预览尺寸仅支持480x360或640x480')
    frames,ages,fetched,transport=_read_camera_frames(p,[name])
    jpeg=_resize_jpeg(frames[name]['jpeg'],size,strict=True)
    return jpeg,{'Cache-Control':'no-store','X-XR-Frame-Age':str(ages[name]+time.monotonic()-fetched),
        'X-XR-Frame-Sequence':str(frames[name].get('seq') or ''),'X-XR-Preview-Source':transport}


def _finish_observation(p,images,ages,fetched,started,transport,size,image_seq=None):
    """Process images concurrently, then sample current joints/grippers once.

    Image age includes processing and state-read latency; gripper age only includes
    time since its actual feedback, never the processing of an earlier image.
    """
    import base64
    from concurrent.futures import ThreadPoolExecutor
    if size is not None:
        with ThreadPoolExecutor(max_workers=len(images),thread_name_prefix='observation-image') as pool:
            encoded=list(pool.map(lambda jpeg:_resize_jpeg(jpeg,size),images.values()))
        images=dict(zip(images,encoded))
    images={n:base64.b64encode(jpeg).decode() for n,jpeg in images.items()}
    processed=time.monotonic()
    with p.lock:
        driver=getattr(p,'observation_driver',None)
        if driver is None:
            driver=SystemDriver(p);p.observation_driver=driver
        try:state=driver.snapshot()
        except Exception:
            driver.close();p.observation_driver=None
            raise
    now=time.monotonic()
    # The bridge stamp is taken immediately before GetState on this same host.
    # This excludes process startup, which happens before feedback is sampled.
    read_elapsed=now-processed
    state_age_elapsed=max(0.,now-state.get('snapshot_monotonic_s',processed))
    state['feedback_age_s']=state.get('feedback_age_s',-1)+state_age_elapsed
    if state.get('gripper_feedback_age_s') is not None:
        state['gripper_feedback_age_s']=[v+state_age_elapsed if isinstance(v,(int,float)) else None for v in state['gripper_feedback_age_s']]
        state['gripper_source_feedback_age_s']=list(state['gripper_feedback_age_s'])
    final_ages={n:age+now-fetched for n,age in ages.items()}
    if not state.get('valid') or not 0<=state['feedback_age_s']<=1.:raise ValueError('关节反馈陈旧')
    if any(not 0<=a<=1. for a in final_ages.values()):raise ValueError('相机观测处理超时，图像年龄超过1秒')
    state.update(images=images,image_seq=image_seq or {},image_age_s=final_ages,image_source_age_s=ages,
        observation_elapsed_s=now-started,observation_transport=transport,
        image_processing_s=processed-fetched,state_read_s=read_elapsed,
        image_state_skew_s=max(final_ages.values())+state['feedback_age_s'])
    return state
