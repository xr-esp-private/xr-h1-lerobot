"""Persistent collector sessions with explicit hardware opt-in and no automatic resume."""
import copy
import hashlib
import json
import os
import threading
import time
import uuid
import secrets
import math
from .core import safe_id,utc
from .action_adapter import JOINT_NAMES,finite
from .follow_driver import FakeDriver,SystemDriver,vector
from .action_recording import ActionRecorder
from .follow_audit import DiagnosticAudit
from .leader.mapping import source_vector
from .capture_scope import active_side, apply_scope

ACTIVE={'STARTING','ACTIVE','STOPPING'}

class Execution:
    def __init__(self,p,factory=None,clock=time.monotonic,recorder_factory=ActionRecorder):
        self.p=p;self.factory=factory;self.clock=clock;self.recorder_factory=recorder_factory
        self.last_snapshot=None;self.snapshot_at=0.;self.live_record=None;self.audit=None
        self.lock=threading.RLock();self.driver=None;self.recorder=None;self.last_recorder=None;self.deadline=0;self.session_deadline=0;self.live_id=None
        for s in p.db.all('follow-execution'):
            if s['state'] in ACTIVE:s.update(state='INTERRUPTED',reason='service_restart',ended_at=utc());self.save(s)
    def save(self,s):
        self.p.db.put('follow-execution',s['id'],s)
        if s['id']==self.live_id:self.live_record=copy.deepcopy(s)
        return s
    def get(self,sid,owner):
        s=copy.deepcopy(self.live_record) if sid==self.live_id and self.live_record is not None else self.p.db.get('follow-execution',safe_id(sid))
        if not s:raise FileNotFoundError(sid)
        if owner not in ('admin',s['owner']):raise ValueError('无权操作此跟随会话')
        return s
    def normalize(self,body):
        mode=body.get('mode','rehearsal');source=body.get('source','leader')
        if mode not in ('rehearsal','hardware') or source not in ('leader','policy'):raise ValueError('执行模式/来源错误')
        if mode=='hardware' and (self.p.config.get('allow_hardware_execution') is not True or body.get('confirm') is not True):
            raise ValueError('真机执行尚未启用；当前阶段请使用软件演练')
        spec={'mode':mode,'source':source,'task':body.get('task','双臂示教'),'fps':finite(body.get('fps',5)),
            'cameras':body.get('cameras',['left']),'record':body.get('record',True),'velocity':finite(body.get('velocity',.05)),
            'ttl_ms':body.get('ttl_ms',500),'leader_profile_version':safe_id(body.get('leader_profile_version')),
            'mapping_version':safe_id(body.get('mapping_version')),'action_contract':body.get('action_contract')}
        spec['start_mode']=body.get('start_mode','absolute')
        spec['purpose']=body.get('purpose','record')
        spec['handheld_capture']=body.get('handheld_capture',False)
        spec['active_side']=active_side(body.get('active_side'))
        spec['work_pose']=copy.deepcopy(body.get('work_pose') or {})
        spec['scope_ready']=not spec['handheld_capture']
        if spec['active_side']!='both':apply_scope({**spec,'scope_ready':True},[0.]*14)
        if type(spec['handheld_capture']) is not bool or spec['handheld_capture'] and (source!='leader' or spec['record']):raise ValueError('手柄会话必须来自示教，并通过独立操作开始录制')
        if spec['purpose'] not in ('debug','record'):raise ValueError('会话用途错误')
        if spec['start_mode'] not in ('absolute','relative') or spec['start_mode']=='relative' and source!='leader':raise ValueError('跟随起始模式错误')
        spec['transport']=body.get('transport','http')
        spec['velocity_mode']=body.get('velocity_mode','constant')
        spec['speed_mode']=body.get('speed_mode','limited');spec['continuous']=body.get('continuous',False)
        spec['open_ended']=body.get('open_ended',False) is True
        spec['local']=body.get('local',False) is True
        if spec['speed_mode'] not in ('limited','source') or type(spec['continuous']) is not bool:raise ValueError('持续跟随配置错误')
        if spec['continuous'] and spec['speed_mode']!='source':raise ValueError('持续模式需原速随动接口')
        if (spec['speed_mode']=='source' or spec['continuous']) and (source!='leader' or spec['transport'] not in ('ros2','http') or spec['velocity_mode']!='adaptive'):raise ValueError('持续原速模式需ROS2示教动态跟随')
        if spec['transport'] not in ('http','ros2') or spec['velocity_mode'] not in ('constant','adaptive'):raise ValueError('通信或速度模式错误')
        if spec['transport']=='ros2':
            ros=getattr(self.p,'ros_transport',None)
            if not ros or not ros.ready:raise ValueError('整机ROS2通信尚未就绪')
        if spec['velocity_mode']=='adaptive' and source!='leader':raise ValueError('自动跟速目前仅支持示教')
        held=body.get('held_joint_names',[])
        source_vector([0.]*14,held)
        if held and source!='leader':raise ValueError('仅示教来源支持J7保持')
        spec['held_joint_names']=[n for n in JOINT_NAMES if n in held]
        if not isinstance(spec['task'],str) or not 1<=len(spec['task'])<=500:raise ValueError('任务文本长度错误')
        if not 1<=spec['fps']<=5 or spec['speed_mode']!='source' and not .01745329252<=spec['velocity']<=.1745329252:raise ValueError('采集频率/速度超限')
        if type(spec['ttl_ms']) is not int or not 100<=spec['ttl_ms']<=1000:raise ValueError('TTL需要100–1000毫秒')
        if type(spec['record']) is not bool or not isinstance(spec['cameras'],list) or not 1<=len(spec['cameras'])<=3:raise ValueError('录制配置错误')
        if any(c not in ('left','right','head') for c in spec['cameras']) or len(set(spec['cameras']))!=len(spec['cameras']):raise ValueError('相机名称错误')
        return spec
    def _acquire_hardware_driver(self):
        driver=getattr(self.p,'observation_driver',None)
        if driver is not None and not getattr(driver,'closed',False) and (getattr(driver,'proc',None) is None or driver.proc.poll() is None):
            return driver
        if driver is not None:
            try:driver.close()
            except Exception:pass
        driver=SystemDriver(self.p)
        self.p.observation_driver=driver
        return driver
    def _release_driver(self,driver,broken=False):
        if driver is None:return
        shared=driver is getattr(self.p,'observation_driver',None)
        dead=getattr(driver,'closed',False) or (getattr(driver,'proc',None) is not None and driver.proc.poll() is not None)
        if not shared or broken or dead:
            try:driver.close()
            except Exception:pass
            if shared:self.p.observation_driver=None
    def begin(self,body,owner,key):
        safe_id(key);spec=self.normalize(body)
        with self.lock,self.p.lock:
            from .official_workflow import reject_official_owner
            reject_official_owner(self.p)
            old=next((s for s in self.p.db.all('follow-execution') if s['owner']==owner and s['key']==key),None)
            if old:
                if old['spec']!=spec:raise ValueError('幂等键参数冲突')
                return old
            ros_generation = None
            if spec['transport'] == 'ros2':
                ros = self.p.ros_transport
                if not ros.ready:raise ValueError('整机ROS2通信尚未就绪')
                ros_generation = ros.session_generation(owner) if hasattr(ros, 'session_generation') else None
            if self.live_id:raise ValueError('已有执行会话，请先结束')
            if spec['mode']=='hardware' and getattr(self.p,'park_active',None):raise ValueError('整机准备运动进行中，不能启动执行会话')
            if self.sealing():raise ValueError('上一集正在封存，请稍后开始')
            if self.last_recorder and self.last_recorder.thread.is_alive():raise ValueError('上一集正在封存，请稍后开始')
            self.recorder=None;self.last_recorder=None;self.audit=None;self.live_record=None
            self.p.free_check()
            self.driver=self.factory() if self.factory else (FakeDriver(self.clock) if spec['mode']=='rehearsal' else self._acquire_hardware_driver())
            s={'id':uuid.uuid4().hex,'owner':owner,'key':key,'spec':spec,'state':'STARTING','created_at':utc(),
                'seq':0,'received_count':0,'execution':spec['mode']=='hardware'}
            self.live_id=s['id']
            try:
                self.save(s)
                state=self.driver.snapshot()
                if not state['valid'] or state.get('stream_protocol')!=1:raise ValueError('驱动状态/连续跟随版本未就绪')
                if spec['velocity_mode']=='adaptive' and state.get('stream_velocity_protocol')!=1:raise ValueError('驱动动态速度接口未就绪')
                if spec['transport']=='ros2':s.update(ros_key=secrets.token_hex(32),ros_worker_generation=ros_generation)
                q=vector(state['position_rad']);s['contract']=state['contract']
                if spec['speed_mode']=='source':
                    if state.get('stream_dynamic_protocol')!=1:raise ValueError('整机持续原速随动接口尚未部署')
                    bounds=state.get('joint_limits')
                    if not isinstance(bounds,list) or len(bounds)!=14:raise ValueError('整机关节限位缺失')
                    for bound in bounds:
                        if finite(bound['minimum_rad'])>=finite(bound['maximum_rad']):raise ValueError('整机关节限位无效')
                    s['joint_limits']=bounds
                if spec['mode']=='hardware' and spec['action_contract']!=s['contract']:raise ValueError('H1标定/动作合同不匹配')
                lease_started=self.clock()
                if spec['speed_mode']=='source':self.driver.begin(s['id'],q,spec['velocity'],spec['ttl_ms'],dynamic=True)
                else:self.driver.begin(s['id'],q,spec['velocity'],spec['ttl_ms'])
                self.last_snapshot=None
                s.update(state='ACTIVE',last_target_rad=q,held_positions={n:q[i] for i,n in enumerate(JOINT_NAMES) if n in spec['held_joint_names']});self.deadline=lease_started+spec['ttl_ms']/1000;self.session_deadline=float('inf') if spec['continuous'] or spec.get('open_ended') else lease_started+60
                if spec['handheld_capture']:s.update(capture_generation=0,capture_hold={'position_rad':q[:],'gripper_position':None})
                if spec['record']:
                    self.recorder=self.recorder_factory(self.p,s,self.driver.snapshot)
                    s['dataset_id']=self.recorder.job['id']
                self.save(s)
                if (spec.get('speed_mode')=='source' or spec['source']=='policy') and not spec['record']:self.audit=DiagnosticAudit(self.p.var/'jobs'/s['id'])
            except Exception as exc:
                finish_failed=False
                try:self.driver.finish(s['id'])
                except Exception:finish_failed=True
                if self.recorder:
                    self.recorder.errors.append(str(exc)[:500]);self.recorder.finish()
                s.update(state='FAILED',reason=str(exc)[:500])
                try:self.save(s)
                finally:self._release_driver(self.driver,broken=finish_failed);self.live_id=None;self.driver=None
                raise
            return s
    def snapshot(self,max_age=0.):
        with self.lock:
            if self.driver is None:raise ValueError('无活动驱动')
            now=self.clock()
            if self.last_snapshot is None or now-self.snapshot_at>=max_age:
                self.last_snapshot=self.driver.snapshot();self.snapshot_at=now
            state=dict(self.last_snapshot)
            age=state.get('feedback_age_s',0.)+max(0,self.clock()-self.snapshot_at)
            state['feedback_age_s']=age;state['valid']=bool(state.get('valid') and age<=.2)
            if state.get('gripper_feedback_age_s') is not None:
                state['gripper_feedback_age_s']=[v+max(0,self.clock()-self.snapshot_at) if isinstance(v,(int,float)) else None for v in state['gripper_feedback_age_s']]
            return state
    def _resume_stream_locked(self,s):
        # 2026-10-27 用户要求：目标流短暂中断后自动恢复继续，不再判死会话。
        # 恢复时以整机"当前实际反馈位置"重新开流——用最后目标会在跟踪滞后/
        # 保持漂移超过0.05rad时触发 stream_start_misaligned 被拒。
        def resume_begin():
            try:start=vector(self.snapshot(0.)['position_rad'])
            except Exception:start=s['last_target_rad']
            started=self.clock()
            self.driver.begin(s['id'],start,s['spec']['velocity'],s['spec']['ttl_ms'],dynamic=s['spec'].get('speed_mode')=='source')
            self.last_snapshot=None  # 开流前的快照active_id已过期，作废防止poll误判驱动结束
            self.deadline=started+s['spec']['ttl_ms']/1000
        try:
            resume_begin()
        except ValueError:
            try:self.driver.finish(s['id'])
            except Exception:pass
            try:
                resume_begin()
            except ValueError as exc:
                raise ValueError('整机当前姿态无法接续跟随流：'+str(exc)[:200]+'；若刚触发越限保持，请托住并把关节调回限位内后重新开始') from exc

    def update(self,sid,body,owner,origin="http"):
        with self.lock:
            s=self.get(sid,owner)
            if s['state']!='ACTIVE' or self.live_id!=sid:raise ValueError('会话已结束')
            if s['spec'].get('transport','http')!=origin:raise ValueError('此会话目标必须使用已选通信通道')
            if self.clock()>=self.deadline:
                self._resume_stream_locked(s)
            if s['spec'].get('handheld_capture') and body.get('capture_generation')!=s.get('capture_generation',0):
                # Old ROS packets cannot resume motion after a capture pause.
                return {**s.get('last_ack',{}),'seq':body.get('seq'),'accepted':True,'ignored':True,'position_rad':s['last_target_rad']}
            if body.get('unit')!='rad' or body.get('leader_profile_version')!=s['spec']['leader_profile_version'] or body.get('mapping_version')!=s['spec']['mapping_version']:raise ValueError('单位/标定/映射版本变化')
            seq=body.get('seq');names=body.get('joint_names')
            if type(seq) is not int or not 1<=seq<=2**53-1 or not isinstance(names,list) or len(names)!=14 or any(not isinstance(n,str) for n in names) or set(names)!=set(JOINT_NAMES):raise ValueError('序号/关节名称错误')
            q=vector(body.get('position_rad'));q=[dict(zip(names,q))[n] for n in JOINT_NAMES]
            gripper=body.get('gripper_position')
            if gripper is not None:
                # 每侧独立:-1表示该侧本帧不命令爪子,否则开度0..1。
                if not isinstance(gripper,list) or len(gripper)!=2 or any(isinstance(g,bool) or not isinstance(g,(int,float)) or not (g==-1 or 0<=g<=1) for g in gripper):raise ValueError('爪子开度需为-1或0..1')
                gripper=[float(g) for g in gripper]
            limited=[]
            if s['spec'].get('speed_mode')=='source':
                for i,bound in enumerate(s['joint_limits']):
                    clamped=max(bound['minimum_rad'],min(bound['maximum_rad'],q[i]))
                    if clamped!=q[i]:limited.append(JOINT_NAMES[i])
                    q[i]=clamped
            held=s['spec'].get('held_joint_names',[])
            if any(abs(q[i]-s['held_positions'][n])>1e-9 for i,n in enumerate(JOINT_NAMES) if n in held):raise ValueError('J7保持目标不能偏离会话起始位置')
            velocities=None
            if gripper is not None and s['spec']['source']=='policy':
                if self.snapshot(.1).get('stream_gripper_protocol')!=1:raise ValueError('整机夹爪流接口未就绪')
                velocities=[0.]*14
            if s['spec'].get('velocity_mode')=='adaptive':
                velocities=vector(body.get('velocity_rad_s'))
                velocities=[dict(zip(names,velocities))[n] for n in JOINT_NAMES]
                if any(abs(v)>(1000 if s['spec'].get('speed_mode')=='source' else 20) for v in velocities):raise ValueError('示教速度反馈超出协议范围')
                for i,n in enumerate(JOINT_NAMES):
                    if n in limited:velocities[i]=0.
                if any(abs(velocities[i])>1e-9 for i,n in enumerate(JOINT_NAMES) if n in held):raise ValueError('保持轴不能有速度输入')
            phase=body.get('phase','following')
            if s.get('capture_hold'):
                q=s['capture_hold']['position_rad'][:];gripper=s['capture_hold']['gripper_position']
                velocities=[0.]*14;phase='aligning'
            if phase not in ('aligning','following'):raise ValueError('动作阶段错误')
            trace=body.get('leader_observation')
            if s['spec']['source']=='leader' and s['execution'] and phase=='following':
                if not isinstance(trace,dict) or trace.get('joint_names')!=JOINT_NAMES:raise ValueError('缺少示教原始反馈')
                if trace.get('held_joint_names',[])!=held:raise ValueError('示教J7保持合同变化')
                trace={'seq':trace.get('seq'),'joint_names':JOINT_NAMES,'position_rad':source_vector(trace.get('position_rad'),held),
                    'raw_motor_rad':source_vector(trace.get('raw_motor_rad'),held),'feedback_age_max_s':finite(trace.get('feedback_age_max_s')),
                    'frame_span_s':finite(trace.get('frame_span_s'))}
                if held:trace['held_joint_names']=held
                if type(trace['seq']) is not int or trace['seq']<1 or not 0<=trace['feedback_age_max_s']<=.2 or not 0<=trace['frame_span_s']<=.1:raise ValueError('示教原始反馈陈旧/序号无效')
            else:trace=None
            h=hashlib.sha256(json.dumps(body,sort_keys=True).encode() if s['spec'].get('handheld_capture') else json.dumps([q,phase,trace,velocities,limited,gripper]).encode()).hexdigest()
            if seq==s['seq']:
                if h!=s.get('target_hash'):raise ValueError('同序号内容冲突')
                return s['last_ack']
            if seq<s['seq']:raise ValueError('目标序号过旧')
            # 2026-11-03 用户定稿:策略运行(PC推理或整机本地)取消对齐阶段,允许
            # 首块动作大幅跳变——驱动流按velocity限速平滑跟进,物理安全不受影响。
            if s['spec'].get('speed_mode')!='source' and s['spec'].get('source')!='policy' and any(abs(a-b)>.35 for a,b in zip(q,s['last_target_rad'])):raise ValueError('目标跳变超过0.35rad，请先进行起始对齐')
            try:
                folder=self.p.var/'jobs'/sid;folder.mkdir(exist_ok=True)
                lease_started=self.clock()
                if s.get('capture_return'):
                    q=self._return_step(s);velocities=[0.]*14;phase='aligning';gripper=s['capture_hold']['gripper_position']
                q,gripper,velocities=apply_scope(s['spec'],q,gripper,velocities)
                for i,n in enumerate(JOINT_NAMES):
                    if n in held:
                        q[i]=s['held_positions'][n]
                        if velocities is not None:velocities[i]=0.
                    elif s['spec'].get('speed_mode')=='source':
                        bound=s['joint_limits'][i]
                        q[i]=max(bound['minimum_rad'],min(bound['maximum_rad'],q[i]))
                if gripper is not None and velocities is None:
                    if self.snapshot(.1).get('stream_gripper_protocol')!=1:raise ValueError('整机夹爪流接口未就绪')
                    velocities=[0.]*14
                def dispatch_update():
                    if gripper is not None:return self.driver.update(sid,seq,q,velocities,gripper=gripper)
                    if velocities is not None:return self.driver.update(sid,seq,q,velocities)
                    return self.driver.update(sid,seq,q)
                try:
                    result=dispatch_update()
                except ValueError as exc:
                    if not any(code in str(exc) for code in ('stream_not_active','stream_expired','command_timeout','stream_ended','no_active_goal')):
                        raise
                    self._resume_stream_locked(s)
                    lease_started=self.clock()
                    result=dispatch_update()
                if not result.get('accepted') or result.get('seq')!=seq:raise ValueError('驱动未确认目标')
                ack={'capture_state':body.get('capture_state'),'capture_generation':body.get('capture_generation'),'active_side':s['spec'].get('active_side','both'),'session_id':sid,'seq':seq,'position_rad':q,'joint_names':JOINT_NAMES,'unit':'rad','accepted_at':utc(),
                    'accepted_monotonic_s':self.clock(),'received_count':s['received_count']+1,'update_ms':(self.clock()-lease_started)*1000,'phase':phase,'driver':result,'execution':s['execution'],'leader_observation':trace}
                if velocities is not None:ack['velocity_rad_s']=velocities
                if gripper is not None:ack['gripper_position']=gripper
                if limited:ack['joint_limit_names']=limited
                if self.audit:self.audit.append(ack)
                else:
                    # Recording and legacy actions retain per-frame durable persistence.
                    with (folder/'accepted-actions.jsonl').open('a') as out:
                        out.write(json.dumps(ack,allow_nan=False)+'\n');out.flush();os.fsync(out.fileno())
                s.update(seq=seq,last_target_rad=q,target_hash=h,last_ack=ack,received_count=s['received_count']+1)
                if self.audit:self.live_record=copy.deepcopy(s)
                else:self.save(s)
                self.deadline=lease_started+s['spec']['ttl_ms']/1000
                if self.recorder:self.recorder.accepted(ack)
                return ack
            except Exception as exc:
                # Stop both sides when driver or storage rejects; no partial success.
                self._finish_locked(s,'FAILED',str(exc));raise
    def _finish_locked(self,s,state,reason):
        finish_failed=False
        try:
            if self.driver:self.driver.finish(s['id'])
        except Exception as exc:finish_failed=True;state='FAILED';reason+='; finish_failed='+str(exc)[:200]
        if self.audit:
            self.audit.close()
            if self.audit.failed.is_set():state='FAILED';reason+='; audit_failed='+str(self.audit.error)
            self.audit=None
        s.update(state=state,reason=reason,ended_at=utc())
        # Motor stop precedes persistence and video finalization, including full-disk failures.
        try:self.save(s)
        finally:
            if self.recorder:
                if state in ('FAILED','EXPIRED'):self.recorder.errors.append(reason)
                self.recorder.finish()
                self.last_recorder=self.recorder
            if self.driver:self._release_driver(self.driver,broken=finish_failed)
            if self.recorder and not self.recorder.thread.is_alive():self.recorder=None
            self.driver=None;self.live_id=None;self.live_record=None
        return s
    def recording(self,sid,body,owner):
        """遥控会话内的片段录制启停：会话保持，录制器随指令创建/封存。"""
        action=body.get('action')
        if action not in ('start','stop'):raise ValueError('录制指令错误')
        with self.lock:
            s=self.get(sid,owner)
            event=body.get('event_id')
            if s['spec'].get('handheld_capture') and not event:raise ValueError('手柄采集片段必须通过本轮控制器操作')
            if event and event in s.get('capture_events',{}):return s
            if action=='stop':
                if not self.recorder:raise ValueError('当前没有正在录制的片段')
                dataset_id=self.recorder.job['id'];task=s.get('recording',{}).get('task')
                self.recorder.finish();self.last_recorder=self.recorder;self.recorder=None
                s.pop('recording',None);s.update(dataset_id=dataset_id,sealing={'dataset_id':dataset_id,'task':task})
                if event:s.setdefault('capture_events',{})[safe_id(event)]=dataset_id
                self.save(s);return s
            if s['state']!='ACTIVE' or self.live_id!=sid:raise ValueError('会话已结束，不能录制')
            if s['spec'].get('purpose')=='debug':raise ValueError('调试模式会话不录制，请以录制模式重新启动跟随')
            if s['spec']['source']!='leader':raise ValueError('录制片段仅支持示教来源')
            if self.recorder:raise ValueError('正在录制，请先结束当前片段')
            if self.last_recorder and self.last_recorder.thread.is_alive():raise ValueError('上一集正在封存，请稍候再开始')
            if s['spec'].get('handheld_capture') and (s.get('capture_hold') or s.get('capture_return') or s.get('last_ack',{}).get('phase')!='following'):raise ValueError('实时跟随尚未确认，不能录制')
            task=body.get('task') if body.get('task') is not None else s['spec']['task']
            if not isinstance(task,str) or not 1<=len(task)<=500:raise ValueError('任务文本长度错误')
            cameras=body.get('cameras') if body.get('cameras') is not None else s['spec']['cameras']
            if not isinstance(cameras,list) or not 1<=len(cameras)<=3 or len(set(cameras))!=len(cameras) or any(c not in ('left','right','head') for c in cameras):raise ValueError('相机名称错误')
            fps=finite(body.get('fps',s['spec']['fps']))
            if not 1<=fps<=5:raise ValueError('录制频率需在1–5Hz')
            segment={**s,'spec':{**s['spec'],'task':task,'cameras':cameras,'fps':fps}}
            self.recorder=self.recorder_factory(self.p,segment,self.driver.snapshot)
            s.pop('sealing',None)
            s.update(recording={'dataset_id':self.recorder.job['id'],'task':task,'cameras':cameras,'fps':fps,'started_at':utc()})
            s.setdefault('segments',[]).append(self.recorder.job['id'])
            if event:s.setdefault('capture_events',{})[safe_id(event)]=self.recorder.job['id']
            self.save(s);return s

    def capture_control(self,sid,body,owner):
        with self.lock:
            s=self.get(sid,owner)
            if not s['spec'].get('handheld_capture'):raise ValueError('没有活动的手柄采集会话')
            if self.live_id!=sid or s['state']!='ACTIVE':
                reason=s.get('reason')
                raise ValueError('手柄采集会话已结束'+('：'+reason if reason else ''))
            if self.clock()>=self.deadline:raise ValueError('会话已过期，禁止恢复运动')
            action=body.get('action'); event=safe_id(body.get('event_id'))
            if action not in ('hold','resume','return'):raise ValueError('采集控制动作错误')
            if event in s.get('capture_events',{}):return s
            if action=='hold':
                state=self.snapshot()
                if not state.get('valid'):raise ValueError('无法确认整机保持位置')
                grips=s.get('last_ack',{}).get('gripper_position')
                s['capture_hold']={'position_rad':vector(state['position_rad']),'gripper_position':grips}
                s.pop('capture_return',None)
            elif action=='return':
                if self.recorder or not s.get('capture_hold'):raise ValueError('请先结束片段并保持，再返回起始姿态')
                if not (s['spec']['source']=='leader' and s['spec']['continuous'] and s['spec']['speed_mode']=='source'):raise ValueError('返回起始姿态仅用于连续手柄采集')
                pose_id=safe_id(body.get('pose_id'));q=vector(body.get('position_rad'))
                state=self.snapshot()
                if not state.get('valid') or state.get('contract')!=s['contract']:raise ValueError('整机反馈或标定变化，不能返回起始姿态')
                for i,b in enumerate(s['joint_limits']):
                    if not b['minimum_rad']<=q[i]<=b['maximum_rad']:raise ValueError('起始姿态超出关节限位')
                if any(abs(q[i]-s['held_positions'][n])>1e-6 for i,n in enumerate(JOINT_NAMES) if n in s['spec']['held_joint_names']):raise ValueError('保持映射的J7起始位置已变化，请重新记录')
                now=self.clock();current=vector(state['position_rad'])
                s['capture_hold']['position_rad']=current
                s['capture_return']={'pose_id':pose_id,'goal':q,'began':now,'last_step':now,'deadline':now+max(abs(a-b) for a,b in zip(q,current))/math.radians(5)+45}
            else:
                if s.get('capture_return'):raise ValueError('正在返回起始姿态，请等待到位')
                q=vector(body.get('position_rad'));state=self.snapshot()
                if not state.get('valid'):raise ValueError('整机反馈未就绪，不能恢复跟随')
                # Operator adjustment happens in live following before recording.
                # Pose differences do not gate this source-speed capture session;
                # normal target validation, limits and Driver1 guards still apply.
                live_source=s['spec']['source']=='leader' and s['spec']['continuous'] and s['spec']['speed_mode']=='source'
                if not live_source and max(abs(a-b) for a,b in zip(q,state['position_rad']))>.1:raise ValueError('双方姿态差过大，请检查后重新准备')
                s.pop('capture_hold',None)
            if isinstance(body.get('work_pose'),dict):
                # 2026-11-04 旧姿态复用:work_pose按字段增量合并——示教端
                # control()只带姿态记录里实际存在的字段(旧姿态无夹爪初态),
                # 整份替换会让scope校验以"需要左右夹爪开度"拒绝整个
                # capture-control;合并以会话既有值兜底后再校验合并结果。
                base=s['spec'].get('work_pose')
                merged={**base,**body['work_pose']} if isinstance(base,dict) else copy.deepcopy(body['work_pose'])
                updated={**s['spec'],'work_pose':merged}
                if updated.get('active_side','both')!='both':apply_scope({**updated,'scope_ready':True},[0.]*14)
                s['spec']['work_pose']=merged
            if 'scope_ready' in body:
                if type(body['scope_ready']) is not bool:raise ValueError('作业范围就绪状态错误')
                s['spec']['scope_ready']=body['scope_ready']
            s['capture_generation']=s.get('capture_generation',0)+1
            s.setdefault('capture_events',{})[event]=action
            self.save(s);return s

    def _return_step(self,s):
        r=s['capture_return'];now=self.clock();state=self.snapshot(.05)
        if now>=r['deadline']:
            # 2026-10-27 用户要求：整机返回超时不杀会话——就地停止返回并保持，
            # 示教端会提示人工辅助；可重发返回或直接继续。
            s.pop('capture_return',None);s['capture_return_stopped']='deadline'
            return s['capture_hold']['position_rad']
        if not state.get('valid') or state.get('contract')!=s['contract']:raise ValueError('返回起始姿态时整机反馈或标定失效')
        current=s['capture_hold']['position_rad']
        step=math.radians(5)*min(.05,max(0,now-r['last_step']))*min(1.,max(0,now-r['began']))
        distance=max(abs(a-b) for a,b in zip(r['goal'],current))
        scale=min(1.,step/max(1e-12,distance))
        q=[b+(a-b)*scale for a,b in zip(r['goal'],current)];r['last_step']=now
        s['capture_hold']['position_rad']=q
        if max(abs(a-b) for a,b in zip(q,r['goal']))<1e-6 and max(abs(a-b) for a,b in zip(state['position_rad'],r['goal']))<.035:
            r.setdefault('settled',now)
            if now-r['settled']>=.3:s.pop('capture_return')
        else:r.pop('settled',None)
        return q
    def stop(self,sid,owner,reason='user_stop'):
        with self.lock:
            s=self.get(sid,owner)
            if s['state'] in ACTIVE:self._finish_locked(s,'FAILED' if reason.startswith('capture_fault:') else 'EXPIRED' if self.clock()>=self.deadline else 'STOPPED',reason)
            return s
    def sealing(self):
        """2026-10-30 现场修正:仅当封存线程真的还在跑才拦截;线程已结束的
        僵尸recorder引用就地清除(此前_finish时线程未退出→引用永不清→
        "录制封存中,请稍候"永久卡死整机回HOME,只能重启服务)。"""
        with self.lock:
            if not self.recorder:return False
            if self.recorder.thread.is_alive():return True
            self.recorder=None;return False

    def poll(self):
        with self.lock:
            if not self.live_id:return
            s=self.get(self.live_id,'admin');reason=None
            if self.clock()>=self.session_deadline:reason='session_duration_limit'
            elif self.audit and self.audit.failed.is_set():reason='diagnostic_audit_failed'
            elif self.recorder and self.recorder.failed.is_set():reason='recording_failed'
            elif self.clock()<self.deadline:
                # 2026-10-27 用户要求：目标流暂时中断时保持等待恢复，不因断流判死会话。
                # 2026-10-30 现场定稿：CAN/驱动瞬断毛刺(百毫秒级)不判死——连续3次
                # 检查(约3秒)都异常才结束会话,单次毛刺清零重计,录制不中断。
                try:
                    state=self.snapshot(max_age=.05)
                    if state.get('active_id')!=s['id'] or not state.get('valid'):
                        self.stale_polls=getattr(self,'stale_polls',0)+1
                        if self.stale_polls>=3:reason='driver_ended_or_state_stale'
                    else:self.stale_polls=0
                except Exception:
                    self.stale_polls=getattr(self,'stale_polls',0)+1
                    if self.stale_polls>=3:reason='driver_unavailable'
            if reason:self._finish_locked(s,'FAILED',reason)
    def close(self):
        sid=self.live_id
        if sid:self.stop(sid,'admin','service_shutdown')
        if self.driver:self.driver.close()
        obs=getattr(self.p,'observation_driver',None)
        if obs is not None:
            try:obs.close()
            except Exception:pass
            self.p.observation_driver=None
        if self.recorder:self.recorder.finish(wait=True)
