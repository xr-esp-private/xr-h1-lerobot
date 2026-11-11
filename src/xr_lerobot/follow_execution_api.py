import json
import math
import threading
import time
import httpx
from fastapi import Depends,Header,Body
from pydantic import BaseModel,Field
from typing import Literal
from .core import safe_id
from .follow_execution import Execution
from .follow_driver import SystemDriver,lift_state,head_state,hardware_observation
from .follow_sender import run,LocalTarget


class FollowJob(BaseModel):
    target_device_id:str|None=None
    mode:str='rehearsal'
    source:str='synthetic'
    task:str=Field(default='双臂跟随软件演练',min_length=1,max_length=500)
    duration_s:float=Field(default=10,ge=1,le=60)
    open_ended:bool=False
    observe_only:bool=False
    async_replan:bool=False
    policy_chunk_points:int|None=Field(default=None,ge=1,le=50)
    work_entry:str="auto"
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
    backend:Literal['auto','torch','onnx_cpu','rknn']='auto'
    transport:str='http'
    continuous:bool=False
    speed_mode:str='limited'
    handheld_capture:bool=False
    active_side:str='both'
    work_pose:dict|None=None


def body_restore(p,body):
    """2026-10-29 用户要求:启用已存起点时自动恢复采集初始环境——先升降后
    头部(操作者空间绝对角),到位校验。能力不支持(404)返回skipped不报错;
    运动失败抛错由调用方决定是否中止。策略真机运行前同样走这里恢复环境。"""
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


def robot_return_safe(p,engine,body,owner='admin'):
    """2026-10-29 用户要求:整机沿已录安全轨迹返回安全位(途经点ExecuteTrajectory,
    不再直线回0°扫桌)。需会话已结束;sides={side:{positions:[[7]...],times:[...]}}。
    2026-11-03 起策略真机运行前也走这里按作业轨迹回到作业姿态。"""
    if body.get('confirm') is not True:raise ValueError('请确认整机沿轨迹返回安全位')
    if getattr(engine,'live_id',None):raise ValueError('跟随会话进行中，请先结束会话')
    if engine.sealing():raise ValueError('正在封存录制，请稍后几秒重试')
    import uuid as _uuid
    sides=body.get('sides')
    if not isinstance(sides,dict) or set(sides)!={'left','right'}:raise ValueError('需要双侧轨迹数据')
    for side in ('left','right'):
        wp=sides[side]
        if not isinstance(wp,dict) or not isinstance(wp.get('positions'),list) or not isinstance(wp.get('times'),list) or len(wp['positions'])!=len(wp['times']) or len(wp['times'])<2 or any(not isinstance(r,list) or len(r)!=7 for r in wp['positions']):
            raise ValueError(side+'：轨迹需要≥2个途经点且每点7关节')
    velocity=float(body.get('velocity',.10))
    rid=safe_id(body.get('request_id') or 'ret-'+_uuid.uuid4().hex[:12])
    if not rid.startswith('ret-'):raise ValueError('轨迹回位请求标识错误')
    cancel_file=p.var/'jobs'/(rid+'.cancel')
    with engine.lock,p.lock:
        if engine.live_id:raise ValueError('跟随会话进行中，请先结束会话')
        if cancel_file.exists():raise ValueError('本轮轨迹回位已取消')
        if getattr(p,'park_active',None):raise ValueError('整机正在准备运动')
        p.park_active=(rid,owner)
        if not hasattr(p,'preparation_running'):p.preparation_running=set()
        p.preparation_running.add(rid)
    driver=SystemDriver(p)
    try:
        state=driver.snapshot()
        if not state['valid']:raise ValueError('整机反馈陈旧，不能沿轨迹返回')
        total=max(max(sides[s]['times']) for s in ('left','right'))
        return driver.call('move_trajectory',id=rid,cancel_file=str(cancel_file),
            timeout_s=total+40,sides=sides,velocity=velocity)
    finally:
        release_preparation(p,engine,driver,rid)


def release_preparation(p,engine,driver,rid):
    try:
        state=driver.snapshot().get('state',{})
        stopped='active_commands' in state and not any(state['active_commands'].values())
    except Exception:stopped=False
    finally:driver.close()
    with engine.lock,p.lock:
        getattr(p,'preparation_running',set()).discard(rid)
        current=getattr(p,'park_active',None)
        if stopped and current and current[0]==rid:p.park_active=None
    if not stopped:raise ValueError('准备运动停止未确认，禁止开始下一次运动；请先停止并核查驱动状态')


