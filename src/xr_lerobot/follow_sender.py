"""Trainer jobs send leader or postprocessed policy targets through one session protocol."""
import json
import math
import os
import select
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor,TimeoutError as FutureTimeout
import httpx
from .action_adapter import JOINT_NAMES
from .core import atomic_json,digest,safe_file,safe_id
import hashlib
from .follow_driver import vector
from .leader.calibration import preview
from .capture_scope import capture_positions, apply_scope
from .leader.mapping import source_vector,preview_velocity,preview_gripper,capture_pose_errors,VelocityNotReady
from .policy_schema import split_action,dimension,validate_model,inference_feedback,ObservationNotReady
from .work_trajectory import deployment_trajectory,synchronized_preparation,safe_home_trajectory,PREPARATION_VELOCITY


class PreparationStopUnconfirmed(ValueError):
    pass


def policy_action_intervals(goals,current,minimum_s,velocity):
    """Retain policy waypoints while respecting the chosen driver speed."""
    if not math.isfinite(velocity) or velocity<=0:raise ValueError('策略执行速度无效')
    previous=vector(current);intervals=[]
    for action in goals:
        goal=vector(split_action(action)[0])
        intervals.append(max(minimum_s,max(abs(a-b) for a,b in zip(goal,previous))/velocity))
        previous=goal
    return intervals


class PeerTarget:
    def __init__(self,p,did,mode="hardware"):
        peer=p.paired(safe_id(did))
        if peer['role']!='collector':raise ValueError('目标必须为已配对采集端')
        self.client=p.peer_client(peer,timeout=5);self.mode=mode;self.session_id=None
    def call(self,path,body=None,key=None,timeout=None):
        # Lost responses are ambiguous for writes. Only replay reads or the two
        # capture endpoints whose event_id is deduplicated by the collector.
        parts=path.split('/')
        replayable=body is None or (len(parts)==3 and parts[0]=='follow-sessions'
            and parts[2] in ('recording','capture-control') and isinstance(body.get('event_id'),str) and bool(body['event_id']))
        # 2026-10-27 用户要求：连接/TLS握手瞬断自动重试（请求未发出的失败重放是安全的），
        # 网络抖动不再直接导致操作失败；仍失败时给出明确中文原因。
        delay=.3
        for attempt in range(3):
            try:
                r=self.client.get('/api/v1/'+path) if body is None else self.client.post('/api/v1/'+path,json=body,
                    headers={'X-Idempotency-Key':key} if key else {},**({'timeout':timeout} if timeout else {}))
                break
            except (httpx.ConnectError,httpx.ConnectTimeout) as exc:
                if attempt==2:raise ValueError('连接整机失败（已自动重试3次，请检查整机是否在线）：'+str(exc)[:300])
                time.sleep(delay);delay*=2
            except (httpx.RemoteProtocolError,httpx.ReadError) as exc:
                if replayable and attempt<2:
                    time.sleep(.1*(attempt+1))
                    continue
                detail='已重试3次，仍无法确认响应' if replayable else '操作结果未确认，未自动重复下发'
                raise ValueError('整机控制连接响应中断（'+detail+'）：'+path) from exc
        if r.is_error:
            try:detail=r.json().get('detail',r.text)
            except ValueError:detail=r.text
            raise ValueError('整机拒绝: '+str(detail)[:700])
        return r.json()
    def begin(self,body,key):
        s=self.call('follow-sessions',body,key);self.session_id=s['id'];return s
    def update(self,sid,body):return self.call('follow-sessions/'+sid+'/targets',body)
    def stop(self,sid,fault=None):
        r=self.client.post('/api/v1/follow-sessions/'+sid+'/stop',json={'fault':fault} if fault else {},timeout=8);r.raise_for_status();return r.json()
    def get(self,sid):return self.call('follow-sessions/'+sid)
    def state(self,sid):return self.call('follow-sessions/'+sid+'/state')
    def driver_state(self):return self.call('follow-driver-state')
    def observation(self,cameras,size=None):
        query='follow-observation?cameras='+','.join(cameras)+'&mode='+self.mode+('&sid='+self.session_id if self.session_id else '')
        if size is not None:query+=f'&size={size[0]}x{size[1]}'
        started=time.monotonic();obs=self.call(query)
        # Subtract measured collector processing from the request round trip.
        # The residual conservatively includes response transit and JSON parsing;
        # never compare monotonic clocks belonging to different machines.
        elapsed=time.monotonic()-started
        transport=max(0.,elapsed-float(obs.get('observation_elapsed_s',0.)))
        obs['observation_roundtrip_s']=elapsed;obs['observation_transfer_s']=transport
        if obs.get('gripper_feedback_age_s') is not None:
            obs['gripper_feedback_age_s']=[v+transport if isinstance(v,(int,float)) else None for v in obs['gripper_feedback_age_s']]
        if isinstance(obs.get('feedback_age_s'),(int,float)):obs['feedback_age_s']+=transport
        obs['image_age_s']={n:a+transport for n,a in obs.get('image_age_s',{}).items()}
        return obs
    def body_restore(self,body):return self.call('body-restore',{'confirm':True,**body},timeout=150)
    def cancel_preparation(self,rid):return self.call('robot-park-stop',{'request_id':rid})
    def return_safe(self,sides,rid=None):
        total=max(max(sides[s]['times']) for s in ('left','right'))
        return self.call('robot-return-safe',{'confirm':True,'sides':sides,'velocity':PREPARATION_VELOCITY,
            'request_id':rid or 'ret-'+os.urandom(6).hex()},timeout=total+50)
    def close(self):self.client.close()


