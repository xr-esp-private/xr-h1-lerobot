import base64
import math
import threading
import time
import httpx
from fastapi import Depends,Header,Body
from pydantic import BaseModel,Field
from .core import safe_id
from .follow_execution import Execution
from .follow_driver import SystemDriver
from .follow_sender import run


def lift_state(p):
    """Read the whole-robot lift height from the console; 1s cache, absent on failure.

    2026-10-27 用户要求：升降高度影响抓取几何，必须随采集起点绑定。
    """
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


class FollowJob(BaseModel):
    target_device_id:str|None=None
    mode:str='rehearsal'
    source:str='synthetic'
    task:str=Field(default='双臂跟随软件演练',min_length=1,max_length=500)
    duration_s:float=Field(default=10,ge=1,le=60)
    fps:float=Field(default=5,ge=1,le=5)
    velocity:float=Field(default=.05,ge=.01745329252,le=.1745329252)
    ttl_ms:int=Field(default=1000,ge=100,le=1000)
    cameras:list[str]=Field(default=['left'],min_length=1,max_length=3)
    record:bool=False
    model_id:str|None=None
    confirm:bool=False
    start_mode:str='absolute'
    purpose:str='record'
    velocity_mode:str='constant'
    transport:str='http'
    continuous:bool=False
    speed_mode:str='limited'
    handheld_capture:bool=False