def planned_robot_home(p, engine, body, owner):
    from uuid import uuid4
    from .guarded_home import run_guarded_home, GuardHomeStopUnconfirmed
    if body.get('workspace_clear') is not True:
        raise ValueError('离轨回 HOME 需规划，请确认双臂回程空间无桌面、工具或人员干涉')
    rid=safe_id(body.get('request_id') or 'ret-'+uuid4().hex[:12])
    if not rid.startswith('ret-'):raise ValueError('回位请求标识错误')
    cancel_file=p.var/'jobs'/(rid+'.cancel')
    with engine.lock,p.lock:
        if engine.live_id or engine.sealing() or getattr(p,'park_active',None):raise ValueError('整机仍有会话或准备运动')
        if getattr(p,'service_restart_pending',False):raise ValueError('服务正在重启，请稍后重试')
        if cancel_file.exists():raise ValueError('本轮回 HOME 已取消')
        p.park_active=(rid,owner)
        p.guarded_home_request=rid
        if not hasattr(p,'preparation_running'):p.preparation_running=set()
        p.preparation_running.add(rid)
    driver=SystemDriver(p)
    worker_started=False
    confirmed=True
    try:
        state=driver.snapshot()
        commands=state.get('state',{}).get('active_commands')
        if not state['valid'] or not isinstance(commands,dict) or any(commands.values()):
            raise ValueError('整机反馈无效或仍有运动，不能规划回 HOME')
        position=state['position_rad']
        sides=[side for side,base in (('left',0),('right',7)) if max(abs(q) for q in position[base:base+7])>.05]
        if not sides:return {'accepted':True,'already_parked':True,'mode':'planned'}
        worker_started=True
        try:run_guarded_home(p,sides,cancel_file)
        except GuardHomeStopUnconfirmed:
            confirmed=False
            raise
        state=driver.snapshot()
        if not state['valid'] or max(abs(q) for q in state['position_rad'])>.05:
            raise ValueError('回 HOME 路径已执行，但整机实际角度未确认到位')
        return {'accepted':True,'mode':'planned','request_id':rid,'note':'已按整机规划路径回到 HOME'}
    finally:
        if not worker_started:
            driver.close()
            with engine.lock,p.lock:
                p.preparation_running.discard(rid)
                if getattr(p,'park_active',None)==(rid,owner):p.park_active=None
                if getattr(p,'guarded_home_request',None)==rid:p.guarded_home_request=None
        elif confirmed:
            release_preparation(p,engine,driver,rid)
            with p.lock:
                if getattr(p,'guarded_home_request',None)==rid:p.guarded_home_request=None
        else:
            driver.close()
            with p.lock:p.preparation_running.discard(rid)


def park_robot(p,engine,body,owner='admin'):
    if body.get('confirm') is not True:raise ValueError('请确认整机回到0°标准位')
    if getattr(engine,'live_id',None):raise ValueError('跟随会话进行中，请先停止再回零')
    if engine.sealing():raise ValueError('正在封存录制，请稍候几秒重试')
    import uuid as _uuid
    rid=safe_id(body.get('request_id') or 'park-'+_uuid.uuid4().hex[:12])
    if not rid.startswith('park-'):raise ValueError('回零请求标识错误')
    cancel_file=p.var/'jobs'/(rid+'.cancel')
    with engine.lock,p.lock:
        if engine.live_id:raise ValueError('跟随会话进行中，请先结束会话')
        if cancel_file.exists():raise ValueError('本轮回零已取消')
        if getattr(p,'park_active',None):raise ValueError('整机正在回零')
        p.park_active=(rid,owner)
        if not hasattr(p,'preparation_running'):p.preparation_running=set()
        p.preparation_running.add(rid)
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
        release_preparation(p,engine,driver,rid)