class RosPeerTarget(PeerTarget):
    """HTTP only starts/stops the lease; targets and confirmations use ROS2."""
    ack_timeout=.8  # 仅作为"确认超时"提示阈值；断流不再结束会话
    def __init__(self,p,did,mode='hardware'):
        super().__init__(p,did,mode);self.ros=p.ros_transport;self.did=did;self.first_sent=None;self.last_seq=0;self.sent_times={}
    def begin(self,body,key):
        self.ros.ensure_peer(self.did)
        s=super().begin(body,key)
        if not s.get('ros_key'):
            super().stop(s['id']);raise ValueError('整机没有返回ROS2会话授权')
        self.ros.register(s['id'],s['ros_key']);return s
    def update(self,sid,body):
        now=time.monotonic();ack=self.ros.latest_ack(sid)
        if ack and not ack.get('accepted'):
            # 2026-10-27 用户要求：断流恢复期的瞬态驱动拒绝不杀会话（整机端会自动重开流），
            # 持续发布等待自愈；其余真实拒绝仍立即失败。
            transient=('stream_ended','stream expired','driver_busy','parked hold','stream_not_active','no_active_goal','stream_stale_sequence')
            if not any(code in str(ack.get('error')) for code in transient):
                raise ValueError('ROS2整机拒绝: '+str(ack.get('error')))
        # 2026-10-27 用户要求：确认暂时中断不结束跟随，持续发布等待链路恢复后自动继续；
        # 断流期间整机保持受力，真实拒绝/会话结束仍立即上报。
        stale=bool(self.first_sent is not None and (not ack or now-ack['received_at']>self.ack_timeout))
        self.ros.publish(self.did,sid,body);self.last_seq=body['seq'];self.sent_times[body['seq']]=now
        while len(self.sent_times)>128:self.sent_times.pop(next(iter(self.sent_times)))
        if self.first_sent is None:self.first_sent=now
        return {'seq':body['seq'],'queued':True,'ack_stale':stale,'ack_seq':ack['seq'] if ack else 0,'velocity_limited':ack.get('velocity_limited',False) if ack else False,'joint_limit_names':ack.get('joint_limit_names',[]) if ack else [],'receive_hz':ack.get('received_count',0)/max(.001,now-self.first_sent) if ack else 0.,'ack_rtt_ms':(ack['received_at']-self.sent_times[ack['seq']])*1000 if ack and ack['seq'] in self.sent_times else None,'update_ms':ack.get('update_ms') if ack else None}
    def stop(self,sid,fault=None):
        try:self.ros.publish(self.did,sid,{'seq':self.last_seq+1,'stop':True,**({'fault':fault} if fault else {})})
        except ValueError:pass
        return super().stop(sid,fault)
    def close(self):
        if self.session_id:self.ros.unregister(self.session_id)
        super().close()


class LocalTarget:
    """In-process target. Rehearsal on the trainer; real onboard execution on the
    collector (allow_hardware=True) — the whole robot runs the policy itself."""
    def __init__(self,p,allow_hardware=False):
        from .follow_execution import Execution
        self.p=p
        # Reuse the platform engine singleton: a second instance would desync live-session tracking.
        self.engine=getattr(p,'follow_execution',None) or Execution(p)
        self.allow_hardware=allow_hardware;self.mode='hardware' if allow_hardware else 'rehearsal';self.closed=False
    def begin(self,body,key):
        if body.get('mode')=='hardware' and not self.allow_hardware:raise ValueError('本机运行未启用真机模式')
        return self.engine.begin({**body,'record':False},'admin',key)
    def update(self,sid,body):return self.engine.update(sid,body,'admin')
    def stop(self,sid):return self.engine.stop(sid,'admin')
    def get(self,sid):self.engine.poll();return self.engine.get(sid,'admin')
    def state(self,sid):return self.engine.snapshot()
    def driver_state(self):
        from .follow_driver import SystemDriver,lift_state,head_state
        driver=SystemDriver(self.p)
        try:return {**driver.snapshot(),**lift_state(self.p),**head_state(self.p)}
        finally:driver.close()
    def observation(self,cameras,size=None):
        if not self.allow_hardware:
            # Embedded JPEG is only for exercising the worker protocol, never a real observation.
            from .follow_driver import rehearsal_observation
            return rehearsal_observation(self.engine.snapshot()['position_rad'] if self.engine.driver else [0.]*14,cameras)
        from .follow_driver import hardware_observation
        return hardware_observation(self.p,cameras,size)
    def body_restore(self,body):
        from .follow_execution_api import body_restore
        return body_restore(self.p,{'confirm':True,**body})
    def cancel_preparation(self,rid):
        from .follow_execution_api import stop_preparation
        return stop_preparation(self.p,{'request_id':rid},engine=self.engine)
    def return_safe(self,sides,rid=None):
        from .follow_execution_api import robot_return_safe
        return robot_return_safe(self.p,self.engine,{'confirm':True,'sides':sides,'velocity':PREPARATION_VELOCITY,**({'request_id':rid} if rid else {})})
    def close(self):
        # The engine singleton stays with the platform; only close private engines.
        if self.engine is not getattr(self.p,'follow_execution',None):self.engine.close()


class LivePolicy:
    def __init__(self,p,job,model):
        self.job=job;self.p=p
        metadata=json.loads((model/'manifest.json').read_text());self.policy_fps=metadata.get('policy_fps')
        # Timing compensation is an optional deployment experiment, not part
        # of the learned policy or a prerequisite for model validation.
        self.compensate_latency=p.config.get('policy_latency_compensation',False) is True
        source_info=p.var/'datasets'/metadata.get('dataset_id','unknown')/'lerobot/meta/info.json'
        if self.policy_fps is None and source_info.exists():self.policy_fps=json.loads(source_info.read_text()).get('fps')
        log=p.var/'jobs'/job['id']/'policy.log';log.parent.mkdir(exist_ok=True)
        argv=[str(p.root/'.venv-lerobot/bin/python'),
            str(p.root/'tools/live_policy_worker.py'),str(model/'checkpoint/policy')]
        # 2026-11-03 现场定稿:整机RK3576为大小核(大核A72 cpu4-7)——实测CPU争抢
        # 下推理耗时约翻倍(12.3s vs 空载5.8s)。推理进程绑大核,线程数=大核数。
        env={**os.environ,'HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1','PYTHONUNBUFFERED':'1'}
        try:
            if p.config.get('role')=='collector':
                from pathlib import Path as _Path
                freqs={}
                for entry in _Path('/sys/devices/system/cpu').glob('cpu[0-9]*/cpufreq/cpuinfo_max_freq'):
                    cpu=entry.parent.parent.name.removeprefix('cpu')
                    if cpu.isdigit():freqs[cpu]=int(entry.read_text().strip())
                big=sorted(c for c,f in freqs.items() if f==max(freqs.values()))
                if 1<len(big)<=8:
                    argv=['taskset','-c',','.join(big)]+argv
                    env['XR_ML_THREADS']=str(len(big))
        except Exception:
            pass
        self.log=log.open('a');self.proc=subprocess.Popen(argv,cwd=p.root,
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self.log,text=True,bufsize=1,start_new_session=True,
            env=env)
        p.processes[job['id']]=self.proc
        try:
            ready=self.read(120)
            if ready.get('ready') is not True:raise ValueError('策略加载失败')
            self.info=ready
        except Exception:self.close();raise
    def read(self,timeout):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            if self.p.stops[self.job['id']].is_set() or self.p.closing.is_set():raise ValueError('策略任务已取消')
            if self.proc.poll() is not None:raise ValueError('策略worker已退出，查看policy.log')
            if select.select([self.proc.stdout],[],[],.1)[0]:
                line=self.proc.stdout.readline()
                if len(line)>1024*1024:raise ValueError('策略结果超限')
                return json.loads(line)
        raise ValueError('策略推理超时')
    def predict(self,obs,task):
        payload={'observation':obs,'task':task}
        if self.policy_fps is not None and self.compensate_latency:
            ages=[obs.get('feedback_age_s',0.),*obs.get('image_age_s',{}).values()]
            payload['latency_compensation']={'observation_age_s':max(ages),'fps':self.policy_fps}
        self.proc.stdin.write(json.dumps(payload,allow_nan=False)+'\n');self.proc.stdin.flush()
        result=self.read(30)
        if result.get('error') or not result.get('actions_postprocessed'):raise ValueError('推理未反归一化或失败: '+str(result.get('error')))
        for row in result['actions']:split_action(row)
        self.last_metrics={key:result.get(key) for key in ('gripper_raw_range','gripper_saturated_count','action_offset_steps','requested_action_offset_steps','action_observation_age_s')}
        return result['actions']
    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:self.proc.wait(3)
            except subprocess.TimeoutExpired:self.proc.kill();self.proc.wait()
        self.log.close()