def register(app,p,collector,trainer):
    engine=Execution(p) if p.config['role']=='collector' else None
    p.follow_execution=engine
    @app.get('/api/v1/follow-status')
    def follow_status(who=Depends(collector)):
        with engine.lock:
            s=engine.live_record
            if not engine.live_id or not s:return {'session':None}
            # Operator monitor must never expose the ROS signing key.
            segment=s.get('sealing') or {}
            job=p.db.get('job',segment['dataset_id']) if segment.get('dataset_id') else None
            return {'session':{k:s.get(k) for k in ('id','owner','state','created_at','seq','received_count','recording','sealing','reason')},
                    'source':s['spec']['source'],'purpose':s['spec'].get('purpose'),'task':s['spec']['task'],
                    'segment_state':job.get('state') if job else None,'segment_error':job.get('error') if job else None}
    @app.post('/api/v1/follow-sessions')
    def begin(body:dict,who=Depends(collector),x_idempotency_key:str|None=Header(None)):
        return engine.begin(body,who['id'],x_idempotency_key)
    @app.get('/api/v1/follow-sessions/{sid}')
    def get(sid:str,who=Depends(collector)):return engine.get(sid,who['id'])
    @app.get('/api/v1/follow-sessions/{sid}/state')
    def state(sid:str,who=Depends(collector)):
        with engine.lock:
            s=engine.get(sid,who['id'])
            if engine.live_id!=sid or s['state']!='ACTIVE':raise ValueError('会话已结束')
            return engine.snapshot()
    @app.post('/api/v1/follow-sessions/{sid}/targets')
    def targets(sid:str,body:dict,who=Depends(collector)):return engine.update(sid,body,who['id'])
    @app.post('/api/v1/follow-sessions/{sid}/recording')
    def recording(sid:str,body:dict,who=Depends(collector)):return engine.recording(sid,body,who['id'])
    @app.post('/api/v1/follow-sessions/{sid}/capture-control')
    def capture_control(sid:str,body:dict,who=Depends(collector)):return engine.capture_control(sid,body,who['id'])
    @app.post('/api/v1/follow-sessions/{sid}/stop')
    def stop(sid:str,body:dict=Body(default={}),who=Depends(collector)):
        fault=body.get('fault')
        if fault is not None and (not isinstance(fault,str) or len(fault)>1000):raise ValueError('停止原因错误')
        return engine.stop(sid,who['id'],'capture_fault:'+fault if fault else 'user_stop')
    @app.get('/api/v1/follow-driver-state')
    def driver_state(who=Depends(collector)):
        driver=SystemDriver(p)
        try:return {**driver.snapshot(),**lift_state(p),**head_state(p)}
        finally:driver.close()
    @app.post('/api/v1/body-restore')
    def body_restore(body:dict,who=Depends(collector)):
        """2026-10-29 用户要求:启用已存起点时自动恢复采集初始环境——先升降后
        头部(操作者空间绝对角),到位校验。能力不支持(404)返回skipped不报错;
        运动失败抛错由调用方决定是否中止。"""
        if body.get('confirm') is not True:raise ValueError('需要确认环境恢复运动')
        lift=body.get('lift') or {};head=body.get('head') or {}
        result={'lift':None,'head':None}
        base=p.config.get('console_url','http://127.0.0.1:8088')
        with httpx.Client(base_url=base,timeout=6,trust_env=False) as client:
            if isinstance(lift.get('position_m'),(int,float)) and math.isfinite(lift['position_m']):
                target_m=float(lift['position_m'])
                r=client.post('/api/lift/move',json={'confirm':True,'target_m':target_m},
                    headers={'X-XR-Lift-Intent':'lift-motion'})
                if r.status_code==404:
                    result['lift']={'skipped':True,'message':'整机不支持升降控制'}
                elif r.status_code>=400:
                    raise ValueError('升降恢复被拒绝：'+r.text[:200])
                else:
                    time.sleep(.6)  # 202下发后session进入starting/moving
                    deadline=time.monotonic()+90;final=None
                    while time.monotonic()<deadline:
                        final=client.get('/api/lift/status').json()
                        session=final.get('session') or {}
                        position=final.get('position_m')
                        if not final.get('busy') and isinstance(position,(int,float)) and abs(position-target_m)<=.008:break
                        if not final.get('busy') and time.monotonic()>deadline-85:break  # 长时间空闲仍未达标→失败
                        time.sleep(.3)
                    position=(final or {}).get('position_m')
                    if not isinstance(position,(int,float)) or abs(position-target_m)>.01:
                        raise ValueError('升降未恢复到记录高度（目标%.3fm，当前%s）：%s'%(
                            target_m,('%.3fm'%position if isinstance(position,(int,float)) else '未知'),
                            str((final or {}).get('session',{}).get('message') or '')[:120]))
                    result['lift']={'position_m':position}
            if isinstance(head,dict) and (head.get('pitch_deg') is not None or head.get('yaw_deg') is not None):
                payload={'confirm':True,'mode':'absolute'}
                for k in ('pitch_deg','yaw_deg'):
                    if head.get(k) is not None:payload[k]=float(head[k])
                r=client.post('/api/body/head/move',json=payload,
                    headers={'X-XR-Body-Intent':'head-motion'})
                if r.status_code==404:
                    result['head']={'skipped':True,'message':'整机不支持头部控制'}
                elif r.status_code>=400:
                    raise ValueError('头部恢复被拒绝：'+r.text[:200])
                else:
                    deadline=time.monotonic()+25;final=None
                    while time.monotonic()<deadline:
                        final=client.get('/api/body/head/status').json()
                        pitch=final.get('pitch_deg');yaw=final.get('yaw_deg')
                        ok=True
                        for k,v in (('pitch_deg',pitch),('yaw_deg',yaw)):
                            if payload.get(k) is not None and (not isinstance(v,(int,float)) or abs(v-payload[k])>2.5):ok=False
                        if ok and final.get('fresh'):break
                        time.sleep(.3)
                    if final is None:raise ValueError('头部状态不可用，无法确认恢复')
                    for k,v in (('pitch',final.get('pitch_deg')),('yaw',final.get('yaw_deg'))):
                        if payload.get(k+'_deg') is not None and (not isinstance(v,(int,float)) or abs(v-payload[k+'_deg'])>3.):
                            raise ValueError('头部未恢复到记录角度（%s 当前%s，目标%.1f°）'%(
                                '俯仰' if k=='pitch' else '偏航',('%.1f°'%v if isinstance(v,(int,float)) else '未知'),payload[k+'_deg']))
                    result['head']={'pitch_deg':final.get('pitch_deg'),'yaw_deg':final.get('yaw_deg')}
        return result
    @app.post('/api/v1/robot-return-safe')
    def robot_return_safe(body:dict,who=Depends(collector)):
        """2026-10-29 用户要求:整机沿已录安全轨迹返回安全位(途经点ExecuteTrajectory,
        不再直线回0°扫桌)。需会话已结束;sides={side:{positions:[[7]...],times:[...]}}。"""
        if body.get('confirm') is not True:raise ValueError('请确认整机沿轨迹返回安全位')
        if getattr(engine,'live_id',None):raise ValueError('跟随会话进行中，请先结束会话')
        if getattr(engine,'recorder',None):raise ValueError('录制封存中，请稍候')
        import uuid as _uuid
        sides=body.get('sides')
        if not isinstance(sides,dict) or set(sides)!={'left','right'}:raise ValueError('需要双侧轨迹数据')
        for side in ('left','right'):
            wp=sides[side]
            if not isinstance(wp,dict) or not isinstance(wp.get('positions'),list) or not isinstance(wp.get('times'),list) or len(wp['positions'])!=len(wp['times']) or len(wp['times'])<2 or any(not isinstance(r,list) or len(r)!=7 for r in wp['positions']):
                raise ValueError(side+'：轨迹需要≥2个途经点且每点7关节')
        velocity=float(body.get('velocity',.10))
        driver=SystemDriver(p)
        try:
            state=driver.snapshot()
            if not state['valid']:raise ValueError('整机反馈陈旧，不能沿轨迹返回')
            total=max(max(sides[s]['times']) for s in ('left','right'))
            return driver.call('move_trajectory',id='ret-'+_uuid.uuid4().hex[:12],
                timeout_s=total+40,sides=sides,velocity=velocity)
        finally:
            driver.close()
    @app.post('/api/v1/robot-park')
    def robot_park(body:dict,who=Depends(collector)):
        if body.get('confirm') is not True:raise ValueError('请确认整机回到0°标准位')
        if getattr(engine,'live_id',None):raise ValueError('跟随会话进行中，请先停止再回零')
        if getattr(engine,'recorder',None):raise ValueError('录制封存中，请稍候')
        import uuid as _uuid
        rid=safe_id(body.get('request_id') or 'park-'+_uuid.uuid4().hex[:12])
        if not rid.startswith('park-'):raise ValueError('回零请求标识错误')
        cancel_file=p.var/'jobs'/(rid+'.cancel')
        with p.lock:
            if cancel_file.exists():raise ValueError('本轮回零已取消')
            if getattr(p,'park_active',None):raise ValueError('整机正在回零')
            p.park_active=(rid,who['id'])
        driver=SystemDriver(p)
        try:
            state=driver.snapshot()
            if not state['valid']:raise ValueError('整机反馈陈旧，不能回零')
            if max(abs(q) for q in state['position_rad'])<.02:
                return {'accepted':True,'already_parked':True,'sides':[{'side':s,'accepted':True,'code':'already_at_zero'} for s in ('left','right')]}
            if cancel_file.exists():raise ValueError('本轮回零已取消')
            return driver.call('move_zero',id=rid,timeout_s=70,cancel_file=str(cancel_file),
                velocity=float(body.get('velocity',.17)),timeout_ms=int(body.get('timeout_ms',20000)))
        finally:
            driver.close()
            with p.lock:p.park_active=None
    @app.post('/api/v1/robot-park-stop')
    def robot_park_stop(body:dict,who=Depends(collector)):
        rid=safe_id(body.get('request_id'))
        if not rid.startswith('park-'):raise ValueError('回零请求标识错误')
        with p.lock:
            current=getattr(p,'park_active',None)
            if current is None:
                (p.var/'jobs'/(rid+'.cancel')).touch(exist_ok=True)
                return {'accepted':True,'already_finished':True}
            if current!=(rid,who['id']) and who['id']!='admin':raise ValueError('无权停止其他回零请求')
            if current[0]!=rid:raise ValueError('回零请求不匹配')
            (p.var/'jobs'/(rid+'.cancel')).touch(exist_ok=True)
        return {'accepted':True,'stopping':True}
    @app.get('/api/v1/follow-observation')
    def observation(cameras:str='left',mode:str='hardware',sid:str|None=None,who=Depends(collector)):
        names=cameras.split(',')
        if not 1<=len(names)<=3 or any(n not in ('left','right','head') for n in names) or len(set(names))!=len(names):raise ValueError('相机选择错误')
        if mode=='rehearsal':
            from .follow_driver import rehearsal_observation
            q=[0.]*14
            if sid:
                with engine.lock:
                    s=engine.get(sid,who['id'])
                    if s['spec']['mode']!='rehearsal' or engine.live_id!=sid:raise ValueError('非活动演练会话')
                    q=engine.snapshot()['position_rad']
            return rehearsal_observation(q,names)
        if mode!='hardware':raise ValueError('观测模式错误')
        driver=SystemDriver(p)
        try:state=driver.snapshot()
        finally:driver.close()
        images={};ages={};started=time.monotonic()
        with httpx.Client(base_url=p.config['console_url'],timeout=1,trust_env=False) as c:
            for name in names:
                before=time.monotonic();r=c.get('/api/cameras/'+name+'/frame.jpg');r.raise_for_status()
                age=float(r.headers['X-XR-Frame-Age'])+time.monotonic()-before
                if age<0 or age>.2 or len(r.content)>4*1024*1024 or not r.content.startswith(b'\xff\xd8'):raise ValueError('相机缓存陈旧/格式错误')
                images[name]=base64.b64encode(r.content).decode();ages[name]=age
        state.update(images=images,image_age_s=ages,observation_elapsed_s=time.monotonic()-started)
        if state.get('gripper_feedback_age_s') is not None:
            state['gripper_feedback_age_s']=[v+state['observation_elapsed_s'] if isinstance(v,(int,float)) else None for v in state['gripper_feedback_age_s']]
        if not state['valid'] or state['feedback_age_s']<0 or state['feedback_age_s']+state['observation_elapsed_s']>.2:raise ValueError('关节反馈陈旧')
        return state
    @app.post('/api/v1/follow-jobs',dependencies=[Depends(trainer)])
    def start(body:FollowJob,x_idempotency_key:str|None=Header(None)):
        spec=body.model_dump()
        if spec['handheld_capture']:
            capture=getattr(p,'handheld_capture',None)
            if not capture or not capture.enabled or capture.state!='PREPARING' or capture.token!=x_idempotency_key:raise ValueError('请通过本轮手柄采集准备启动会话')
        if spec['mode'] not in ('rehearsal','hardware') or spec['source'] not in ('synthetic','leader','policy'):raise ValueError('模式或来源错误')
        if spec['mode']=='hardware' and (not body.target_device_id or body.source=='synthetic' or body.confirm is not True):raise ValueError('真机需显式目标、真实来源和确认')
        if spec['transport'] not in ('http','ros2') or spec['velocity_mode'] not in ('constant','adaptive'):raise ValueError('通信或速度模式错误')
        if spec['transport']=='ros2' and (spec['source']!='leader' or spec['mode']!='hardware'):raise ValueError('ROS2随动目前使用示教真机')
        if spec['speed_mode'] not in ('limited','source'):raise ValueError('速度模式错误')
        if spec['continuous'] and spec['speed_mode']!='source':raise ValueError('持续模式需原速随动接口')
        if (spec['continuous'] or spec['speed_mode']=='source') and (spec['source']!='leader' or spec['transport'] not in ('ros2','http') or spec['velocity_mode']!='adaptive'):raise ValueError('持续原速模式需ROS2示教动态跟随')
        if spec['velocity_mode']=='adaptive' and spec['source']!='leader':raise ValueError('自动跟速仅用于示教')
        if spec['start_mode'] not in ('absolute','relative') or spec['start_mode']=='relative' and spec['source']!='leader':raise ValueError('当前位置起步仅支持示教来源')
        if spec['source']=='policy':
            safe_id(spec['model_id'])
            if spec['ttl_ms']<=1000/spec['fps']+100:raise ValueError('策略发送间隔需小于TTL并留出网络余量，请提高频率或TTL')
        if len(set(spec['cameras']))!=len(spec['cameras']) or any(c not in ('left','right','head') for c in spec['cameras']):raise ValueError('相机错误')
        if body.target_device_id:
            if p.paired(safe_id(body.target_device_id))['role']!='collector':raise ValueError('目标角色需collector')
        elif spec['record']:raise ValueError('本机演练不录制真实数据，请选择采集端')
        with p.lock:
            job,new=p.new_job('follow-control',spec,x_idempotency_key)
            if new:
                kinds=('training','inference','follow-control')
                if any(j['kind'] in kinds and j['id']!=job['id'] and j['state'] in ('QUEUED','RUNNING','VALIDATING') for j in p.db.all('job')):
                    p.update_job(job['id'],state='FAILED',error='训练/推理/跟随任务冲突');raise ValueError('请先结束训练/推理/跟随任务')
                if spec['handheld_capture']:p.handheld_capture.job_id=job['id']
                p.launch(job,lambda j:run(p,j))
            return job
    p.start_follow_job=lambda spec,key:start(FollowJob(**spec),key)