def stop_preparation(p,body,owner='admin',engine=None):
    rid=safe_id(body.get('request_id'))
    if not rid.startswith(('park-','ret-')):raise ValueError('准备请求标识错误')
    engine=engine or p.follow_execution
    with engine.lock,p.lock:
        current=getattr(p,'park_active',None)
        if current is None:
            (p.var/'jobs'/(rid+'.cancel')).touch(exist_ok=True)
            return {'accepted':True,'already_finished':True}
        if current!=(rid,owner) and owner!='admin':raise ValueError('无权停止其他准备请求')
        if current[0]!=rid:raise ValueError('准备请求不匹配')
        (p.var/'jobs'/(rid+'.cancel')).touch(exist_ok=True)
        guarded=getattr(p,'guarded_home_request',None)==rid
    if guarded:
        deadline=time.monotonic()+19
        while time.monotonic()<deadline:
            with p.lock:
                current=getattr(p,'park_active',None)
                if current is None or current[0]!=rid:return {'accepted':True,'stopped':True}
                if rid not in p.preparation_running:break
            time.sleep(.05)
        raise ValueError('规划回 HOME 停止未确认，请检查整机')
    driver=SystemDriver(p)
    try:
        result=driver.call('halt_park',id=rid)
        if result.get('stopped') is not True:raise ValueError('准备运动停止未确认')
        with engine.lock,p.lock:
            current=getattr(p,'park_active',None)
            if current and current[0]==rid and rid not in getattr(p,'preparation_running',set()):
                p.park_active=None
        return result
    finally:driver.close()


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
    def driver_state(motion_only:bool=False,who=Depends(collector)):
        if motion_only:
            with engine.lock:
                if engine.driver is not None:return engine.snapshot()
        driver=SystemDriver(p)
        try:
            state=driver.snapshot()
            return state if motion_only else {**state,**lift_state(p),**head_state(p)}
        finally:driver.close()
    @app.post('/api/v1/body-restore')
    def body_restore_route(body:dict,who=Depends(collector)):return body_restore(p,body)

    @app.post('/api/v1/robot-return-safe')
    def robot_return_safe_route(body:dict,who=Depends(collector)):return robot_return_safe(p,engine,body,who['id'])
    @app.post('/api/v1/robot-home')
    def robot_home(body:dict,who=Depends(collector)):
        """2026-11-03 用户要求:整机网页提供"安全回HOME"——优先沿当前已安装
        模型记录的作业轨迹反向执行；离轨或无可用轨迹时使用整机规划。"""
        if body.get('confirm') is not True:raise ValueError('请确认整机回HOME')
        if getattr(engine,'live_id',None):raise ValueError('跟随会话进行中，请先停止再回HOME')
        if engine.sealing():raise ValueError('正在封存录制，请稍候几秒重试')
        if any(j['kind']=='follow-control' and j['state'] in ('QUEUED','RUNNING','VALIDATING') for j in p.db.all('job')):
            raise ValueError('策略任务进行中，请先停止再回HOME')
        if body.get('plan_from_current') is True:return planned_robot_home(p,engine,body,who['id'])
        trajectory=None
        current_install=p.db.get('installation','current') or {}
        mid=body.get('model_id') or current_install.get('model_id')
        if mid:
            manifest_path=p.var/'models'/safe_id(mid)/'manifest.json'
            if manifest_path.is_file():
                from .work_trajectory import deployment_trajectory
                try:
                    environment=(json.loads(manifest_path.read_text()) or {}).get('environment') or {}
                    trajectory=deployment_trajectory(environment)
                except ValueError:
                    if body.get('workspace_clear') is not True:raise
        driver=SystemDriver(p)
        try:
            state=driver.snapshot()
            if not state['valid']:raise ValueError('整机反馈陈旧，不能沿轨迹回HOME')
            current=state['position_rad']
        finally:driver.close()
        from .work_trajectory import safe_home_trajectory,PREPARATION_VELOCITY,HomePathUnavailable
        try:sides=safe_home_trajectory(trajectory,current)
        except HomePathUnavailable:return planned_robot_home(p,engine,body,who['id'])
        if sides is None:return {'accepted':True,'already_parked':True,'mode':'trajectory','note':'当前已在HOME'}
        result=robot_return_safe(p,engine,{'confirm':True,'sides':sides,'velocity':PREPARATION_VELOCITY,'request_id':body.get('request_id')},who['id'])
        result['mode']='trajectory';result['note']='沿已录作业轨迹反向安全回HOME'
        return result
    @app.post('/api/v1/robot-park')
    def robot_park(body:dict,who=Depends(collector)):
        return park_robot(p,engine,body,who['id'])
    @app.post('/api/v1/robot-park-stop')
    def robot_park_stop(body:dict,who=Depends(collector)):
        return stop_preparation(p,body,who['id'],engine)
    @app.get('/api/v1/follow-observation')
    def observation(cameras:str='left',mode:str='hardware',sid:str|None=None,size:str|None=None,who=Depends(collector)):
        names=cameras.split(',')
        if not 1<=len(names)<=3 or any(n not in ('left','right','head') for n in names) or len(set(names))!=len(names):raise ValueError('相机选择错误')
        frame_size=None
        if size:
            import re as _re
            m=_re.fullmatch(r'(\d{2,4})x(\d{2,4})',size)
            if not m:raise ValueError('尺寸参数需为WxH')
            frame_size=(int(m.group(1)),int(m.group(2)))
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
        return hardware_observation(p,names,frame_size)
    @app.post('/api/v1/follow-jobs',dependencies=[Depends(trainer)])
    def start(body:FollowJob,x_idempotency_key:str|None=Header(None)):
        spec=body.model_dump()
        # 2026-11-03 用户定稿:策略试跑与整机本地运行一致——开放时长,由用户停止
        if spec.get('open_ended'):
            if spec['source']=='leader':raise ValueError('示教会话时长由采集流程管理')
            spec['duration_s']=60.  # 占位:run()按open_ended取inf
        if spec['handheld_capture']:
            capture=getattr(p,'handheld_capture',None)
            if not capture or not capture.enabled or capture.state!='PREPARING' or capture.token!=x_idempotency_key:raise ValueError('请通过本轮手柄采集准备启动会话')
        if spec['mode'] not in ('rehearsal','hardware') or spec['source'] not in ('synthetic','leader','policy'):raise ValueError('模式或来源错误')
        if spec['work_entry']=='auto':spec['work_entry']='nearest' if spec['source']=='policy' and spec['mode']=='hardware' else 'home'
        if spec['work_entry'] not in ('home','nearest'):raise ValueError('作业位接入方式错误')
        if spec['work_entry']=='nearest' and (spec['source']!='policy' or spec['mode']!='hardware'):raise ValueError('就近接入仅支持整机策略任务')
        if spec['policy_chunk_points'] is not None and spec['source']!='policy':raise ValueError('动作块点数仅支持策略任务')
        if spec['async_replan'] and (spec['source']!='policy' or spec['record']):raise ValueError('并行重规划仅支持非录制策略任务')
        if spec['observe_only'] and (spec['source']!='policy' or spec['mode']!='hardware' or spec['record']):raise ValueError('真实观测只推理仅支持不录制的策略任务')
        if spec['mode']=='hardware' and (not body.target_device_id or body.source=='synthetic' or not spec['observe_only'] and body.confirm is not True):raise ValueError('真机需显式目标、真实来源和确认')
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
            if spec['source']=='policy' and not (p.var/'models'/spec['model_id']/'manifest.json').is_file():
                raise ValueError('本机未找到该模型')
            job,new=p.new_job('follow-control',spec,x_idempotency_key)
            if new:
                kinds=('training','inference','follow-control')
                if any(j['kind'] in kinds and j['id']!=job['id'] and j['state'] in ('QUEUED','RUNNING','VALIDATING') for j in p.db.all('job')):
                    p.update_job(job['id'],state='FAILED',error='训练/推理/跟随任务冲突');raise ValueError('请先结束训练/推理/跟随任务')
                if spec['handheld_capture']:p.handheld_capture.job_id=job['id']
                p.launch(job,lambda j:run(p,j))
            return job
    p.start_follow_job=lambda spec,key:start(FollowJob(**spec),key)
    @app.post('/api/v1/local-policy-jobs')
    def local_policy(body:dict,who=Depends(collector),x_idempotency_key:str|None=Header(None)):
        """2026-11-03 用户要求:整机端自主运行已部署模型——推理与执行都在本机,
        不依赖训练端在线。环境恢复/合同校验/起始对齐/任务互斥与训练端试跑一致。"""
        mode=body.get('mode','rehearsal')
        observe_only=body.get('observe_only',False)
        if type(observe_only) is not bool or observe_only and mode!='hardware':raise ValueError('真实观测只推理需要硬件观测模式')
        if mode not in ('rehearsal','hardware'):raise ValueError('运行模式错误')
        if mode=='hardware' and not observe_only and (p.config.get('allow_hardware_execution') is not True or body.get('confirm') is not True):
            raise ValueError('真机运行尚未启用或未确认；当前阶段请使用软件演练')
        if not body.get('model_id'):raise ValueError('请选择模型')
        mid=safe_id(body['model_id']);model=p.var/'models'/mid
        manifest_path=model/'manifest.json'
        if not manifest_path.is_file():raise ValueError('本机未找到该模型，请先从训练端部署')
        manifest_text=manifest_path.read_text()
        manifest=json.loads(manifest_text)
        if manifest.get('kind')!='model':raise ValueError('不是模型包')
        if manifest.get('policy') not in ('act','act-smoke','smolvla'):raise ValueError('仅支持ACT/SmolVLA策略')
        if mode=='hardware' and (str(manifest.get('robot_model','')).startswith('synthetic') or str(manifest.get('policy','')).endswith('smoke')):
            raise ValueError('合成样例模型禁止真机执行')
        fps=float(body.get('fps',5));ttl=int(body.get('ttl_ms',1000))
        if not 1<=fps<=5 or not 100<=ttl<=1000:raise ValueError('频率/TTL超出范围')
        if ttl<=1000/fps+100:raise ValueError('策略发送间隔需小于TTL并留出网络余量')
        # plan 10.2:首轮NPU对照需velocity 0.05实际透传——替换旧硬编码.1745，默认保持兼容
        velocity=body.get('velocity',.1745329252)
        if isinstance(velocity,bool) or not isinstance(velocity,(int,float)) or not .01745329252<=float(velocity)<=.1745329252:
            raise ValueError('速度需为0.01745~0.17453 rad/s数值')
        backend=body.get('backend','auto')
        if backend not in ('auto','torch','onnx_cpu','rknn'):raise ValueError('策略后端需为auto/torch/onnx_cpu/rknn')
        task=body.get('task') or manifest.get('dataset_task') or '整机本地策略运行'
        if not isinstance(task,str) or not 1<=len(task)<=500:raise ValueError('任务文本长度错误')
        cameras=body.get('cameras')
        if not isinstance(cameras,list) or not cameras:
            cameras=[k[len('observation.images.'):] for k in (manifest.get('observation_schema') or {}) if k.startswith('observation.images.')] or ['left']
        if any(c not in ('left','right','head') for c in cameras) or len(set(cameras))!=len(cameras) or not 1<=len(cameras)<=3:raise ValueError('相机选择错误')
        open_ended=body.get('open_ended',True) is True
        if open_ended:duration=0.
        else:
            duration=min(59,float(body.get('duration_s',10)))
            if not 1<=duration:raise ValueError('运行时长错误')
        async_replan=body.get('async_replan',False)
        if type(async_replan) is not bool:raise ValueError('并行推理参数错误')
        chunk_points=body.get('policy_chunk_points')
        if chunk_points is not None and (type(chunk_points) is not int or not 1<=chunk_points<=50):raise ValueError('动作块点数错误')
        work_entry=body.get('work_entry','home')
        if work_entry not in ('home','nearest'):raise ValueError('作业位接入方式错误')
        if work_entry=='nearest' and mode!='hardware':raise ValueError('就近接入仅支持真机任务')
        spec={'mode':mode,'source':'policy','model_id':mid,'task':task,'duration_s':duration,'fps':fps,'observe_only':observe_only,
            'cameras':cameras,'record':False,'confirm':body.get('confirm') is True,'velocity':float(velocity),'backend':backend,'ttl_ms':ttl,
            'leader_profile_version':'local','mapping_version':'local','start_mode':'absolute','purpose':'debug',
            'velocity_mode':'constant','transport':'http','continuous':False,'speed_mode':'limited','handheld_capture':False,
            'local':True,'open_ended':open_ended,'action_contract':manifest.get('action_contract'),
            'async_replan':async_replan,'policy_chunk_points':chunk_points,'work_entry':work_entry}
        with p.lock:
            if not manifest_path.is_file():raise ValueError('本机未找到该模型，请先从训练端部署')
            if manifest_path.read_text()!=manifest_text:raise ValueError('模型版本已变化，请刷新后重试')
            job,new=p.new_job('follow-control',spec,x_idempotency_key)
            if new:
                if any(j['kind'] in ('training','inference','follow-control') and j['id']!=job['id'] and j['state'] in ('QUEUED','RUNNING','VALIDATING') for j in p.db.all('job')):
                    p.update_job(job['id'],state='FAILED',error='已有训练/推理/跟随任务进行中');raise ValueError('请先结束其他任务')
                hardware=mode=='hardware'
                p.launch(job,lambda j:run(p,j,target_factory=lambda:LocalTarget(p,allow_hardware=hardware)))
            return job
