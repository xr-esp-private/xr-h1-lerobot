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
from .leader.mapping import source_vector,preview_velocity,preview_gripper,capture_pose_errors
from .policy_schema import split_action,dimension,validate_model


class PeerTarget:
    def __init__(self,p,did,mode="hardware"):
        peer=p.paired(safe_id(did))
        if peer['role']!='collector':raise ValueError('目标必须为已配对采集端')
        self.client=p.peer_client(peer,timeout=5);self.mode=mode;self.session_id=None
    def call(self,path,body=None,key=None,timeout=None):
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
    def observation(self,cameras):return self.call('follow-observation?cameras='+','.join(cameras)+'&mode='+self.mode+('&sid='+self.session_id if self.session_id else ''))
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
    def __init__(self,p):
        from .follow_execution import Execution
        self.engine=Execution(p);self.closed=False
    def begin(self,body,key):
        if body.get('mode')!='rehearsal':raise ValueError('本机只支持软件演练')
        return self.engine.begin({**body,'record':False},'admin',key)
    def update(self,sid,body):return self.engine.update(sid,body,'admin')
    def stop(self,sid):return self.engine.stop(sid,'admin')
    def get(self,sid):self.engine.poll();return self.engine.get(sid,'admin')
    def state(self,sid):return self.engine.snapshot()
    def observation(self,cameras):
        # Embedded JPEG is only for exercising the worker protocol, never a real observation.
        from .follow_driver import rehearsal_observation
        return rehearsal_observation(self.engine.snapshot()['position_rad'] if self.engine.driver else [0.]*14,cameras)
    def close(self):self.engine.close()