def log(p,jid,message):
    f=p.var/'jobs'/jid/'output.log';f.parent.mkdir(exist_ok=True)
    with f.open('a') as out:out.write(message+'\n')


def run(p,job,target_factory=None,policy_factory=LivePolicy):
    spec=job['spec'];jid=job['id'];stop=p.stops[jid];target=None;sid=None;policy=None;pool=None;pending=None
    p.update_job(jid,state='RUNNING');log(p,jid,'准备执行会话 · '+spec['mode']+' · '+spec['source'])
    frame_size=None;policy_dim=14;gripper_saturation_reported=[False];work_trajectory=None
    try:
        target=target_factory() if target_factory else ((RosPeerTarget if spec.get('transport')=='ros2' else PeerTarget)(p,spec['target_device_id'],spec['mode']) if spec.get('target_device_id') else LocalTarget(p))
        if isinstance(target,RosPeerTarget):target.ack_timeout=spec.get('ttl_ms',500)/1000+.3
        body={**spec,'record':spec.get('record',False),'leader_profile_version':'synthetic-v1','mapping_version':'identity-v1'}
        model_contract=None
        if spec['source']=='leader':
            leader=p.leader
            with leader.lock:
                if spec.get('handheld_capture'):
                    capture=getattr(p,'handheld_capture',None)
                    if not capture or capture.job_id!=jid or leader.following or leader.home.active or leader.capture_hold.public()['state']!='HELD':raise ValueError('手柄采集保持状态未确认')
                else:
                    # 2026-10-29 用户要求:受力保持不得拦截连接真机/开启跟随——
                    # 采集轮本身就是"受力保持+跟随"的组合。仅拦截真异常:回零
                    # 执行中、保持故障、已在跟随/录制。
                    if getattr(leader,'home',None) and leader.home.active:raise ValueError("示教回零中，请先停止并确认卸力")
                    hold=getattr(leader,'capture_hold',None)
                    if hold is not None and getattr(hold,'error',None):raise ValueError('示教保持故障，请先结束本轮卸力后重试：'+hold.error)
                    if getattr(leader,'following',None):raise ValueError("跟随中请先停止，再修改设备/标定/映射")
                    if getattr(leader,'recording',None):raise ValueError("录制中请先保存或废弃片段，再修改设备/标定/映射")
                leader.following=jid
                state=leader.state();mapped=preview(state,leader.mapping)
            body.update(leader_profile_version=mapped['leader_profile_version'],mapping_version=mapped['mapping_version'],held_joint_names=mapped['held_joint_names'])
        elif spec['source']=='policy':
            mid=safe_id(spec['model_id']);model=p.var/'models'/mid
            m=json.loads((model/'manifest.json').read_text())
            body.update(active_side=m.get('active_side','both'),work_pose=m.get('environment') or {})
            _img_shape=None
            for k,v in (m.get('observation_schema') or {}).items():
                if k.startswith('observation.images.') and isinstance(v.get('shape'),list) and len(v['shape'])==3:
                    _img_shape=v['shape'];break
            frame_size=(int(_img_shape[1]),int(_img_shape[0])) if _img_shape else None  # (W,H)
            if m.get('policy') not in ('smolvla','act','act-smoke'):raise ValueError('实时策略支持ACT或SmolVLA')
            if m.get('action_schema'):policy_dim=validate_model(model,m)
            for f in m['files']:
                if digest(safe_file(model,f['path']))!=f['sha256']:raise ValueError('模型哈希错误')
            model_contract=m.get('action_contract')
            if spec['mode']=='hardware' and (not model_contract or model_contract.get('joint_names')!=JOINT_NAMES):raise ValueError('合成/未绑定模型禁止真机执行')
            if spec['mode']=='hardware' and not spec.get('observe_only'):
                work_trajectory=deployment_trajectory(m.get('environment') or {})
            binding=hashlib.sha256(mid.encode()).hexdigest()
            body.update(leader_profile_version='policy-'+binding,mapping_version='model-'+binding)
            body['action_contract']=model_contract
            p.update_job(jid,phase='loading')
            log(p,jid,"正在加载模型与处理器；加载完成后才创建执行会话")
            policy=policy_factory(p,job,model)
            info=getattr(policy,'info',{})
            p.update_job(jid,policy_engine=info.get('engine'),policy_device=info.get('device'))
            log(p,jid,"模型已加载，正在验证首个动作chunk")
        else:body['source']='leader' # synthetic source is explicitly rehearsal-only at API.
        def predict_latest():
            for attempt in range(4):
                if stop.is_set() or p.closing.is_set():raise ValueError('策略任务已取消')
                started=time.monotonic()
                try:
                    obs=target.observation(spec['cameras'],frame_size);fetched=time.monotonic()
                    if not obs.get('valid'):raise ObservationNotReady('观测陈旧')
                    if spec['mode']=='hardware' and (obs.get('synthetic') or obs.get('contract')!=body['action_contract']):raise ValueError('观测合同/标定变化')
                    ages=[obs.get('feedback_age_s',0.),*obs.get('image_age_s',{}).values()]
                    if any(not isinstance(age,(int,float)) or not math.isfinite(age) or not 0<=age<=1. for age in ages):
                        detail={key:obs.get(key) for key in ('feedback_age_s','image_age_s','observation_transport',
                            'observation_roundtrip_s','observation_elapsed_s','observation_transfer_s')}
                        raise ObservationNotReady('关节/图像观测超过1秒，丢弃并等待新观测：'+json.dumps(detail,ensure_ascii=False))
                    if policy_dim==16:inference_feedback(obs)
                    break
                except (ValueError,httpx.TimeoutException,httpx.ConnectError) as exc:
                    transient=isinstance(exc,(ObservationNotReady,httpx.TimeoutException,httpx.ConnectError)) or any(word in str(exc) for word in ('关节反馈陈旧','相机缓存陈旧','相机观测处理超时'))
                    if not transient or attempt==3:raise
                    p.update_job(jid,phase='waiting_observation',observation_retry=attempt+1)
                    log(p,jid,'本帧观测不可用，丢弃并重新取帧：'+str(exc)[:700])
                    stop.wait(.1)
            actions=policy.predict(obs,spec['task'])
            finished=time.monotonic()
            metrics=getattr(policy,'last_metrics',{})
            if metrics.get('gripper_saturated_count') and not gripper_saturation_reported[0]:
                gripper_saturation_reported[0]=True
                log(p,jid,'夹爪回归输出已投影到物理开度0..1，原始范围='+str(metrics.get('gripper_raw_range')))
            if policy_dim==16:
                ranges={side:[min(row[index] for row in actions),max(row[index] for row in actions)]
                        for side,index in (('left',14),('right',15))}
                metrics.update(policy_gripper_ranges=ranges,observed_gripper_opening=obs.get('gripper_opening'))
                log(p,jid,'策略夹爪目标范围（0闭/1开）：'+json.dumps(ranges,ensure_ascii=False)+'；反馈='+str(obs.get('gripper_opening')))
            p.update_job(jid,observation_ms=round((fetched-started)*1000,1),inference_ms=round((finished-fetched)*1000,1),
                image_age_s=obs.get('image_age_s'),gripper_feedback_age_s=obs.get('gripper_feedback_age_s'),
                gripper_source_feedback_age_s=obs.get('gripper_source_feedback_age_s'),**metrics)
            return actions,started,fetched,finished,obs.get('position_rad')
        first_prediction=None
        if policy:
            p.update_job(jid,phase='preflight')
            first_prediction=predict_latest()
        if spec.get('observe_only'):
            if not policy or spec['source']!='policy' or spec['mode']!='hardware' or spec.get('record'):
                raise ValueError('真实观测只推理参数错误')
            log(p,jid,'真实观测只推理：不恢复姿态，不创建执行会话，不下发动作')
            began_observing=time.monotonic();chunks=0
            duration=float('inf') if spec.get('open_ended') else spec['duration_s']
            while not stop.is_set() and not p.closing.is_set():
                if chunks and time.monotonic()-began_observing>=duration:break
                prediction=first_prediction if chunks==0 else predict_latest()
                chunks+=1
                p.update_job(jid,phase='observing',inference_chunks=chunks,sent=0)
                log(p,jid,f'真实观测推理通过 · chunk={chunks} · 动作数={len(prediction[0])} · 未下发')
                stop.wait(1/spec['fps'])
            p.update_job(jid,state='INTERRUPTED' if p.closing.is_set() else 'CANCELLED' if stop.is_set() else 'SUCCEEDED',
                result={'execution':False,'observe_only':True,'inference_chunks':chunks,'sent':0},progress=100)
            return
        def prepare_motion(operation,rid,*args):
            if stop.is_set() or p.closing.is_set():raise ValueError('策略任务已取消，未开始准备运动')
            p.update_job(jid,preparation_request_id=rid)
            with ThreadPoolExecutor(max_workers=1,thread_name_prefix='policy-prepare') as executor:
                future=executor.submit(operation,*args,rid)
                while True:
                    try:
                        result=future.result(timeout=.05)
                        if stop.is_set() or p.closing.is_set():raise ValueError('策略准备运动已取消')
                        return result
                    except FutureTimeout:
                        if stop.is_set() or p.closing.is_set():
                            try:
                                confirmation=target.cancel_preparation(rid)
                                if not (confirmation.get('stopped') is True or confirmation.get('already_finished') is True):
                                    raise ValueError('远端未确认准备运动停止')
                            except Exception as exc:raise PreparationStopUnconfirmed('准备运动停止未确认：'+str(exc)) from exc
                            try:future.result(timeout=10)
                            except FutureTimeout as exc:raise PreparationStopUnconfirmed('已请求停止，但准备调用尚未结束') from exc
                            except Exception as exc:log(p,jid,'远端停止已确认，准备调用返回：'+str(exc)[:300])
                            raise ValueError('策略准备运动已取消')
        # 采集环境恢复(升降→头部,到位校验):模型记录了采集时环境才自动恢复,
        # 否则明确提示人工确认——相机几何与训练分布一致是视觉策略可用的前提。
        if spec['source']=='policy' and spec['mode']=='hardware':
            if stop.is_set() or p.closing.is_set():raise ValueError('策略任务已取消，未恢复姿态')
            p.update_job(jid,phase='homing',home_verified=False)
            home=target.driver_state()
            if stop.is_set() or p.closing.is_set():raise ValueError('策略任务已取消，未开始安全回HOME')
            if not home.get('valid'):raise ValueError('整机反馈未就绪，不能规划安全回HOME')
            home_sides=safe_home_trajectory(work_trajectory,vector(home['position_rad']))
            if home_sides is not None:
                log(p,jid,'启动先回HOME：沿已录安全轨迹就近接入并反向返回（约%.0f秒），再验证14关节到位'%home_sides['left']['times'][-1])
                prepare_motion(target.return_safe,'ret-home-'+jid[:16],home_sides)
                home=target.driver_state()
            else:log(p,jid,'当前已在HOME，校验后恢复采集环境与作业轨迹')
            if stop.is_set() or p.closing.is_set():raise ValueError('策略任务已取消，未恢复采集环境')
            if not home.get('valid') or max(abs(q) for q in vector(home['position_rad']))>.05:
                raise ValueError('HOME未确认到位，未进入作业轨迹或策略执行')
            p.update_job(jid,home_verified=True,home_position_rad=home['position_rad'][:],home_offset_rad=max(abs(q) for q in home['position_rad']))
            log(p,jid,'HOME到位已确认')
            p.update_job(jid,phase='restoring')
            environment=m.get('environment') or {};restore={}
            if isinstance(environment.get('lift_position_m'),(int,float)) and math.isfinite(environment['lift_position_m']):
                restore['lift']={'position_m':float(environment['lift_position_m'])}
            if isinstance(environment.get('head'),dict) and any(environment['head'].get(k) is not None for k in ('pitch_deg','yaw_deg')):
                restore['head']={k:float(environment['head'][k]) for k in ('pitch_deg','yaw_deg') if environment['head'].get(k) is not None}
            if restore:
                if stop.is_set() or p.closing.is_set():raise ValueError('策略任务已取消，未恢复升降/头部')
                log(p,jid,'正在恢复模型记录的采集环境（先升降后头部，到位后重新观测）：'+ '、'.join([n for n,b in (('升降','lift' in restore),('头部','head' in restore)) if b]))
                target.body_restore(restore)
            # Only validated robot logical waypoints may prepare the work pose.
            # Raw teaching trajectories are rejected before HOME, never skipped.
            trajectory=work_trajectory
            if trajectory is not None:
                state=target.driver_state()
                if not state.get('valid'):raise ValueError('整机反馈未就绪，不能沿作业轨迹回位')
                current=vector(state['position_rad']);need=False
                if max(abs(q) for q in current)>.05:
                    raise ValueError('进入作业轨迹前HOME姿态已变化，停止准备运动')
                for side,base in (('left',0),('right',7)):
                    if max(abs(a-b) for a,b in zip(current[base:base+7],trajectory[side]['positions'][-1]))>.1:need=True
                if need:
                    exec_sides=synchronized_preparation(trajectory,current,velocity=PREPARATION_VELOCITY)
                    log(p,jid,'整机沿已录作业轨迹回到作业姿态（约%.0f秒，途经点执行），完成后重新观测'%max(max(exec_sides[s]['times']) for s in exec_sides))
                    if stop.is_set() or p.closing.is_set():raise ValueError('策略任务已取消，未进入作业轨迹')
                    prepare_motion(target.return_safe,'ret-'+jid[:20],exec_sides)
                else:
                    log(p,jid,'双臂已在作业姿态附近，跳过轨迹回位')
                actual=target.driver_state()
                expected=trajectory['left']['positions'][-1]+trajectory['right']['positions'][-1]
                if not actual.get('valid'):raise ValueError('作业轨迹执行后反馈无效，尚未进入策略执行')
                error=max(abs(a-b) for a,b in zip(vector(actual['position_rad']),expected))
                p.update_job(jid,work_pose_verified=error<=.1,work_pose_error_rad=error)
                if error>.1:raise ValueError('整机尚未到达模型作业姿态（最大偏差%.3frad），尚未进入策略执行'%error)
                log(p,jid,'作业姿态14关节到位已确认，重新采集当前图像/关节后执行策略')
            elif not restore:
                log(p,jid,'此模型未记录采集环境（升降/头部），请人工确认已调回采集时位置后再继续')
        # Hardware contract fetched before session creation; no motion occurs on observation read.
        if spec['mode']=='hardware' and not policy:
            # 2026-11-03 用户要求:观测走ROS直订阅——提前预热相机feed(首次
            # 启动worker最多约12秒),避免首帧观测超时。
            if p.config.get('role')=='collector':
                from .camera_feed import ensure as _ensure_feed
                _feed=_ensure_feed(p)
                if _feed is not None:_feed.set_subscription(True)
            # 2026-11-03 现场修正:轨迹回位刚结束时Driver1反馈可能瞬时陈旧——
            # 启动期观测带重试(跟随中失败仍按原语义结束会话)。
            obs=None
            for _attempt in range(4):
                try:
                    obs=target.driver_state() if spec['source']=='leader' and not spec.get('record') else target.observation(spec['cameras'],frame_size)
                    break
                except Exception as exc:
                    if _attempt==3:raise
                    log(p,jid,'观测未就绪（'+str(exc)[:100]+'），1秒后重试')
                    time.sleep(1.)
            if spec['source']=='policy' and obs['contract']!=model_contract:raise ValueError('模型/H1动作合同不匹配')
            body['action_contract']=obs['contract']
        # Session creation can take seconds. Discard the preflight output and
        # sample AFTER begin, while refreshing the driver's lease at the held pose.
        if policy and spec['mode']=='hardware':
            first_prediction=None
        first_chunk=first_prediction[0] if first_prediction else None
        if stop.is_set() or p.closing.is_set():raise ValueError('跟随已取消，未创建执行会话')
        s=target.begin(body,jid);sid=s['id'];current=s['last_target_rad'][:]
        p.update_job(jid,session_id=sid)
        if spec.get('handheld_capture'):p.handheld_capture.attach(s)
        held=body.get('held_joint_names',[])
        if held and s.get('spec',{}).get('held_joint_names')!=held:raise ValueError('整机未确认J7保持合同，请更新采集端')
        hold_positions={n:current[i] for i,n in enumerate(JOINT_NAMES) if n in held}
        offsets=[0.]*14
        gripper_mapping=None
        if spec['source']=='leader':
            mapped=preview(state,leader.mapping,hold_positions)
            # 爪子映射随关节映射同版本;两侧都未标定时整帧不带爪子字段。
            gripper_mapping=preview_gripper(state,leader.mapping)
            if all(v is None for v in gripper_mapping):gripper_mapping=None
            if spec.get('start_mode','absolute')=='relative':
                offsets=[a-b for a,b in zip(current,mapped['position_rad'])]
                p.update_job(jid,start_mode='relative',leader_offsets_rad=offsets)
                log(p,jid,'从当前姿态起步：只跟随示教变化量，不追赶启动前姿态差')
            mapped['position_rad']=[q+offset for q,offset in zip(mapped['position_rad'],offsets)]
        began=time.monotonic();duration=float('inf') if spec.get('continuous') or spec.get('open_ended') else min(59,spec['duration_s']);seq=0;last_source_seq=None;sent=0;reported_at=0.;slow_inference_reported=[False]
        initial_goal=mapped['position_rad'] if spec['source']=='leader' else (split_action(first_chunk[0])[0] if first_chunk else current)
        def bounded_goal(values):
            if spec.get('speed_mode')!='source':return values
            return [max(b['minimum_rad'],min(b['maximum_rad'],q)) for q,b in zip(values,s['joint_limits'])]
        initial_goal=bounded_goal(vector(initial_goal))
        if spec.get('handheld_capture'):
            errors=[] if (getattr(p.handheld_capture,'round_pose',None) or getattr(p.handheld_capture,'setting_pose',False)) else capture_pose_errors(mapped['position_rad'],current)
            if errors:raise ValueError('首次准备后电机姿态不一致：'+'；'.join(errors))
            initial_goal=current[:]
        if policy:
            log(p,jid,'准备流程完成；丢弃准备前预测，按新观测执行策略，保留驱动目标连续性保护')
            goal=current[:]
        else:
            align_deadline=float('inf') if spec.get('continuous') else began+min(30,duration)
            while max(abs(a-b) for a,b in zip(initial_goal,current))>.05:
                if stop.is_set() or p.closing.is_set():break
                if time.monotonic()>align_deadline:raise ValueError('起始对齐超时，请缩小姿态差后重试')
                if spec['source']=='leader':
                    latest=leader.state()
                    if not latest.get('valid') or latest['leader_profile_version']!=body['leader_profile_version'] or latest['mapping_version']!=body['mapping_version']:raise ValueError('；'.join(latest.get('readiness_errors') or ['起始对齐时示教状态或版本失效']))
                    if spec.get('speed_mode')=='source':initial_goal=bounded_goal(preview(latest,leader.mapping,hold_positions)['position_rad'])
                if isinstance(target,RosPeerTarget):
                    latest_ack=target.ros.latest_ack(sid)
                    state={'valid':latest_ack.get('accepted',False),'active_id':sid,'position_rad':latest_ack['position_rad']} if latest_ack else {'valid':True,'active_id':sid,'position_rad':current}
                else:state=target.state(sid)
                if not state.get('valid') or state.get('active_id')!=sid:raise ValueError('起始对齐时驱动结束')
                current=vector(state['position_rad'])
                scale=min(1,.2/max(.000001,max(abs(a-b) for a,b in zip(initial_goal,current))))
                goal=[hold_positions[n] if n in held else b+(a-b)*scale for n,a,b in zip(JOINT_NAMES,initial_goal,current)];seq+=1
                target.update(sid,{'seq':seq,'joint_names':JOINT_NAMES,'position_rad':goal,'unit':'rad','phase':'aligning',
                    **({'velocity_rad_s':[0.]*14} if spec.get('velocity_mode')=='adaptive' else {}),
                    'leader_profile_version':body['leader_profile_version'],'mapping_version':body['mapping_version']})
                if time.monotonic()-reported_at>=.2:
                    p.update_job(jid,phase='aligning',sent=seq,transport=spec.get('transport','http'),alignment_error_deg=math.degrees(max(abs(a-b) for a,b in zip(initial_goal,current))))
                    log(p,jid,f'seq={seq} 正在对齐示教逻辑角；对齐帧不作为示教标签');reported_at=time.monotonic()
                stop.wait(.02 if spec.get('transport')=='ros2' else .1)
        current=goal if seq else current
        held_updates=0;last_keepalive=time.monotonic();last_policy_gripper=None
        velocity_wait_started=None
        keepalive_period=min(.2,spec.get('ttl_ms',1000)/3000.)
        def keep_policy_target(waiting=True):
            nonlocal seq,held_updates,last_keepalive
            channel=p.handheld_capture.channel() if spec.get('handheld_capture') else None
            seq+=1
            ack=target.update(sid,{'seq':seq,'joint_names':JOINT_NAMES,'position_rad':channel['position_rad'][:] if channel and channel.get('holding') else current[:],
                'unit':'rad','phase':'aligning' if waiting else 'following','leader_profile_version':body['leader_profile_version'],
                'mapping_version':body['mapping_version'],
                **({'capture_generation':channel['generation'],'capture_state':channel.get('capture_state')} if channel else {}),
                **({'velocity_rad_s':[0.]*14} if spec.get('velocity_mode')=='adaptive' else {}),
                **({'gripper_position':last_policy_gripper[:]} if last_policy_gripper is not None else {})})
            if ack.get('seq')!=seq:raise ValueError('保持目标确认序号错误')
            held_updates+=1;last_keepalive=time.monotonic()
            p.update_job(jid,phase='waiting_inference' if waiting else 'following',held_updates=held_updates,sent=sent,session_id=sid)
        if policy:
            pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='policy-inference')
            log(p,jid,'策略动作按所选限速匹配播放时长，执行短块后重新观测；等待期间保持目标，可随时停止')
        while not stop.is_set() and not p.closing.is_set() and time.monotonic()-began<duration:
            if spec['source']=='leader':
                state=leader.state();mapped=preview(state,leader.mapping,hold_positions)
                if mapped['leader_profile_version']!=body['leader_profile_version'] or mapped['mapping_version']!=body['mapping_version']:raise ValueError('示教版本变化，结束本集')
                goals=[[q+offset for q,offset in zip(mapped['position_rad'],offsets)]];interval=.02 if spec.get('transport')=='ros2' else .05
                capture_channel=p.handheld_capture.channel() if spec.get('handheld_capture') else None
                if spec.get('velocity_mode')=='adaptive':
                    frozen=[s for s in ('left','right') if capture_channel and (capture_channel.get('holding') or capture_channel.get('sides_held',{}).get(s))]
                    try:leader_velocity=preview_velocity(state,leader.mapping,held_sides=frozen)
                    except VelocityNotReady as exc:
                        now=time.monotonic()
                        if velocity_wait_started is None:
                            velocity_wait_started=now;log(p,jid,str(exc)+'；保持上一目标，等待反馈恢复')
                        if now-velocity_wait_started>.5:raise ValueError(str(exc)+'；等待0.5秒未恢复，停止跟随') from exc
                        if now-last_keepalive>=keepalive_period:keep_policy_target()
                        p.update_job(jid,phase='waiting_feedback')
                        stop.wait(.02);continue
                    if velocity_wait_started is not None:
                        log(p,jid,'示教速度反馈已恢复，继续跟随');velocity_wait_started=None
                if state['seq']==last_source_seq:stop.wait(.01);continue
                last_source_seq=state['seq']
                if capture_channel and capture_channel['holding']:goals=[capture_channel['position_rad'][:]]
                elif capture_channel and capture_channel.get('single_side'):
                    # 单条示教：卸力侧实时跟随，保持侧锚定在切换时的位置（含起步偏移）。
                    # 注意不得复用外层held（J7保持名单），否则跟随帧构造观测时报"保持关节合同错误"。
                    goals=[capture_positions(mapped['position_rad'],offsets,capture_channel)]
            elif spec['source']=='policy':
                if first_prediction is not None:
                    prediction=first_prediction;first_prediction=None
                else:
                    # Replan from observations taken after the preceding block,
                    # never precompute another block from its starting pose.
                    pending=pool.submit(predict_latest);prediction=None
                    while not stop.is_set() and not p.closing.is_set() and time.monotonic()-began<duration:
                        try:prediction=pending.result(timeout=.05);break
                        except FutureTimeout:
                            if time.monotonic()-last_keepalive>=keepalive_period:keep_policy_target()
                    if prediction is None:break
                    pending=None
                goals,predicted_at,chunk_fetched,completed_at,prediction_state=prediction
                if not 1<=len(goals)<=50:raise ValueError('策略chunk长度错误')
                if time.monotonic()-completed_at>2.:
                    log(p,jid,'已完成策略结果排队超过2秒，丢弃并根据新观测重新计算')
                    continue
                compute_s=max(0.,completed_at-predicted_at)
                interval=max(1/spec['fps'],compute_s/len(goals))
                playback_intervals=policy_action_intervals(goals,prediction_state if prediction_state is not None else current,interval,body.get('velocity',.05))
                # Reobserve instead of stretching an entire old-image chunk
                # arbitrarily long. A single slow target is still cancellable.
                count=1;planned_s=playback_intervals[0]
                for planned_interval in playback_intervals[1:]:
                    if planned_s+planned_interval>2.:break
                    planned_s+=planned_interval;count+=1
                p.update_job(jid,policy_playback_points=count,policy_predicted_points=len(goals),policy_playback_ms=round(planned_s*1000,1))
                goals=goals[:count];playback_intervals=playback_intervals[:count]
                # Limit post-completion queuing/playback, not time spent computing
                # while holding the last accepted target. The worker retains its timeout.
                action_deadline=completed_at+max(2.,sum(playback_intervals)+1.)
                p.update_job(jid,chunk_compute_ms=round(compute_s*1000,1),chunk_queue_ms=round((time.monotonic()-completed_at)*1000,1))
                if compute_s>2. and not slow_inference_reported[0]:
                    slow_inference_reported[0]=True
                    fetch_s=chunk_fetched-predicted_at
                    log(p,jid,f'每块计算耗时 {compute_s:.1f} 秒（观测 {fetch_s:.1f}s + 推理 {completed_at-chunk_fetched:.2f}s）；计算期间保持，动作按实测耗时放慢执行')
            else:
                goals=[[.025*math.sin(time.monotonic()-began+i*.1) for i in range(14)]];interval=.05
            for goal_index,goal in enumerate(goals):
                if policy:interval=playback_intervals[goal_index]
                if stop.is_set() or p.closing.is_set() or time.monotonic()-began>=duration:break
                sending_at=time.monotonic()
                if policy and sending_at>action_deadline:
                    log(p,jid,'本块播放已超过计划时长，丢弃剩余动作并重新观测')
                    break
                goal,policy_gripper=split_action(goal)
                # Start alignment and subsequent targets share Driver1's speed-limited stream.
                # Large source discontinuities are rejected instead of silently rewriting labels.
                if spec.get('speed_mode')!='source' and spec['source']!='policy' and any(abs(a-b)>.35 for a,b in zip(goal,current)):raise ValueError('起始差值/目标跳变超过0.35rad，请先对齐姿态')
                seq+=1
                payload={'seq':seq,'joint_names':JOINT_NAMES,'position_rad':goal,'unit':'rad',
                    'leader_profile_version':body['leader_profile_version'],'mapping_version':body['mapping_version']}
                if spec.get('handheld_capture'):
                    payload['capture_generation']=capture_channel['generation']
                    payload['capture_state']=capture_channel.get('capture_state')
                    if capture_channel['holding']:payload['phase']='aligning'
                if policy_gripper is not None:payload['gripper_position']=policy_gripper
                if spec['source']=='leader' and len(state.get('joints',[]))==14:
                    by_name={j['name']:j for j in state['joints']}
                    payload['leader_observation']={'seq':state['seq'],'joint_names':JOINT_NAMES,
                        'position_rad':source_vector([None if n in held else by_name[n]['position_rad'] for n in JOINT_NAMES],held),
                        'raw_motor_rad':source_vector([by_name[n].get('raw_rad') if by_name[n].get('raw_valid') else None for n in JOINT_NAMES],held),
                        'held_joint_names':held,
                        'feedback_age_max_s':max(by_name[n]['feedback_age_s'] for n in JOINT_NAMES if n not in held),
                        'frame_span_s':state.get('control_frame_span_s',state['frame_span_s'])}
                if spec.get('velocity_mode')=='adaptive':payload['velocity_rad_s']=leader_velocity
                if gripper_mapping is not None:
                    # 对齐阶段不带爪子;跟随帧每帧重算,未标定/不新鲜的侧保持不动(-1)。
                    try:opening=preview_gripper(state,leader.mapping)
                    except ValueError as exc:raise ValueError('示教爪子标定无效，结束本集: '+str(exc))
                    payload['gripper_position']=[(-1. if v is None else v) for v in opening]
                if spec.get('handheld_capture') and capture_channel and capture_channel['holding']:
                    payload['velocity_rad_s']=[0.]*14
                    payload.pop('gripper_position',None)
                if spec.get('handheld_capture') and capture_channel and capture_channel.get('replay'):
                    # v3 轨迹回放：整机跟随示教臂回放动作，速度前馈清零、夹爪不命令
                    payload['velocity_rad_s']=[0.]*14
                    payload['gripper_position']=[-1.,-1.]
                    payload['phase']='aligning'
                if spec.get('handheld_capture') and capture_channel and capture_channel.get('single_side') and not capture_channel['holding']:
                    # 单条示教：保持侧速度清零、夹爪不命令（-1），卸力侧正常
                    sides_held=capture_channel.get('sides_held',{})
                    if payload.get('velocity_rad_s') is not None:
                        for side in ('left','right'):
                            if sides_held.get(side):
                                lo=0 if side=='left' else 7
                                payload['velocity_rad_s'][lo:lo+7]=[0.]*7
                    if isinstance(payload.get('gripper_position'),list):
                        for index,side in enumerate(('left','right')):
                            if sides_held.get(side):payload['gripper_position'][index]=(capture_channel.get('gripper_hold') or [-1.,-1.])[index]
                scope_spec={**body,'scope_ready':capture_channel.get('scope_ready',False)} if spec.get('handheld_capture') and capture_channel else body
                payload['position_rad'],scoped_grippers,scoped_velocities=apply_scope(scope_spec,payload['position_rad'],payload.get('gripper_position'),payload.get('velocity_rad_s'))
                if scoped_grippers is not None:payload['gripper_position']=scoped_grippers
                if scoped_velocities is not None:payload['velocity_rad_s']=scoped_velocities
                ack=target.update(sid,payload)
                if ack.get('seq')!=seq:raise ValueError('目标确认序号错误')
                current=goal;sent+=1;last_keepalive=time.monotonic()
                if payload.get('gripper_position') is not None:last_policy_gripper=payload['gripper_position'][:]
                if not ack.get('queued') or time.monotonic()-reported_at>=.2:
                    p.update_job(jid,session_id=sid,sent=sent,published_seq=seq,receive_hz=ack.get('receive_hz'),ack_rtt_ms=ack.get('ack_rtt_ms'),native_update_ms=ack.get('update_ms'),ack_seq=ack.get('ack_seq',seq),ack_stale=ack.get('ack_stale',False),transport=spec.get('transport','http'),velocity_mode=spec.get('velocity_mode','constant'),phase='holding' if spec.get('handheld_capture') and capture_channel['holding'] else 'following',elapsed_s=time.monotonic()-began,joint_limit_names=ack.get('joint_limit_names',[]),velocity_limited=ack.get('velocity_limited',False),send_hz=sent/max(.001,time.monotonic()-began),dataset_id=s.get('dataset_id'),progress=0 if spec.get('continuous') or spec.get('open_ended') else min(99,int(100*(time.monotonic()-began)/spec['duration_s'])))
                    message=f'seq={seq} ROS2已发布，整机确认到{ack.get("ack_seq",0)}'
                    if ack.get('ack_stale'):message+='；确认超时，整机保持中，链路恢复后自动继续'
                    log(p,jid,message if ack.get('queued') else f'seq={seq} 双臂目标已确认')
                    reported_at=time.monotonic()
                wait_until=min(sending_at+interval,began+duration)
                if policy:
                    while not stop.is_set() and not p.closing.is_set() and time.monotonic()<wait_until:
                        if time.monotonic()-last_keepalive>=keepalive_period:keep_policy_target(waiting=False)
                        stop.wait(min(.05,max(0,wait_until-time.monotonic())))
                else:stop.wait(max(0,wait_until-time.monotonic()))
        final=target.stop(sid,fault=p.handheld_capture.error) if spec.get('handheld_capture') else target.stop(sid)
        sid=None
        if final['state']!='STOPPED':raise ValueError('执行会话异常结束: '+final['state'])
        success=not stop.is_set() and not p.closing.is_set()
        result={'mode':spec['mode'],'execution':spec['mode']=='hardware','sent':sent,'session_id':s['id'],'session_state':final['state'],'dataset_id':s.get('dataset_id'),'start_mode':spec.get('start_mode','absolute'),'leader_offsets_rad':offsets,'transport':spec.get('transport','http'),'velocity_mode':spec.get('velocity_mode','constant'),'continuous':spec.get('continuous',False),'speed_mode':spec.get('speed_mode','limited'),'held_updates':held_updates}
        atomic_json(p.var/'jobs'/jid/'result.json',result)
        p.update_job(jid,state='SUCCEEDED' if success else ('INTERRUPTED' if p.closing.is_set() else 'CANCELLED'),progress=100,result=result)
    except Exception as exc:
        if spec.get('handheld_capture'):p.handheld_capture.fault(str(exc),'failed')
        log(p,jid,'任务结束: '+str(exc)[:500])
        stop_unconfirmed=isinstance(exc,PreparationStopUnconfirmed) or '停止未确认' in str(exc) or '停止状态无法确认' in str(exc)
        p.update_job(jid,state='FAILED' if stop_unconfirmed else ('INTERRUPTED' if p.closing.is_set() else 'CANCELLED') if stop.is_set() or p.closing.is_set() else 'FAILED',error=str(exc)[:500])
    finally:
        stop.set()
        # 策略/演练观测可能开启了相机直订阅;空闲时关闭,worker零CPU
        # (录制会话由录制器自行管理订阅,不受影响——策略运行不录制)。
        if spec['mode']=='hardware' and p.config.get('role')=='collector' and spec['source']=='policy':
            _feed=getattr(p,'camera_feed',None)
            if _feed is not None:
                try:_feed.set_subscription(False)
                except Exception:pass
        if sid and target:
            try:
                if spec.get('handheld_capture'):target.stop(sid,fault=p.handheld_capture.error)
                else:target.stop(sid)
            except Exception as exc:log(p,jid,'结束请求失败，等待驱动watchdog: '+str(exc)[:200])
        if policy:policy.close()
        if pool:pool.shutdown(wait=True,cancel_futures=True)
        if target:target.close()
        if spec['source']=='leader':
            with p.leader.lock:
                if getattr(p.leader,'following',None)==jid:p.leader.following=None
