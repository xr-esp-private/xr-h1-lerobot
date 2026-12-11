"""Trainer-local H1 capture over the manufacturer's wired ROS topics."""
import os
import threading
import time

from .action_adapter import JOINT_NAMES, finite
from .artifacts import safe_id
from .follow_driver import vector


def direct_enabled(p):
    return p.config.get('ros_direct_wired') is True or bool(p.config.get('ros_direct_robot_ip'))


def device_id(p):
    return safe_id(p.config.get('ros_direct_device_id','wired-h1'))


def validate_target(p,did):
    if safe_id(did)!=device_id(p):raise ValueError('请选择本机配置的原厂有线整机')


class WiredDriver:
    def __init__(self,p):
        self.p=p
        self.ros=p.ros_transport
        self.generation=None
        self.sid=None

    def snapshot(self):
        raw=self.ros.wired_snapshot()
        aux=self.ros.wired_aux_snapshot()
        graph=self.ros.wired_status()
        return {**(raw or {}),**aux,'valid':raw is not None,
                'position_rad':raw['position_rad'] if raw else None,
                'feedback_age_s':raw['feedback_age_s'] if raw else None,
                'active_id':graph.get('active_id'),
                'contract':{'version':1,'robot_model':'xr-aih1','coordinate_space':'vendor_joint','unit':'rad',
                            'representation':'absolute','joint_names':JOINT_NAMES,'gripper':'separate_opening_0_1'},
                'stream_protocol':int(graph.get('commands_ready',False)),
                'stream_dynamic_protocol':int(graph.get('commands_ready',False)),
                'stream_velocity_protocol':0,'control_mode':'position','velocity_feedforward':False,
                'stream_gripper_protocol':int(graph.get('gripper_ready',False))}

    def begin(self,sid,positions,velocity,ttl_ms,dynamic=False):
        if self.p.config.get('allow_hardware_execution') is not True:
            raise ValueError('有线直连尚未允许真机执行')
        generation=self.ros.ensure_wired(device_id(self.p),commands=True)
        self.sid=sid
        self.generation=generation
        self.ros.wired_exchange('wired_begin',{'id':sid,'position_rad':vector(positions),
                                             'sent_at':time.monotonic()},generation=generation)

    def update(self,sid,seq,positions,velocities=None,gripper=None):
        if any(g!=-1. for g in (gripper or [])) and not self.ros.wired_status().get('gripper_ready'):
            raise ValueError('原厂夹爪订阅端未就绪')
        payload={'id':sid,'seq':seq,'position_rad':vector(positions),'gripper':gripper or [-1.,-1.],
                 'sent_at':time.monotonic()}
        if velocities is not None:
            payload['velocity_rad_s']=vector(velocities)
        result=self.ros.wired_exchange('wired_target',payload,generation=self.generation)
        if result.get('delivery')!='published' or result.get('seq')!=seq:
            raise ValueError('未确认本地 ROS 发布')
        return {'accepted':True,'seq':seq,'delivery':'published',
                'published_position_rad':vector(result['position_rad']),'diagnostics':result.get('diagnostics')}

    def finish(self,sid):
        if self.sid!=sid:return
        try:self.ros.wired_exchange('wired_stop',{'id':sid},generation=self.generation)
        finally:self.sid=None

    def close(self):
        if self.sid is not None:self.finish(self.sid)


def capture_engine(p):
    with p.lock:
        if getattr(p,'wired_execution',None) is None:
            from .follow_execution import Execution
            p.wired_execution=Execution(p,factory=lambda:WiredDriver(p),recorder_factory=direct_recorder)
        return p.wired_execution


def direct_recorder(p,session,snapshot):
    from .action_recording import ActionRecorder
    feed=getattr(p,'wired_camera_feed',None)
    if not feed or not feed.ready:
        raise ValueError('原厂 ROS 相机订阅未就绪')
    return ActionRecorder(p,session,snapshot,ros_feed=feed)


def camera_feed(p):
    from .camera_feed import CameraFeed
    with p.lock:
        if getattr(p,'wired_camera_feed',None) is None:
            p.wired_camera_feed=CameraFeed(p,wired=True)
        feed=p.wired_camera_feed
    feed.start()
    return feed