class LivePolicy:
    def __init__(self,p,job,model):
        self.job=job;self.p=p
        log=p.var/'jobs'/job['id']/'policy.log';log.parent.mkdir(exist_ok=True)
        self.log=log.open('a');self.proc=subprocess.Popen([str(p.root/'.venv-lerobot/bin/python'),
            str(p.root/'tools/live_policy_worker.py'),str(model/'checkpoint/policy')],cwd=p.root,
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self.log,text=True,bufsize=1,start_new_session=True,
            env={**os.environ,'HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1','PYTHONUNBUFFERED':'1'})
        p.processes[job['id']]=self.proc
        try:
            ready=self.read(120)
            if ready.get('ready') is not True:raise ValueError('策略加载失败')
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
        self.proc.stdin.write(json.dumps({'observation':obs,'task':task},allow_nan=False)+'\n');self.proc.stdin.flush()
        result=self.read(30)
        if result.get('error') or not result.get('actions_postprocessed'):raise ValueError('推理未反归一化或失败: '+str(result.get('error')))
        for row in result['actions']:split_action(row)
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
            if m.get('policy') not in ('smolvla','act','act-smoke'):raise ValueError('实时策略支持ACT或SmolVLA')
            if m.get('action_schema'):validate_model(model,m)
            for f in m['files']:
                if digest(safe_file(model,f['path']))!=f['sha256']:raise ValueError('模型哈希错误')
            model_contract=m.get('action_contract')
            if spec['mode']=='hardware' and (not model_contract or model_contract.get('joint_names')!=JOINT_NAMES):raise ValueError('合成/未绑定模型禁止真机执行')
            binding=hashlib.sha256(mid.encode()).hexdigest()
            body.update(leader_profile_version='policy-'+binding,mapping_version='model-'+binding)
            body['action_contract']=model_contract
            log(p,jid,"正在加载模型与处理器；加载完成后才创建执行会话")
            policy=policy_factory(p,job,model)
            log(p,jid,"模型已加载，正在验证首个动作chunk")
        else:body['source']='leader' # synthetic source is explicitly rehearsal-only at API.
        # Hardware contract fetched before session creation; no motion occurs on observation read.
        if spec['mode']=='hardware':
            obs=target.driver_state() if spec['source']=='leader' and not spec.get('record') else target.observation(spec['cameras'])
            if spec['source']=='policy' and obs['contract']!=model_contract:raise ValueError('模型/H1动作合同不匹配')
            body['action_contract']=obs['contract']
        def predict_latest():
            started=time.monotonic();obs=target.observation(spec['cameras'])
            if not obs.get('valid'):raise ValueError('观测陈旧')
            if spec['mode']=='hardware' and (obs.get('synthetic') or obs.get('contract')!=body['action_contract']):raise ValueError('观测合同/标定变化')
            return policy.predict(obs,spec['task']),started
        first_prediction=predict_latest() if policy else None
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
        began=time.monotonic();duration=float('inf') if spec.get('continuous') else min(59,spec['duration_s']);seq=0;last_source_seq=None;sent=0;reported_at=0.
        initial_goal=mapped['position_rad'] if spec['source']=='leader' else (split_action(first_chunk[0])[0] if first_chunk else current)
        def bounded_goal(values):
            if spec.get('speed_mode')!='source':return values
            return [max(b['minimum_rad'],min(b['maximum_rad'],q)) for q,b in zip(values,s['joint_limits'])]
        initial_goal=bounded_goal(vector(initial_goal))
        if spec.get('handheld_capture'):
            errors=[] if (getattr(p.handheld_capture,'round_pose',None) or getattr(p.handheld_capture,'setting_pose',False)) else capture_pose_errors(mapped['position_rad'],current)
            if errors:raise ValueError('首次准备后电机姿态不一致：'+'；'.join(errors))
            initial_goal=current[:]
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
        if policy:
            pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='policy-prefetch')
            pending=pool.submit(predict_latest)
            if seq:
                # After a lengthy initial alignment, refresh visual input while holding the
                # aligned pose. These explicit alignment updates never become expert labels.
                while not pending.done():
                    if stop.is_set() or p.closing.is_set():raise ValueError('策略任务已取消')
                    if time.monotonic()-began>=duration:raise ValueError('对齐及首帧推理超过会话时长')
                    current=vector(target.state(sid)['position_rad']);seq+=1
                    target.update(sid,{'seq':seq,'joint_names':JOINT_NAMES,'position_rad':current,'unit':'rad','phase':'aligning',
                        'leader_profile_version':body['leader_profile_version'],'mapping_version':body['mapping_version']})
                    stop.wait(.1)
                first_prediction=pending.result();pending=pool.submit(predict_latest)
        while not stop.is_set() and not p.closing.is_set() and time.monotonic()-began<duration:
            if spec['source']=='leader':
                state=leader.state();mapped=preview(state,leader.mapping,hold_positions)
                if mapped['leader_profile_version']!=body['leader_profile_version'] or mapped['mapping_version']!=body['mapping_version']:raise ValueError('示教版本变化，结束本集')
                if state['seq']==last_source_seq:stop.wait(.01);continue
                last_source_seq=state['seq'];goals=[[q+offset for q,offset in zip(mapped['position_rad'],offsets)]];interval=.02 if spec.get('transport')=='ros2' else .05
                capture_channel=p.handheld_capture.channel() if spec.get('handheld_capture') else None
                if capture_channel and capture_channel['holding']:goals=[capture_channel['position_rad'][:]]
                elif capture_channel and capture_channel.get('single_side'):
                    # 单条示教：卸力侧实时跟随，保持侧锚定在切换时的位置（含起步偏移）。
                    # 注意不得复用外层held（J7保持名单），否则跟随帧构造观测时报"保持关节合同错误"。
                    goal0=[q+offset for q,offset in zip(mapped['position_rad'],offsets)]
                    sides_held=capture_channel.get('sides_held',{});parked=capture_channel.get('side_parked',{})
                    for side in ('left','right'):
                        if sides_held.get(side) and side in parked:
                            lo=0 if side=='left' else 7
                            goal0[lo:lo+7]=[q+offset for q,offset in zip(parked[side],offsets[lo:lo+7])]
                    goals=[goal0]
            elif spec['source']=='policy':
                log(p,jid,'读取实时策略chunk；后台正在计算下一组')
                if first_prediction is not None:
                    goals,predicted_at=first_prediction;first_prediction=None
                else:
                    while True:
                        if stop.is_set() or p.closing.is_set():raise ValueError('策略任务已取消')
                        try:goals,predicted_at=pending.result(timeout=.1);break
                        except FutureTimeout:
                            if time.monotonic()-began>=duration:raise ValueError('策略等待超过会话时长')
                            continue
                    pending=pool.submit(predict_latest)
                interval=1/spec['fps']
                if not 1<=len(goals)<=50:raise ValueError('策略chunk长度错误')
            else:
                goals=[[.025*math.sin(time.monotonic()-began+i*.1) for i in range(14)]];interval=.05
            for goal in goals:
                if stop.is_set() or p.closing.is_set() or time.monotonic()-began>=duration:break
                sending_at=time.monotonic()
                if policy and sending_at-predicted_at>2.:raise ValueError('策略观测/输出年龄超过2秒，结束会话')
                goal,policy_gripper=split_action(goal)
                # Start alignment and subsequent targets share Driver1's speed-limited stream.
                # Large source discontinuities are rejected instead of silently rewriting labels.
                if spec.get('speed_mode')!='source' and any(abs(a-b)>.35 for a,b in zip(goal,current)):raise ValueError('起始差值/目标跳变超过0.35rad，请先对齐姿态')
                seq+=1
                payload={'seq':seq,'joint_names':JOINT_NAMES,'position_rad':goal,'unit':'rad',
                    'leader_profile_version':body['leader_profile_version'],'mapping_version':body['mapping_version']}
                if spec.get('handheld_capture'):
                    payload['capture_generation']=capture_channel['generation']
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
                if spec.get('velocity_mode')=='adaptive':payload['velocity_rad_s']=preview_velocity(state,leader.mapping)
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
                            if sides_held.get(side):payload['gripper_position'][index]=-1
                ack=target.update(sid,payload)
                if ack.get('seq')!=seq:raise ValueError('目标确认序号错误')
                current=goal;sent+=1
                if not ack.get('queued') or time.monotonic()-reported_at>=.2:
                    p.update_job(jid,session_id=sid,sent=sent,published_seq=seq,receive_hz=ack.get('receive_hz'),ack_rtt_ms=ack.get('ack_rtt_ms'),native_update_ms=ack.get('update_ms'),ack_seq=ack.get('ack_seq',seq),ack_stale=ack.get('ack_stale',False),transport=spec.get('transport','http'),velocity_mode=spec.get('velocity_mode','constant'),phase='holding' if spec.get('handheld_capture') and capture_channel['holding'] else 'following',elapsed_s=time.monotonic()-began,joint_limit_names=ack.get('joint_limit_names',[]),velocity_limited=ack.get('velocity_limited',False),send_hz=sent/max(.001,time.monotonic()-began),dataset_id=s.get('dataset_id'),progress=0 if spec.get('continuous') else min(99,int(100*(time.monotonic()-began)/spec['duration_s'])))
                    message=f'seq={seq} ROS2已发布，整机确认到{ack.get("ack_seq",0)}'
                    if ack.get('ack_stale'):message+='；确认超时，整机保持中，链路恢复后自动继续'
                    log(p,jid,message if ack.get('queued') else f'seq={seq} 双臂目标已确认')
                    reported_at=time.monotonic()
                stop.wait(max(0,interval-(time.monotonic()-sending_at)))
        final=target.stop(sid,fault=p.handheld_capture.error) if spec.get('handheld_capture') else target.stop(sid)
        sid=None
        if final['state']!='STOPPED':raise ValueError('执行会话异常结束: '+final['state'])
        success=not stop.is_set() and not p.closing.is_set()
        result={'mode':spec['mode'],'execution':spec['mode']=='hardware','sent':sent,'session_id':s['id'],'session_state':final['state'],'dataset_id':s.get('dataset_id'),'start_mode':spec.get('start_mode','absolute'),'leader_offsets_rad':offsets,'transport':spec.get('transport','http'),'velocity_mode':spec.get('velocity_mode','constant'),'continuous':spec.get('continuous',False),'speed_mode':spec.get('speed_mode','limited')}
        atomic_json(p.var/'jobs'/jid/'result.json',result)
        p.update_job(jid,state='SUCCEEDED' if success else ('INTERRUPTED' if p.closing.is_set() else 'CANCELLED'),progress=100,result=result)
    except Exception as exc:
        if spec.get('handheld_capture'):p.handheld_capture.fault(str(exc),'failed')
        log(p,jid,'任务结束: '+str(exc)[:500])
        p.update_job(jid,state=('INTERRUPTED' if p.closing.is_set() else 'CANCELLED') if stop.is_set() or p.closing.is_set() else 'FAILED',error=str(exc)[:500])
    finally:
        stop.set()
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