class WiredTarget:
    """Expose the existing capture operations in-process, with no remote API."""
    def __init__(self,p,did):
        validate_target(p,did)
        self.p=p
        self.did=did
        self.engine=capture_engine(p)
        self.preparation_stop=threading.Event()
        self.preparation_done=threading.Event()
        self.preparation_done.set()
        self.preparation_id=None

    def driver_state(self):
        return WiredDriver(self.p).snapshot()

    motion_state=driver_state

    def observation(self,cameras,size=None):
        """Local Zenoh JPEG plus wired joint feedback. Inference stays on this PC."""
        import base64
        from .follow_driver import _feed_frames,_resize_jpeg
        if not cameras or any(name not in ('left','right','head') for name in cameras):
            raise ValueError('相机名称错误')
        feed=camera_feed(self.p)
        if not feed.ready:raise ValueError('原厂 ROS 相机订阅未就绪')
        feed.set_subscription(True,cameras=cameras)
        got=None
        for _ in range(12):
            got=_feed_frames(feed,cameras)
            if got is not None and all(age<=.2 for age in got[1].values()):break
            time.sleep(.05)
        if got is None or any(age>.2 for age in got[1].values()):
            raise ValueError('相机缓存陈旧')
        frames,ages=got
        fetched=time.monotonic()
        images={name:frame['jpeg'] for name,frame in frames.items()}
        if size is not None:
            images={name:_resize_jpeg(jpeg,size) for name,jpeg in images.items()}
        state=self.driver_state()
        now=time.monotonic()
        if not state.get('valid') or not isinstance(state.get('feedback_age_s'),(int,float)) or not 0<=state['feedback_age_s']<=1.:
            raise ValueError('关节反馈陈旧')
        final_ages={name:age+now-fetched for name,age in ages.items()}
        if state.get('gripper_feedback_age_s') is not None:
            state['gripper_source_feedback_age_s']=list(state['gripper_feedback_age_s'])
        state.update(images={name:base64.b64encode(jpeg).decode() for name,jpeg in images.items()},
                     image_seq={name:frame.get('seq') for name,frame in frames.items()},
                     image_age_s=final_ages,image_source_age_s=ages,
                     observation_elapsed_s=now-fetched,observation_transport='wired',
                     image_processing_s=now-fetched,state_read_s=0.,
                     image_state_skew_s=max(final_ages.values())+state['feedback_age_s'])
        return state

    def body_restore(self,body):
        return self.restore_body({'confirm':True,**body})

    def cancel_preparation(self,rid):
        return self.call('robot-park-stop',{'request_id':rid})

    def return_safe(self,sides,rid=None,velocity=None):
        from .work_trajectory import PREPARATION_VELOCITY
        return self.return_path({'confirm':True,'sides':sides,
                                  'velocity':PREPARATION_VELOCITY if velocity is None else velocity,
                                  'request_id':rid or 'ret-'+os.urandom(6).hex()})

    def prepare_cameras(self,cameras):
        if not cameras:return
        feed=camera_feed(self.p)
        if not feed.ready:raise ValueError('原厂 ROS 相机订阅未就绪')
        feed.set_subscription(True)

    def begin(self,body,key):
        self.p.ros_transport.ensure_wired(self.did,commands=True)
        return self.engine.begin({**body,'transport':'wired','wired_h1':True},'admin',key)

    def update(self,sid,body):
        return self.engine.update(sid,body,'admin',origin='wired')

    def stop(self,sid,fault=None):
        return self.engine.stop(sid,'admin',('capture_fault:'+fault) if fault else 'user_stop')

    def get(self,sid):
        return self.engine.get(sid,'admin')

    def state(self,sid):
        return self.engine.snapshot()

    def call(self,path,body=None,key=None,timeout=None):
        parts=path.split('/')
        if len(parts)==3 and parts[0]=='follow-sessions':
            if parts[2]=='capture-control':return self.engine.capture_control(parts[1],body,'admin')
            if parts[2]=='recording':return self.engine.recording(parts[1],body,'admin')
        if len(parts)==2 and body is None and parts[0] in ('jobs','datasets'):
            kind='job' if parts[0]=='jobs' else 'dataset'
            value=self.p.db.get(kind,safe_id(parts[1]))
            if value is None and kind=='dataset':
                import json
                return json.loads((self.p.var/'datasets'/parts[1]/'manifest.json').read_text())
            if value is not None:return value
        if path=='body-restore':return self.restore_body(body)
        if path=='robot-return-safe':return self.return_path(body)
        if path=='robot-park-stop':
            rid=safe_id(body['request_id'])
            if rid!=self.preparation_id:return {'already_finished':True}
            self.preparation_stop.set()
            if not self.preparation_done.wait(2):raise ValueError('整机回位停止未确认')
            return {'stopped':True}
        raise ValueError('此操作没有原厂有线实现：'+path)

    def restore_body(self,body):
        if body.get('confirm') is not True:
            raise ValueError('需要确认环境恢复运动')
        goal={'lift_position_m':(body.get('lift') or {}).get('position_m'),
              **{'head_'+k:(body.get('head') or {}).get(k) for k in ('pitch_deg','yaw_deg')}}
        state=self.driver_state()
        for k,target in goal.items():
            if target is None:continue
            current=state.get(k);tol=.01 if k=='lift_position_m' else 2.5
            if current is None or abs(current-finite(target))>tol:
                raise ValueError('原厂有线升降/头部自动恢复尚未验证，请在现场调到保存姿态后重试')
        return {'verified':True}

    def return_path(self,body):
        """Already recorded/safe waypoint path. Never substitute a direct move."""
        if body.get('confirm') is not True:
            raise ValueError('需要确认整机沿已录轨迹回位')
        rid=safe_id(body['request_id'])
        from .work_trajectory import trajectory_target
        sides=body['sides']
        if not isinstance(sides,dict) or set(sides)!={'left','right'}:
            raise ValueError('缺少左右原厂回位轨迹')
        driver=WiredDriver(self.p)
        with self.engine.lock, self.p.lock:
            if self.engine.live_id or getattr(self.p,'park_active',None):
                raise ValueError('已有整机控制会话')
            self.p.park_active=rid
            self.preparation_id=rid
            self.preparation_done.clear()
            self.preparation_stop.clear()
        try:
            state=driver.snapshot()
            velocity=finite(body['velocity'])
            from .work_trajectory import WORK_APPROACH_VELOCITY
            if not 0<velocity<=WORK_APPROACH_VELOCITY+1e-9:raise ValueError('回位速度超限')
            for side,offset in (('left',0),('right',7)):
                lane=sides[side]
                if (not isinstance(lane,dict) or len(lane.get('times',()))<2
                    or len(lane['times'])!=len(lane.get('positions',())) or lane['times'][0]!=0.):
                    raise ValueError('回位轨迹无效')
                previous=None
                for q,t in zip(lane['positions'],lane['times'],strict=True):
                    if previous is not None:
                        last,last_t=previous
                        if t<=last_t or any(abs(a-b)>(t-last_t)*velocity+1e-4 for a,b in zip(q,last)):
                            raise ValueError('回位轨迹时序或速度超限')
                    previous=q,finite(t)
            start=trajectory_target(sides,0.)
            if not state['valid'] or max(abs(a-b) for a,b in zip(start,state['position_rad']))>.05:
                raise ValueError('整机离已验证轨迹起点过远')
            from .follow_execution import (
                INITIAL_ALIGNMENT_SETTLED_DRIFT,
                INITIAL_ALIGNMENT_SETTLED_GAPS,
                INITIAL_ALIGNMENT_SETTLED_S,
            )
            duration=max(sides[side]['times'][-1] for side in ('left','right'))
            if self.preparation_stop.is_set():raise ValueError('整机回位已取消')
            driver.begin(rid,start,velocity,200)
            began=time.monotonic()
            seq=0
            settled_anchor=None
            settled_at=None
            while not self.preparation_stop.is_set() and not self.p.closing.is_set():
                elapsed=time.monotonic()-began
                seq+=1
                goal=trajectory_target(sides,elapsed)
                driver.update(rid,seq,goal)
                if elapsed>=duration:
                    actual=driver.snapshot()
                    if actual['valid']:
                        actual_q=vector(actual['position_rad'])
                        if max(abs(a-b) for a,b in zip(goal,actual_q))<.035:
                            return {'accepted':True,'request_id':rid}
                        if all(abs(a-b)<=limit for a,b,limit in zip(goal,actual_q,INITIAL_ALIGNMENT_SETTLED_GAPS)):
                            now_s=time.monotonic()
                            if settled_anchor is None or max(abs(a-b) for a,b in zip(actual_q,settled_anchor))>INITIAL_ALIGNMENT_SETTLED_DRIFT:
                                settled_anchor=actual_q
                                settled_at=now_s
                            elif now_s-settled_at>=INITIAL_ALIGNMENT_SETTLED_S:
                                return {'accepted':True,'request_id':rid}
                        else:
                            settled_anchor=settled_at=None
                    else:
                        settled_anchor=settled_at=None
                    if elapsed>=duration+5:
                        if actual['valid']:
                            actual_q=vector(actual['position_rad'])
                            worst_i=max(range(len(goal)),key=lambda i:abs(actual_q[i]-goal[i]))
                            raise ValueError(f'整机沿轨迹返回未到位（{JOINT_NAMES[worst_i]}偏差{abs(actual_q[worst_i]-goal[worst_i]):.2f}rad）')
                        raise ValueError('整机沿轨迹返回未到位')
            raise ValueError('整机回位已取消')
        finally:
            try:driver.finish(rid)
            finally:
                with self.p.lock:
                    if getattr(self.p,'park_active',None)==rid:self.p.park_active=None
                self.preparation_done.set()

    def close(self):
        pass
