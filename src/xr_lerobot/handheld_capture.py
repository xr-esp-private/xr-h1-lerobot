"""Trainer capture coordinator: USB buttons -> one follow lease, many episodes."""
import copy
import json
import math
import queue
import threading
import time
import uuid
from .capture_voice import CaptureVoice
from .core import atomic_json, safe_id
from .follow_sender import capture_target
from .wired_teleop import direct_enabled, validate_target
from .leader.calibration import preview
from .leader.mapping import held_names, is_control_frame_skew, LeaderFrameSkew, execution_input, native_handheld, NATIVE_ANGLE_SOURCE
from .action_adapter import JOINT_NAMES, finite, same_contract
from . import capture_pose
from .capture_scope import active_side, sides as capture_sides, capture_positions, work_environment
from .handheld_buttons import binding, motion_config, unique_bindings, DEFAULT_BUTTON_CALIBRATION
from .handheld_base import HandheldBase
from .policy_schema import feedback as gripper_feedback
from .work_trajectory import (safe_home_trajectory, playback_trajectory, PREPARATION_VELOCITY,
                              mapped_trajectory, portable_trajectory)

TERMINAL=('FAILED','CANCELLED','INTERRUPTED','SUCCEEDED')
# 2026-10-29 流程定稿(用户)：跟随调姿自动回0点(HOME)后，按切换键卸力从HOME
# 拖到作业姿态——此过程自动录成轨迹(第一帧=HOME,最后一帧=作业姿态)，长按
# 保存=同时保存作业姿态与轨迹，无独立"轨迹引导"步骤。
# 术语：作业姿态=保存时位置=轨迹末帧(开录起点)；HOME=0点=轨迹首帧(回位/卸力处)。
# 去作业姿态=原序回放；回HOME=倒序回放。
TRAJ_HZ=5.
HOME_TOLERANCE_RAD=.10
HOME_ENTRY_TOLERANCE_RAD=.20
# 端点核对只对肘/腕按轴放宽：原厂 MIT PD 无重力前馈时 J4/J6 会停在重力稳态差。
# 2026-12-10 现场实测左J6：HOME 处指令-0.004/实测-0.231，作业位指令-1.126/实测-1.501，
# 稳态差随姿态在 0.23~0.38rad 之间变化；统一 0.15rad 会把已到位的联动测试误判成
# “整机未到达所选轨迹端点”。其余轴仍按原容差核对。
ENDPOINT_DROOP_RAD={3:.20,5:.45}
# 到位判定的静止确认：逐轴宽容差只解决“够不着”，还得排除“还在路上”。
WORK_POSE_SETTLE_DRIFT=.01
WORK_POSE_SETTLE_S=.4


def endpoint_reached(state,endpoints,sides,tolerance):
    """Arm axes are at the selected trajectory endpoint, allowing J4/J6 PD droop."""
    if not state.get('valid'):return False
    for side in sides:
        base=0 if side=='left' else 7
        for axis,(actual,target) in enumerate(zip(state['position_rad'][base:base+6],endpoints[side])):
            if abs(actual-target)>max(tolerance,ENDPOINT_DROOP_RAD.get((base+axis)%7,0.)):return False
    return True
# 镜像不再用固定符号表(2026-10-28 现场推导):两侧标定的零位+方向已给出
# 跨侧换算,依赖"对称姿态=两侧逻辑角相等"约定(J1 外展实测确认)。
BUTTON_DIRECTIONS=('up','down','left','right','center')


class ButtonEdges:
    """Fresh frames only; require release baseline, debounce and one event/press."""
    def __init__(self):self.values={}
    def feed(self,key,pressed,seq,now,minimum):
        v=self.values.setdefault(key,{'seq':None,'armed':False,'pressed':None,'since':now,'fired':False})
        if seq==v['seq']:return False
        v['seq']=seq
        if not pressed:v.update(armed=True,pressed=False,since=now,fired=False);return False
        if not v['armed']:return False
        if v['pressed'] is not True:v.update(pressed=True,since=now,fired=False)
        if now-v['since']>=minimum and not v['fired']:v['fired']=True;return True
        return False


class HandheldCapture:
    def __init__(self,p,voice=None,target_factory=capture_target):
        self.p=p;self.leader=p.leader;self.voice=voice or CaptureVoice(p.root);self.target_factory=target_factory
        self.lock=threading.RLock();self.enabled=False;self.motion_buttons_enabled=False;self.motion_buttons_epoch=0;self.state='DISABLED';self.error=None
        self.config=p.db.get('leader','handheld-capture') or {};self.token=None;self.job_id=None;self.sid=None;self.target=None
        self.buttons=ButtonEdges();self.commands=queue.Queue(maxsize=8);self.shutdown=threading.Event();self.threads=[]
        self._channel={'holding':True,'generation':0,'position_rad':[0.]*14};self.last_segment=None;self.count=0
        self._sides_held={'left':True,'right':True};self._side_parked={'left':None,'right':None}
        self.park_id=None
        self._native_source=False
        self.start_pose=p.db.get('leader','capture-start-pose');self.round_pose=None;self.setting_pose=False
        self.worker_busy=False;self.cleanup_thread=None;self.trajectory_test_error=None
        self.linked_test=None
        self.home_release_result=None;self.home_release_error=None
        self.leader_test_thread=None
        self.unpower_busy=False;self.unpower_error=None
        self._traj=None;self._traj_thread=None;self._replay=False
        self.base_motion=HandheldBase(self)
        self.work_pose_ready=False;self.switching=False;self._work_grippers=None
        self.segments=[]
        self.button_calibration=copy.deepcopy(DEFAULT_BUTTON_CALIBRATION)
        self.button_calibration_source='default'
        try:
            data=json.loads((p.var/'handheld-button-calibration.json').read_text())
            if isinstance(data,dict) and all(isinstance(data.get(side),dict) and sorted(data[side])==sorted(BUTTON_DIRECTIONS)
                   and all(type(data[side][d]) is int and 0<=data[side][d]<5 for d in BUTTON_DIRECTIONS)
                   and len({data[side][d] for d in BUTTON_DIRECTIONS})==5
                   for side in ('left','right')):
                self.button_calibration=data;self.button_calibration_source='saved'
            else:
                self.button_calibration=None;self.button_calibration_source='invalid'
        except FileNotFoundError:pass
        except (OSError,ValueError):
            self.button_calibration=None;self.button_calibration_source='invalid'

    def channel(self):
        with self.lock:
            value=copy.deepcopy(self._channel)
            scope = self.linked_test or self.config
            value.update(active_side=active_side(scope.get('active_side')),capture_state='SWITCHING' if self.switching else self.state,
                         gripper_hold=copy.deepcopy(self._work_grippers),scope_ready=self.work_pose_ready or self.linked_test is not None)
            if scope.get('single_side'):
                value['single_side']=True
                value['sides_held']=dict(self._sides_held)
                value['side_parked']={k:v for k,v in self._side_parked.items() if v is not None}
                if self._replay:value['replay']=True
            return value

    def _refresh_channel(self,**fields):
        with self.lock:self._channel={**self._channel,**fields}

    def _angle_input(self, state):
        return execution_input(state,self.leader.mapping,self._native_source)

    def _preview(self, *, allow_stationary=False):
        state,mapping=self._angle_input(self.leader.state())
        if allow_stationary and not state.get('valid') and capture_pose.pose_sample_usable(state,native=self._native_source):
            state={**state,'valid':True}
        held=held_names(mapping)
        positions=self.channel()['position_rad']
        return preview(state,mapping,{n:positions[i] for i,n in enumerate(JOINT_NAMES) if n in held})

    def _select_angle_source(self, robot):
        contract=robot.get('contract') or {}
        self._native_source=(contract.get('coordinate_space')=='vendor_joint'
                             and native_handheld(contract,self.leader.state().get('source_layout')))

    def _refresh_parked(self):
        robot=self.target.driver_state()
        if not robot.get('valid'):raise ValueError('整机反馈未就绪，无法确认保持姿态')
        mapped=robot['position_rad']
        with self.lock:
            self._side_parked={'left':mapped[:7],'right':mapped[7:]}
            self._sides_held={'left':True,'right':True}

    def _work_pose_reached(self):
        """双方实际反馈是否已回到作业姿态。

        2026-12-10 现场：整机为无重力前馈的 MIT PD，肘/腕稳态下垂随姿态在
        0.23~0.38rad 之间变化（作业位左J6：指令-1.126/实测-1.501）。而镜像侧的
        存档目标 position_rad 是 _with_native_mirror 推导出的理想终点、不含下垂，
        所以整机侧沿用统一 0.15rad 时必然差一个下垂量，45s 到点超时并报
        “轨迹返回未完成…整机最大偏差0.39rad”。这里复用联动测试已现场标定的
        ENDPOINT_DROOP_RAD 逐轴放宽（J4/J6），其余轴维持原 0.15rad。
        """
        pose=self.round_pose
        if not pose:return False
        for side in ('left','right'):
            for i,goal in enumerate(pose['raw_motor_rad'][side],1):
                row=self.leader.samples.get(f'{side}_joint_{i}',{})
                if not isinstance(row.get('raw_rad'),(float,int)) or abs(row['raw_rad']-goal)>.15:return False
                if time.monotonic()-row.get('received_monotonic',-1)>.2:return False
        robot=self.target.driver_state()
        endpoints={side:pose['position_rad'][0 if side=='left' else 7:][:6] for side in ('left','right')}
        return endpoint_reached(robot,endpoints,('left','right'),.15)

    def _work_pose_gap(self):
        """2026-11-04 现场排障:到位核验失败时逐侧给出最大偏差关节与反馈
        新鲜度、整机实际偏差——此前只报一句笼统超时,分不清哪侧哪个关节、
        是偏差还是反馈问题(旧镜像轨迹姿态右臂差1.7rad排查全靠猜)。"""
        pose=self.round_pose
        if not pose:return ''
        parts=[]
        # 仅用于提示文案：缺采样时按"反馈缺失"报告，不能让保存流程因诊断失败。
        samples=getattr(self.leader,'samples',None) or {}
        for side in ('left','right'):
            worst=0.;joint='-';stale=False
            for i,goal in enumerate(pose['raw_motor_rad'][side],1):
                row=samples.get(f'{side}_joint_{i}',{})
                raw=row.get('raw_rad')
                fresh=isinstance(row.get('received_monotonic'),(int,float)) and 0<=time.monotonic()-row['received_monotonic']<=.2
                stale=stale or not fresh
                gap=abs(raw-goal) if isinstance(raw,(float,int)) else 9.
                if gap>worst:worst=gap;joint=f'J{i}' if isinstance(raw,(float,int)) else f'J{i}反馈缺失'
            parts.append(f'示教{side}最大偏差{worst:.2f}rad({joint}'+('，反馈过期' if stale else '')+')')
        try:
            robot=self.target.driver_state()
            if robot.get('valid'):
                worst=0.;joint='-';allow=.15
                for i,(a,b) in enumerate(zip(robot['position_rad'],pose['position_rad'])):
                    if i in (6,13):continue
                    gap=abs(a-b)
                    if gap>worst:worst=gap;joint=f'J{i%7+1}';allow=max(.15,ENDPOINT_DROOP_RAD.get(i%7,0.))
                # 2026-12-10 现场：整机侧也点名关节，并标出是否已超该轴允许值——
                # 只报“整机最大偏差0.39rad”时，现场无法判断是下垂还是真被挡住。
                parts.append(f'整机最大偏差{worst:.2f}rad({joint}'+('，超允许' if worst>allow else '')+')')
                wrists=[]
                for i,label in ((6,'左'),(13,'右')):
                    if i>=len(robot['position_rad']) or i>=len(pose['position_rad']):continue
                    gap=abs(robot['position_rad'][i]-pose['position_rad'][i])
                    if gap>.05:wrists.append(f'{label}J7 {gap:.2f}rad')
                if wrists:parts.append('整机腕未到位('+'、'.join(wrists)+')')
            else:parts.append('整机反馈未就绪')
        except Exception:parts.append('整机反馈读取失败')
        return '；'.join(parts)

    def _work_environment(self):
        pose=self.round_pose or {}
        if pose.get('return_trajectory'):
            return work_environment(pose,self.leader.calibration.active or {},self.leader.mapping)
        return work_environment(pose)

    def scope_spec(self,robot):
        side=active_side(self.config.get('active_side'))
        if self.round_pose and self.round_pose.get('return_trajectory'):
            if not robot.get('valid') or not same_contract(robot.get('contract'),self.round_pose.get('action_contract')):
                raise ValueError('整机反馈或标定变化，不能转换作业轨迹')
            if robot.get('joint_limits'):
                self.round_pose['robot_joint_limits']=copy.deepcopy(robot['joint_limits'])
        pose=self._work_environment()
        if 'position_rad' not in pose:pose['position_rad']=robot['position_rad'][:]
        if 'gripper_opening' not in pose:
            try:pose['gripper_opening']=gripper_feedback(robot)
            except ValueError:
                if side!='both':raise ValueError('单臂采集需要两侧真实夹爪反馈，请检查反馈后重试')
            else:
                # 2026-11-04 旧姿态复用:首次拿到真实夹爪反馈即随姿态落库——
                # 之后work_environment/control()自带夹爪初态,整机端scope校验
                # 不再因旧姿态缺字段而拒绝(整机拒绝: 需要左右夹爪开度)。
                with self.lock:
                    if self.round_pose is not None and 'gripper_opening' not in self.round_pose:
                        self.round_pose['gripper_opening']=copy.deepcopy(pose['gripper_opening'])
                        stored = self.start_pose if self._native_mirror_side(self.round_pose) else self.round_pose
                        self.start_pose = {**copy.deepcopy(stored), 'gripper_opening': copy.deepcopy(pose['gripper_opening'])}
                        self.p.db.put('leader','capture-start-pose',self.start_pose)
        self._work_grippers=copy.deepcopy(pose.get('gripper_opening'))
        return {'active_side':side,'work_pose':pose}

    def _use_gravity(self):
        hold=getattr(self.leader,'capture_hold',None)
        return bool(self.config.get('gravity_compensation') and hold is not None
                    and getattr(hold, 'gravity_available', False))

    def toggle_side(self,side):
        """单条示教：切换一侧零重力/卸力与保持，并把该侧锚定到当前姿态。"""
        if side not in ('left','right'):raise ValueError('请指定左臂或右臂')
        with self.lock:
            if not self.enabled or self.state not in ('ADJUSTING','HOLDING','RECORDING'):
                # 2026-12-10 现场：GOING_SAFE 期间按切换键只报“当前状态不支持切换”，
                # 现场误以为按键坏了。这里点明是自动段、并说明等什么。
                hint='（正在沿轨迹前往作业姿态，到位后才能切换）' if self.state=='GOING_SAFE' else ''
                raise ValueError('当前状态不支持切换（'+str(self.state)+'）'+hint)
            if side not in capture_sides(self.config):raise ValueError('该侧不参与本轮采集，保持作业姿态')
            if self.switching or self.worker_busy:raise ValueError('自动流程或切换尚未完成，请稍候')
            self.switching=True
        token=self.token
        try:
            hold=self.leader.capture_hold
            is_holding=getattr(hold,'is_holding',hold.owns)
            releasing=is_holding(side)
            use_gravity=self._use_gravity()
            if not self.channel().get('holding'):self.control('hold',token)
            mapped=self._preview()
            with self.leader.lock:
                if releasing:
                    if use_gravity:hold.gravity_comp_side(side)
                    else:hold.release_side(side)
                else:hold.hold_side(side)
            if releasing and use_gravity:
                self.wait(lambda:hold.public().get('sides',{}).get(side)=='GRAVITY_COMPENSATION',token,10,
                    message='示教臂零重力切换确认超时，请托住后重试')
            else:
                self.wait(lambda:not hold.owns(side) if releasing else hold.public().get('sides',{}).get(side)=='HELD',token,10,
                    message='示教臂卸力/保持确认超时，请托住后重试')
            with self.lock:
                self._sides_held[side]=not releasing
                if not releasing:self._side_parked[side]=mapped['position_rad'][:7] if side=='left' else mapped['position_rad'][7:]
            # Resume bumps the collector generation only after the new scope/cache is ready.
            self.control('resume',token)
            self._say_async('side_free' if releasing else 'side_locked')
        finally:
            with self.lock:self.switching=False
        return self.status()

    def save_key_press(self):
        return self.save_pose({})

    def switch_active_side(self):
        """One selected input key alternates the free arm, locking its predecessor first."""
        self.base_motion.stop()
        scope=capture_sides(self.config)
        if len(scope)==1:
            return self.toggle_side(scope[0])
        with self.lock:
            free=[side for side in scope if not self._sides_held[side]]
        selected='right' if free==['left'] else 'left'
        for side in scope:
            if side!=selected and not self._sides_held[side]:
                self.toggle_side(side)
        if self._sides_held[selected]:
            self.toggle_side(selected)
        return self.status()

    def attach(self,s):
        with self.lock:
            self.sid=s['id'];self._channel={'holding':True,'generation':s.get('capture_generation',0),'position_rad':s['last_target_rad'][:]}

    def status(self):
        holding=self.leader.capture_hold.public()
        with self.lock:
            trajectory = (self.round_pose or {}).get('return_trajectory') or {}
            mirrored_from = trajectory.get('demonstrated_side') if self.enabled and trajectory.get('mirrored') else None
            home_release = bool(self.linked_test and self.linked_test.get('home_release'))
            return {'enabled':self.enabled,'motion_buttons_enabled':bool(self.enabled and self.motion_buttons_enabled),'state':self.state,'error':self.error,'config':self.config,
                'switching':self.switching,'worker_busy':self.worker_busy,
                'job_id':self.job_id,'session_id':self.sid,'segment':self.last_segment,'saved_segments':self.count,'park_request_id':self.park_id,
                'trajectory':({'recording':self.state=='ADJUSTING',
                    'points':{k:len(self._traj[k]) for k in ('left','right')} if self._traj else {'left':0,'right':0},
                    'duration_s':round(time.monotonic()-self._traj['started'],1) if self._traj else 0.}
                    if self.config.get('single_side') else None),
                'holding':holding,'voice':self.voice.status(),'start_pose':self.start_pose,'setting_pose':self.setting_pose,
                'mirrored_from':mirrored_from,
                'work_pose_ready':self.work_pose_ready,'mirror_error':getattr(self,'mirror_error',None),
                'native_angle_source':self._native_source,'active_side':active_side(self.config.get('active_side')),
                'segments':copy.deepcopy(self.segments),
                'trajectory_test':{'error':self.trajectory_test_error,'active':self.linked_test is not None and not home_release,
                                   'direction':self.linked_test['direction'] if self.linked_test and not home_release else None},
                'home_release':{'active':home_release,'result':self.home_release_result,'error':self.home_release_error},
                'unpower':{'busy':self.unpower_busy,'error':self.unpower_error},
                'button_calibration':self.button_calibration,'button_calibration_source':self.button_calibration_source,'base_motion':self.base_motion.public()}

    def start_threads(self):
        for name,fn in (('capture-buttons',self.monitor),('capture-actions',self.work),('capture-base',self.base_motion.monitor)):
            t=threading.Thread(target=fn,daemon=True,name=name);self.threads.append(t);t.start()

    def configure(self,body:dict):
        with self.lock, self.base_motion.lock:
            # 2026-10-29 用户要求:受力保持(如仅示教臂测试后)不得拦截配置/启用
            if self.base_motion.enabled:raise ValueError('请先关闭底盘控制再修改映射')
            if self.enabled or self.state=='SAVING_POSE':raise ValueError('请先结束本轮采集或姿态记录后修改配置')
            task=body.get('task');cameras=body.get('cameras');target=body.get('target_device_id')
            if not isinstance(task,str) or not 1<=len(task)<=500:raise ValueError('请填写采集名称')
            if not isinstance(cameras,list) or not 1<=len(cameras)<=3 or len(set(cameras))!=len(cameras) or any(c not in ('left','right','head') for c in cameras):raise ValueError('相机配置错误')
            validate_target(self.p,target)
            buttons={}
            for name in ('start','stop','save'):
                b=body.get(name,{})
                if name=='save' and not b:continue
                if b.get('side') not in ('left','right') or type(b.get('bit')) is not int or not 0<=b['bit']<5 or type(b.get('active_high',True)) is not bool:raise ValueError('请指定有效手柄按键')
                buttons[name]={'side':b['side'],'bit':b['bit'],'active_high':b.get('active_high',True)}
            single_side=bool(body.get('single_side',False));toggle=None
            side=active_side(body.get('active_side'))
            if side!='both' or direct_enabled(self.p):single_side=True
            t=body.get('toggle')
            if t is not None:
                toggle=binding(t,'单条示教切换',legacy_side='left')
            elif single_side:raise ValueError('请指定单条示教切换按键')
            motion=motion_config(body.get('base_motion',self.config.get('base_motion')))
            unique_bindings(buttons,toggle,motion)
            gravity_comp=body.get('gravity_compensation', self.config.get('gravity_compensation', False))
            if type(gravity_comp) is not bool:raise ValueError('零重力模式参数错误')
            self.config={'task':task,'cameras':cameras,'target_device_id':target,'active_side':side,**buttons,
                **({'toggle':toggle} if toggle else {}),**({'single_side':True} if single_side else {}),
                **({'gravity_compensation':True} if gravity_comp else {}),'base_motion':motion}
            self.p.db.put('leader','handheld-capture',self.config)
            return self.status()

    def get_button_calibration(self):
        """方向键标定：上/下/左/右/中 -> 按键bit（前端示意与绑定用它落位）。"""
        return {'calibration':self.button_calibration,'source':self.button_calibration_source}

    def save_button_calibration(self,body:dict):
        if self.base_motion.enabled:raise ValueError('请先关闭底盘控制再标定按键')
        data={}
        for side in ('left','right'):
            entry=body.get(side)
            if not isinstance(entry,dict):raise ValueError('请完整标定左右两侧手柄')
            mapping={}
            for d in BUTTON_DIRECTIONS:
                bit=entry.get(d)
                if type(bit) is not int or not 0<=bit<5:raise ValueError('标定数据不完整（缺少'+d+'）')
                mapping[d]=bit
            if len(set(mapping.values()))!=5:raise ValueError('同一侧有两个方向标到了同一个按键，请重新标定该侧')
            data[side]=mapping
        atomic_json(self.p.var/'handheld-button-calibration.json',data)
        self.button_calibration=data;self.button_calibration_source='saved'
        return self.get_button_calibration()

    def button_map(self):
        """独立按键映射视图：所有手柄功能键一处读。"""
        c=self.config
        toggle=c.get('toggle')
        return {'start':c.get('start'),'stop':c.get('stop'),'save':c.get('save'),
                'toggle':binding(toggle,'单条切换',legacy_side='left') if toggle else None,
                'single_side':bool(c.get('single_side')),'base_motion':motion_config(c.get('base_motion'))}

    def configure_buttons(self,body:dict):
        with self.lock, self.base_motion.lock:
            """独立按键映射配置：一次配好全部功能键，采集流程直接绑定使用。"""
            if self.enabled or self.state=='SAVING_POSE':raise ValueError('请先结束本轮采集或姿态记录后修改按键')
            for name in ('start','stop','save'):
                b=body.get(name)
                if not isinstance(b,dict) or b.get('side') not in ('left','right') or type(b.get('bit')) is not int:
                    raise ValueError('请完整配置开始/结束/记录三个按键')
            merged={k:self.config.get(k) for k in ('task','cameras','target_device_id')}
            merged.update({k:body[k] for k in ('start','stop','save')})
            if body.get('toggle') is not None:merged['toggle']=body['toggle']
            merged['single_side']=bool(body.get('single_side',self.config.get('single_side',False)))
            merged['active_side']=body.get('active_side',self.config.get('active_side','both'))
            merged['base_motion']=body.get('base_motion',self.config.get('base_motion'))
            merged['gravity_compensation']=self.config.get('gravity_compensation',False)
            return self.configure(merged)

    def _sanitize_pose_trajectory(self,pose):
        """2026-11-04 用户定稿:同一作业姿态应可跨模式复用——切换单臂/双臂
        只改操作哪侧,不改作业姿态本身。启用旧姿态时:任何一侧轨迹末帧与
        保存值矛盾(>0.1rad,如旧"仅录一侧自动镜像"产物,镜像末帧与保存raw
        差可达1.7rad)收敛为按保存值的恒定车道并持久化修复(否则到位核验
        永远无法通过);单臂模式的非活动臂即便轨迹吻合,也在本轮视角收敛为
        恒定车道(与新版保存口径一致)但不落库——真实示教轨迹要留给切回
        该侧模式时复用。幂等:已是新口径则不动。"""
        traj=pose.get('return_trajectory')
        raw=pose.get('raw_motor_rad') or {}
        if not isinstance(traj,dict) or not all(isinstance(raw.get(s),list) and len(raw[s])==6 for s in ('left','right')):return pose
        original={s:[list(w) for w in (traj.get(s) or []) if isinstance(w,list) and len(w)==6] for s in ('left','right')}
        span=max((len(v) for v in original.values()),default=0)
        if span<2 and all(not v for v in original.values()):return pose  # 无轨迹:回位走直线兜底,不造轨迹
        side=active_side(self.config.get('active_side'))
        lanes={s:[list(w) for w in original[s]] for s in ('left','right')}
        kind={}
        for s in ('left','right'):
            lane=original[s];goal_ok=len(lane)>=2 and max(abs(a-b) for a,b in zip(lane[-1],raw[s]))<=.1
            if not goal_ok:kind[s]='repair'    # 镜像/矛盾轨迹:修复并持久化
            elif side!='both' and s!=side and any(max(abs(a-b) for a,b in zip(w,raw[s]))>1e-9 for w in lane):
                kind[s]='hold'                 # 非活动臂真实轨迹:仅本轮收敛,不落库
            else:continue                      # 活动臂/双臂的真实轨迹:原样保留
            length=len(lane) or span
            if length>=2:lanes[s]=[list(raw[s]) for _ in range(length)]
            else:kind.pop(s)
        if not kind:return pose
        pose['return_trajectory']={**traj,'left':lanes['left'],'right':lanes['right'],'mirrored':False}
        if 'repair' in kind.values():
            stored={**traj,'mirrored':False}
            for s in ('left','right'):stored[s]=lanes[s] if kind.get(s)=='repair' else original[s]
            self.start_pose={**copy.deepcopy(pose),'return_trajectory':stored}
            self.p.db.put('leader','capture-start-pose',self.start_pose)
        return pose

    def enable(self,body:dict):
        with self.lock:
            if self.enabled:raise ValueError('本轮已启用')
            if self.park_id:raise ValueError('整机安全回位尚未结束，请先等待完成或停止回位')
            if self.worker_busy or self.state=='SAVING_POSE' or self.cleanup_thread and self.cleanup_thread.is_alive():raise ValueError('上一项操作尚未完成，请稍候')
            if self.job_id and (self.p.db.get('job',self.job_id) or {}).get('state') not in TERMINAL:raise ValueError('上一轮跟随尚未停止')
            if body.get('confirm') is not True or body.get('supported') is not True:raise ValueError('请确认已托住示教臂、运动区域已让开且已试听声音')
            if not self.config:raise ValueError('请先设置任务和按键')
            if type(body.get('setup_pose',False)) is not bool:raise ValueError('调姿模式参数错误')
            if type(body.get('motion_buttons_enabled',False)) is not bool:raise ValueError('运动按键启用参数错误')
            motion_allowed=body.get('motion_buttons_enabled',False)
            setting_pose=body.get('setup_pose',False)
            if 'direction' in body:raise ValueError('请使用独立的联动轨迹测试入口')
            pose=None if setting_pose else copy.deepcopy(capture_pose.validate(self.start_pose,self.leader,self.config['target_device_id']))
            if pose is not None:pose=self._with_native_mirror(self._sanitize_pose_trajectory(pose))
            # 2026-10-29 用户要求:受力保持不拦截启用(prepare的hold()幂等收编既有
            # 保持);仅拦真异常。回零执行中/保持故障/跟随/录制中仍拒绝。
            if getattr(self.leader,'home',None) and self.leader.home.active:raise ValueError("示教回零中，请先停止并确认卸力")
            _hold=getattr(self.leader,'capture_hold',None)
            if _hold is not None and getattr(_hold,'error',None):raise ValueError('示教保持故障，请先结束本轮卸力后重试：'+_hold.error)
            if getattr(self.leader,'following',None):raise ValueError("跟随中请先停止，再开始本轮")
            if getattr(self.leader,'recording',None):raise ValueError("录制中请先保存或废弃片段")
            if not self.voice.status()['available']:raise ValueError('语音提醒未就绪，请先试听')
            self.base_motion.set_enabled({'enabled':False})
            self.token=uuid.uuid4().hex;self.buttons=ButtonEdges();self.error=None;self.job_id=None;self.sid=None;self.last_segment=None;self.count=0
            self._sides_held={'left':True,'right':True};self._side_parked={'left':None,'right':None}
            self._native_source=False
            self.mirror_error=None
            self.setting_pose=setting_pose;self.round_pose=pose
            self.work_pose_ready=False;self._work_grippers=None
            self.segments=[]
            self.home_release_result = self.home_release_error = None
            self.motion_buttons_enabled=motion_allowed
            self.enabled=True;self.state='PREPARING'
            try:
                if motion_allowed:self.base_motion._set_enabled({'enabled':True},mode='capture')
                self.commands.put_nowait(('prepare',self.token))
            except Exception:
                self.enabled=False;self.motion_buttons_enabled=False;self.state='DISABLED'
                self.base_motion.disarm();raise
        return self.status()

    def set_motion_buttons(self, body:dict):
        if type(body.get('enabled')) is not bool:raise ValueError('请明确启用或关闭运动按键')
        with self.lock:
            if not self.enabled or self.linked_test is not None:raise ValueError('请先启用本轮采集')
            token=self.token
            self.motion_buttons_epoch+=1
            epoch=self.motion_buttons_epoch
            self.motion_buttons_enabled=body['enabled']
            if not body['enabled']:
                self.base_motion.set_enabled({'enabled':False})
                return self.status()
        try:self.base_motion._set_enabled({'enabled':True},mode='capture')
        except Exception:
            with self.lock:
                if token==self.token and epoch==self.motion_buttons_epoch:self.motion_buttons_enabled=False
            raise
        with self.lock:
            if not self.current(token):
                raise ValueError('本轮采集已结束')
            return self.status()

    def command(self,action):
        if self.linked_test is not None:raise ValueError('轨迹测试期间只能停止测试')
        if action=='return_work':
            with self.lock:
                if not self.enabled or self.state!='HOLDING':raise ValueError('请先结束当前片段再回作业姿态')
                self.state='RETURNING';self.work_pose_ready=False
            self.commands.put_nowait(('return_work',self.token));return self.status()
        if action=='traj_forward':
            with self.lock:ok=self.enabled and self.state=='HOLDING'
            if not ok:raise ValueError('当前状态不接受该操作（需在起点保持状态）')
            with self.lock:self.state='GOING_SAFE'
            self.commands.put_nowait((action,self.token))
            return self.status()
        with self.lock:
            allowed=(action=='start' and self.state=='HOLDING' or action=='stop' and self.state=='RECORDING')
            if not self.enabled or not allowed or self.switching:
                # 2026-12-10 现场：自动段按开始键只报“当前状态不接受该操作”，
                # 与随后出现的到位超时混在一起，看起来像按键引发了故障。
                hint='（正在沿轨迹前往作业姿态，请等待到位）' if self.state=='GOING_SAFE' else ''
                raise ValueError('当前状态不接受该操作，请稍候或检查故障'+hint)
            self.state='STARTING' if action=='start' else 'STOPPING'
            self.commands.put_nowait((action,self.token))
        if action=='stop':self.voice.interrupt()
        return self.status()

    def current(self,token):return self.enabled and token==self.token and not self.p.closing.is_set()

    def require(self,token):
        if not self.current(token):raise ValueError('本轮操作已取消')

    def wait(self,predicate,token,timeout=8,message=None):
        end=time.monotonic()+timeout
        while self.current(token) and time.monotonic()<end:
            result=predicate()
            if result:return result
            self.shutdown.wait(.04)
        raise ValueError(message or '等待状态确认超时或采集已取消')

    def say(self,name,token):self._announce(name,lambda:self.current(token))

    def _announce(self,name,current):
        """2026-10-30 现场修正:到位播报未结束时就开录,"录制已经开始"挤不进
        去(语音正在播放)报错把整轮杀死的根因——新语音自动打断旧语音重播,
        语音层错误不再影响采集流程。"""
        try:
            self.voice.say(name,current)
        except ValueError as exc:
            if '语音正在播放' not in str(exc):raise
            self.voice.interrupt();time.sleep(.3)
            try:self.voice.say(name,current)
            except Exception:pass

    def hold_settled(self):
        """回放/回位等待谓词:双方保持到位=成功;保持故障立即抛错交上层兜底,
        不再干等到300s超时(2026-10-28 用户要求:不能卡死整个流程)。"""
        pub=self.leader.capture_hold.public()
        if pub.get('error'):raise ValueError(pub['error'])
        return pub['state']=='HELD'

    def _replay_paths(self,traj,target,sides=('left','right'),*,max_entry_gap=None):
        """2026-10-29 流程定稿(用户):轨迹在调姿期间录制——第一帧=HOME(0点/
        拖拽起点),最后一帧=作业姿态(保存时位置)。target='home'→终点traj[s][0];
        'work'→终点traj[s][-1]。就近接入:已在目标端0.1rad内→该侧跳过;否则从
        离当前最近的路径点向目标端截取,绝不造访另一端;双侧共用同一总时长
        同步到达。单侧镜像轨迹的对侧不按自己的编码器截段：它没有被拖过，
        编码器停在 HOME，按它截会把回 HOME 和去作业姿态截成两条不同的路。
        对侧用被拖一侧的同一段下标。"""
        if (traj.get('mirrored') and {traj.get('demonstrated_side'), traj.get('mirrored_side')} == {'left', 'right'}
                and len(traj.get(traj['demonstrated_side']) or []) == len(traj.get(traj['mirrored_side']) or []) >= 2):
            return self._aligned_mirror_replay(traj, target, max_entry_gap)
        seqs={};samples=getattr(self.leader,'samples',None) or {}
        for side in sides:
            full=traj.get(side) or []
            if len(full)<2:continue
            rows=[samples.get(f'{side}_joint_{i}',{}) for i in range(1,7)]
            def dist(wp):
                return max((abs(j.get('raw_rad',9.)-w) for j,w in zip(rows,wp)),default=9.)
            goal=full[0] if target=='home' else full[-1]
            if dist(goal)<=.1:continue  # 该侧已在目标端
            entry=min(range(len(full)),key=lambda k:dist(full[k]))
            if max_entry_gap is not None and dist(full[entry]) > max_entry_gap:
                raise ValueError('示教臂离已录轨迹过远，请先回到轨迹附近')
            seq=full[entry::-1] if target=='home' else full[entry:]
            if len(seq)==1:
                seq=[[j.get('raw_rad') for j in rows],seq[0]]
            if len(seq)>=2:seqs[side]=seq
        if not seqs:return {},{}
        # 2026-10-29 现场修正:双侧共用同一总时长(最长剩余行程×录制节拍),
        # 各侧节拍=总时长/自身段数——同时出发同时到达,恢复同步运动。
        span=max(len(s)-1 for s in seqs.values())
        periods={side:span*(1./TRAJ_HZ)/(len(s)-1) for side,s in seqs.items()}
        return seqs,periods

    def _aligned_mirror_replay(self, traj, target, max_entry_gap):
        """对侧回放被拖一侧的同一段，方向相反时就是同一条镜像轨迹。"""
        demo = traj['demonstrated_side']
        other = traj['mirrored_side']
        demo_full, other_full = traj[demo], traj[other]
        samples = getattr(self.leader, 'samples', None) or {}

        def dist(side, waypoint):
            rows = [samples.get(f'{side}_joint_{i}', {}) for i in range(1, 7)]
            return max((abs(row.get('raw_rad', 9.) - value) for row, value in zip(rows, waypoint)), default=9.)

        goal = 0 if target == 'home' else len(demo_full) - 1
        if dist(demo, demo_full[goal]) <= .1:
            return {}, {}
        entry = min(range(len(demo_full)), key=lambda index: dist(demo, demo_full[index]))
        if max_entry_gap is not None and dist(demo, demo_full[entry]) > max_entry_gap:
            raise ValueError('示教臂离已录轨迹过远，请先回到轨迹附近')
        indexes = list(range(entry, -1, -1)) if target == 'home' else list(range(entry, len(demo_full)))
        if len(indexes) < 2:
            return {}, {}
        sequences = {demo: [demo_full[index] for index in indexes]}
        other_seq = [other_full[index] for index in indexes]
        # 对侧示教臂还停在 HOME 时，不要直线甩到这段起点；整机改由被拖一侧实时镜像。
        if dist(other, other_seq[0]) <= .15:
            sequences[other] = other_seq
        span = max(len(sequence) - 1 for sequence in sequences.values())
        periods = {side: span * (1. / TRAJ_HZ) / (len(sequence) - 1) for side, sequence in sequences.items()}
        return sequences, periods

    def _deny_voice(self):
        try:self.voice.say('failed')
        except Exception:pass

    def _say_async(self,name,current=None):
        # 短提示异步播放，避免阻塞20ms按键监听线程
        def play():
            try:
                if current is None:self.voice.say(name)
                elif current():self.voice.say(name,current)
            except Exception:pass
        threading.Thread(target=play,daemon=True,name='capture-voice-'+name).start()

    def save_pose(self,body:dict):
        if set(body)-{'target_device_id'}:raise ValueError('起始姿态只能从当前示教反馈记录')
        target=body.get('target_device_id') or self.config.get('target_device_id')
        validate_target(self.p,target)
        with self.lock:
            if not self.enabled or not self.setting_pose or self.state!='ADJUSTING' or self.worker_busy or self.switching:raise ValueError('请先进入跟随调姿并摆稳，再记录起始姿态')
            if target!=self.config['target_device_id']:raise ValueError('请记录当前跟随整机的起始姿态')
            self.state='SAVING_POSE';self.error=None
            self.commands.put_nowait(('save_following',self.token))
        return self.status()

    def save_following_pose(self,token):
        # 2026-10-27 用户要求：按下记录键=立即把"整机当前角度+示教臂当前角度"一起存为起点，
        # 不再等待"整机跟到示教姿态"——两侧各存各的实际值，下轮各自回到记录值。
        self.ensure_both_held(token)
        # 2026-10-29 用户要求:不做摆稳/速度检测,受力保持即直接保存。
        self.say('holding',token)  # 按键立即有语音反馈
        self.control('hold',token)
        self._wait_capture_phase('aligning',token,message='整机保持确认超时：请稍候重按记录键')
        robot=self.target.driver_state()
        with self.lock:
            self.require(token)
            pose=capture_pose.record(self.p,self.leader,self.config['target_device_id'],robot,following_job=self.job_id,persist=False)
            if self.config.get('single_side'):
                stored=self._seal_trajectory(pose,validate_path=True)
            else:
                self.p.db.put('leader','capture-start-pose',pose)
            # 2026-12-09 现场：镜像只是回放计划，记录本身必须成功。缺示教标定时
            # 先保存实测姿态（整机已记录起点），镜像在启用/回放时再给出提示，
            # 不能因为镜像算不出来就把整次保存判失败。
            self.start_pose=pose;self.round_pose=pose;self.mirror_error=None
            try:self.round_pose=self._with_native_mirror(copy.deepcopy(pose))
            except ValueError as exc:
                # 回退到实测姿态：没有回放计划也不能让 round_pose 停在未定义状态。
                self.mirror_error=str(exc);self.round_pose=copy.deepcopy(pose)
            self.setting_pose=False
            # 2026-12-09 现场：镜像未生成时用实测姿态判定到位（否则 round_pose 里
            # 没有 return_trajectory，判定恒为“未到位”，整机就没了跟随目标）。
            # 已镜像的姿态仍按镜像终点核验，避免“示教臂到位=整机到位”的误判。
            mirrored=(self.round_pose.get('return_trajectory') or {}).get('mirrored')
            self.work_pose_ready=not mirrored or self._work_pose_reached()
        self.say('pose_saved',token)
        if self.config.get('single_side'):self.say('traj_done' if stored else 'traj_skipped',token)
        self._work_grippers=copy.deepcopy(pose.get('gripper_opening'))
        self._refresh_parked()
        self.control('hold',token)
        if self.work_pose_ready:self.say('at_start',token)
        # Saving succeeds even if the derived mirror goal has not been reached.
        # Its distance is readiness state, not a save error.
        with self.lock:self.require(token);self.state='HOLDING'

    def teaching_mirror_target(self, channel, mapped):
        """未拖动的示教臂跟随被拖一侧，算法与整机镜像指令相同。"""
        if not channel or channel.get('holding') or channel.get('replay') or not channel.get('single_side'):
            return {}
        if len(mapped) != 14:
            return {}
        parked = channel.get('side_parked') or {}
        held = [side for side in ('left', 'right') if channel.get('sides_held', {}).get(side)]
        free = [side for side in ('left', 'right') if side not in held]
        if len(held) != 1 or len(free) != 1 or held[0] not in parked or free[0] not in parked:
            return {}
        from .leader.mapping import native_mirror_ratios
        ratio = native_mirror_ratios()
        free_base = 0 if free[0] == 'left' else 7
        target = [parked[held[0]][i] + (mapped[free_base + i] - parked[free[0]][i]) * ratio[i]
                  for i in range(6)]
        if any(not math.isfinite(value) or abs(value) > 12.5 for value in target):
            return {}
        return {held[0]: target}

    def track_teaching_mirror(self, channel, mapped):
        hold = getattr(self.leader, 'capture_hold', None)
        if hold is None:
            return
        targets = self.teaching_mirror_target(channel, mapped)
        clear = getattr(hold, 'clear_mirror_goals', None)
        if clear:
            clear()
        setter = getattr(hold, 'set_mirror_goal', None)
        if not setter:
            return
        for side, target in targets.items():
            setter(side, target)

    def _anchor_replay_mirror(self, trajectory, robot_q):
        """回放时整机对侧继续按拖拽那套镜像跟着被拖示教臂，不读停在 HOME 的那条编码器。"""
        if not (self._native_source and (trajectory or {}).get('mirrored')):
            return
        demo = trajectory.get('demonstrated_side')
        other = trajectory.get('mirrored_side')
        if {demo, other} != {'left', 'right'} or len(robot_q) != 14:
            return
        demo_raw = self._raw_waypoint(demo)
        if demo_raw is None:
            return
        demo_base = 0 if demo == 'left' else 7
        other_base = 0 if other == 'left' else 7
        self._sides_held = {demo: False, other: True}
        self._side_parked = {
            demo: demo_raw + [float(robot_q[demo_base + 6])],
            other: [float(value) for value in robot_q[other_base:other_base + 7]],
        }

    def _raw_waypoint(self, side):
        now=time.monotonic()
        rows=[self.leader.samples.get(f'{side}_joint_{i}',{}) for i in range(1,7)]
        values=[row.get('raw_rad') for row in rows]
        if any(not isinstance(value,(int,float)) or not math.isfinite(value) for value in values):
            return None
        if any(not 0<=now-(row.get('received_monotonic') or 0)<=.2 for row in rows):
            return None
        return [round(value,6) for value in values]

    @staticmethod
    def _stationary_trajectory(traj):
        return all(not lane or all(max(abs(a-b) for a,b in zip(row,lane[0]))<=.01 for row in lane[1:])
                   for lane in (traj.get('left'),traj.get('right')))

    def _check_stationary_replay(self, traj):
        if self._stationary_trajectory(traj) and not self._work_pose_reached():
            raise ValueError('已存轨迹只记录了静止作业姿态，无法自动前往。请从 HOME 重新示教到作业姿态并保存')

    def _adjust_sample(self):
        """拖拽侧和正在镜像跟随的那一侧一起采样，回放才能沿跟随轨迹倒回去。"""
        with self.leader.lock:
            hold=self.leader.capture_hold
            is_free=getattr(hold,'is_free',lambda s:not hold.owns(s))
            mirroring=set(getattr(hold,'mirroring_sides',lambda:[])())
            return {side:self._raw_waypoint(side) for side in ('left','right')
                    if is_free(side) or side in mirroring}

    def _trajectory_sampler(self):
        """5Hz采样卸力侧和镜像跟随侧的J1–J6原始角，直到离开调姿。"""
        period=1./TRAJ_HZ
        while not self.shutdown.wait(period) and not self.p.closing.is_set():
            sampled=self._adjust_sample()
            with self.lock:
                traj=self._traj
                if self.state!='ADJUSTING' or not self.config.get('single_side') or traj is None:break
                for side,path in sampled.items():
                    if path is None:continue
                    traj[side].append(path)

    def _mirror_path(self,demo,path):
        """跨侧镜像:demo原始 → 逻辑角(减零位/乘方向) → 对侧原始。
        纯标定换算,无猜测符号;零位偏差同时消除。"""
        profile=self.leader.calibration.active or {}
        joints=profile.get('joints',{});other='right' if demo=='left' else 'left'
        out=[]
        for waypoint in path:
            row=[]
            for i in range(1,7):
                cd=joints.get(f'{demo}_joint_{i}');co=joints.get(f'{other}_joint_{i}')
                if not cd or not co:raise ValueError('镜像换算缺少示教标定')
                logical=cd.get('joint_reference_rad',0)+cd['direction']*(waypoint[i-1]-cd['motor_reference_rad'])*cd.get('joint_rad_per_motor_rad',1)
                row.append(round(co['motor_reference_rad']+co['direction']*(logical-co.get('joint_reference_rad',0))/co.get('joint_rad_per_motor_rad',1),6))
            out.append(row)
        return out

    @staticmethod
    def _native_mirror_side(pose):
        if (pose or {}).get('leader_angle_source') == NATIVE_ANGLE_SOURCE:
            trajectory = pose.get('return_trajectory') or {}
            if trajectory.get('mirrored'):
                return trajectory.get('mirrored_side')
        return None

    def _validate_native_mirror_limits(self, pose, bounds):
        """单侧示教的镜像路径直接保存。整机软限位由原厂驱动执行，不再在这里拒绝记录。"""
        return

    def _with_native_mirror(self, pose, scope=None):
        """Derive a dual-arm playback plan without replacing the measured pose."""
        if ((pose or {}).get('leader_angle_source') != NATIVE_ANGLE_SOURCE
                or active_side(self.config.get('active_side') if scope is None else scope) != 'both'):
            return pose
        trajectory = pose.get('return_trajectory') or {}
        if trajectory.get('mirrored') or trajectory.get('demonstrated_scope', 'both') != 'both':
            return pose
        arms = ('left', 'right')
        if any(len(trajectory.get(side) or []) < 2 for side in arms):
            return pose
        if any(len(row) != 6 for side in arms for row in trajectory[side]):
            raise ValueError('镜像回放需要完整的示教臂6轴轨迹')
        moving = [side for side in arms if not self._stationary_trajectory({side: trajectory[side]})]
        if len(moving) != 1:
            return pose
        demo = moving[0]
        other = 'right' if demo == 'left' else 'left'
        if direct_enabled(self.p):
            from .leader.mapping import native_mirror_ratios
            ratio = native_mirror_ratios()
        else:
            profile = self.leader.calibration.active or {}
            if not profile.get('id') or profile['id'] != pose.get('leader_profile_version'):
                raise ValueError('镜像回放需要原示教标定，请重新跟随调姿并保存')
            gains = {}
            for side in arms:
                gains[side] = []
                for axis in range(1, 7):
                    cal = profile.get('joints', {}).get(f'{side}_joint_{axis}', {})
                    direction = cal.get('direction')
                    scale = finite(cal.get('joint_rad_per_motor_rad', 1))
                    if type(direction) is not int or direction not in (-1, 1) or scale <= 0:
                        raise ValueError(f'镜像回放缺少有效示教标定：{side} J{axis}')
                    gains[side].append(direction * scale)
            ratio = [a / b for a, b in zip(gains[demo], gains[other])]
        source = trajectory[demo]
        source_home, other_home = source[0], trajectory[other][0]
        # Vendor angles already start at each arm's measured HOME. Convert their
        # travel through the known physical-side directions (legacy: calibration)
        # without moving the measured HOME anchor. Reflection is its own inverse.
        mirrored = [[finite(home + (finite(value) - start) * gain)
                     for home, value, start, gain in zip(other_home, waypoint, source_home, ratio)]
                    for waypoint in source]
        playback = copy.deepcopy(pose)
        playback['return_trajectory'].update({other: mirrored, 'mirrored': True,
                                               'demonstrated_side': demo, 'mirrored_side': other})
        self._validate_native_mirror_limits(playback, playback.get('robot_joint_limits'))
        playback['raw_motor_rad'][other] = mirrored[-1][:]
        # 整机这一侧若已在调姿中实时镜像，position_rad 里就是当时的实测角（含下垂）。
        # 不再用理想镜像角覆盖，到位判断才能和示教侧一样用实测对实测。
        return playback

    def trajectory_test(self,body:dict):
        """仅示教臂回放已录轨迹(整机不联动):双侧受力保持后沿轨迹回放
        (默认倒序回安全位,direction=forward 原序去起点位置)并保持。
        保持(HELD)状态下可再次调用连续换向测试。"""
        with self.lock:
            if self.enabled or self.worker_busy or self.linked_test:raise ValueError('当前会话或自动步骤尚未结束')
            if self.leader_test_thread and self.leader_test_thread.is_alive():raise ValueError('示教臂测试正在准备')
            self.worker_busy = True
        try:
            return self._test_leader_trajectory(body)
        finally:
            with self.lock:self.worker_busy = False

    def _test_leader_trajectory(self, body):
        if self.leader.following or self.leader.home.active or self.leader.recording:raise ValueError('示教臂正忙，请稍后再测试')
        pose = self._with_native_mirror(self.start_pose or self.p.db.get('leader','capture-start-pose'))
        traj = (pose or {}).get('return_trajectory')
        if not traj or not traj.get('left') or not traj.get('right'):raise ValueError('当前没有已录制的轨迹')
        # 僵尸使能自动接管或失能(与开轮一致,2026-10-28 现场):上次测试后释放未完成留下的
        # 受力电机,优先无掉电接管保持;仅失能故障/半使能等无法接管的侧,避免砸臂。
        owns=getattr(self.leader.capture_hold,'owns',lambda side:False)
        arms=getattr(self.leader,'arms',{})
        samples=getattr(self.leader,'samples',{}) or {}
        def zombie(side):
            if not arms.get(side,{}).get('connected') or owns(side):
                return False
            return any(isinstance(samples.get(f'{side}_joint_{i}',{}).get('status'),(int,float))
                       and samples[f'{side}_joint_{i}']['status']!=0 for i in range(1,7))
        sides=[s for s in ('left','right') if zombie(s)]
        adopt_enabled=getattr(self.leader.capture_hold,'adopt_enabled',None)
        sides=[s for s in sides if not (callable(adopt_enabled) and adopt_enabled(s))]
        if sides:
            self.voice.say('support')
            self.leader.release(None if len(sides)==2 else sides[0])
            deadline=time.monotonic()+5
            while time.monotonic()<deadline and not all(samples.get(f'{s}_joint_{i}',{}).get('status',0)==0 for s in sides for i in range(1,7)):
                time.sleep(.05)
            if not all(samples.get(f'{s}_joint_{i}',{}).get('status',0)==0 for s in sides for i in range(1,7)):
                raise ValueError('示教臂失能确认超时：请托住后重试')
        forward=body.get('direction')=='forward'
        if self._stationary_trajectory(traj):raise ValueError('已存轨迹只记录了静止作业姿态，请重新示教后测试轨迹')
        paths,periods=self._replay_paths(traj,'work' if forward else 'home')
        hold=self.leader.capture_hold
        # 2026-10-29 现场修正:清除上一次回放残留的FAULT/错误(如弱臂整定超时),
        # 让仅示教臂测试可以立即重试,不必先卸力。
        if hold.active and (hold.error or any(a.get('phase')=='FAULT' for a in hold.arms.values())):
            with self.leader.lock:hold.cancel_return(clear_error=True)
        hold.hold()  # 未连接/未标定/忙时在此给出具体原因
        deadline=time.monotonic()+15
        with self.lock:self.trajectory_test_error=None
        def run():
            try:
                deadline=time.monotonic()+15
                while time.monotonic()<deadline:
                    pub=hold.public()
                    if pub['state']=='HELD':break
                    if hold.error:raise ValueError(hold.error)
                    time.sleep(.05)
                else:raise ValueError('示教臂保持确认超时，请托住后重试')
                if paths:hold.return_to_waypoints(paths,period=1./TRAJ_HZ,periods=periods)  # 倒带播放(同步节拍)
            except ValueError as exc:
                with self.lock:self.trajectory_test_error=str(exc)
        self.leader_test_thread=threading.Thread(target=run,daemon=True,name='capture-traj-test')
        self.leader_test_thread.start()
        return self.status()

    def linked_trajectory_test(self, body: dict):
        direction = body.get('direction')
        if direction not in ('return', 'forward'):
            raise ValueError('请选择回 HOME 或去作业姿态')
        return self._queue_linked_replay(body, direction)

    def linked_home_release(self, body: dict):
        return self._queue_linked_replay(body, 'return', home_release=True)

    def _queue_linked_replay(self, body, direction, *, home_release=False):
        if body.get('confirm') is not True or body.get('supported') is not True:
            raise ValueError('请确认已托住示教臂、运动区域已让开')
        did = safe_id(body.get('target_device_id'))
        side = 'both' if home_release else active_side(body.get('active_side'))
        validate_target(self.p,did)
        with self.lock:
            if (self.enabled or self.linked_test or self.worker_busy or self.park_id or self.unpower_busy
                    or self.cleanup_thread and self.cleanup_thread.is_alive()
                    or self.leader_test_thread and self.leader_test_thread.is_alive()):
                raise ValueError('请先结束当前会话或轨迹测试')
            if self.job_id and (self.p.db.get('job',self.job_id) or {}).get('state') not in TERMINAL:
                raise ValueError('上一轮跟随尚未停止')
            if (self.leader.home.active or self.leader.following or self.leader.recording
                    or self.leader.capture_hold.public()['state'] not in ('HELD','RELEASED','GRAVITY_COMPENSATION')):
                raise ValueError('示教臂未处于可测试状态')
            pose = self._with_native_mirror(copy.deepcopy(capture_pose.validate(self.start_pose,self.leader,did)), side)
            trajectory = pose.get('return_trajectory') or {}
            sides = capture_sides({'active_side':side})
            if any(len(trajectory.get(arm) or []) < 2 for arm in ('left','right')) or self._stationary_trajectory(
                    {arm:trajectory[arm] for arm in sides}):
                raise ValueError('当前方向没有可用的示教轨迹，请重新记录')
            self.base_motion.set_enabled({'enabled':False})
            self.motion_buttons_enabled=False
            self.linked_test = {'direction':direction,'target_device_id':did,'active_side':side,
                                'single_side':True,'home_release':home_release}
            if home_release:
                self.home_release_result = self.home_release_error = None
            self.token = uuid.uuid4().hex
            self.enabled = True
            self.state = 'PREPARING'
            self.error = self.trajectory_test_error = None
            self.job_id = self.sid = None
            self.setting_pose = self.work_pose_ready = False
            self._work_grippers = None
            self._sides_held = {arm:True for arm in ('left','right')}
            self._side_parked = {'left':None,'right':None}
            self.round_pose = pose
            self.commands.put_nowait(('linked_test', self.token))
        return self.status()

    def _run_linked_test(self, token):
        test = self.linked_test
        target = None
        replay_started = False
        home_release = test.get('home_release', False)
        try:
            self.require(token)
            target = self.target_factory(self.p,test['target_device_id'])
            if direct_enabled(self.p):
                if self.p.config.get('allow_hardware_execution') is not True:
                    raise ValueError('原厂有线直连真机执行尚未启用')
                self.p.ros_transport.ensure_wired(test['target_device_id'],commands=True)
            robot = target.driver_state()
            self._select_angle_source(robot)
            pose = capture_pose.validate(self.round_pose,self.leader,test['target_device_id'],robot)
            trajectory = pose['return_trajectory']
            profile = self.leader.calibration.active
            robot_path = portable_trajectory({**pose,'robot_joint_limits':robot.get('joint_limits')},profile,self.leader.mapping)
            forward = test['direction'] == 'forward'
            sides = capture_sides(test)
            # Linked replay follows the teaching waypoints between the robot-only endpoints.
            measured_home=pose.get('leader_angle_source')==NATIVE_ANGLE_SOURCE and trajectory.get('robot_home_rad') is not None
            destination = -2 if forward else int(measured_home)
            endpoints = {side:robot_path[side]['positions'][destination][:6] for side in sides}

            def robot_at_goal(state):
                if not same_contract(state.get('contract'),pose['action_contract']):return False
                return endpoint_reached(state,endpoints,sides,
                                        HOME_TOLERANCE_RAD if home_release else .15)

            def endpoint_gap(state):
                """Worst arm axis at the endpoint, for the failure message."""
                if not state.get('valid'):return '整机反馈未就绪'
                worst=(None,0.)
                for side in sides:
                    base = 0 if side == 'left' else 7
                    for axis,(actual,target) in enumerate(zip(state['position_rad'][base:base+6],endpoints[side])):
                        gap=abs(actual-target)
                        if gap>worst[1]:worst=(JOINT_NAMES[base+axis],gap)
                return f'{worst[0]}差{worst[1]:.2f}rad' if worst[0] else '双方姿态差过大'

            current = capture_pose.validate_robot_pose(robot['position_rad'],robot)
            if any(self._raw_waypoint(side) is None for side in sides):
                raise ValueError('示教臂反馈陈旧，不能接入轨迹')
            off_path_home = False
            try:
                paths, periods = self._replay_paths(trajectory, 'work' if forward else 'home', sides,
                                                    max_entry_gap=HOME_ENTRY_TOLERANCE_RAD if home_release else None)
            except ValueError as exc:
                # 离已录轨迹远不再拒绝。先对齐到整机当前姿态，再沿已有安全回 HOME 路径一起慢速回去。
                if not home_release or '离已录轨迹过远' not in str(exc):
                    raise
                if not self._native_source:
                    robot = self._align_pair_at_home_if_needed(token, target, trajectory, robot, until_home=True)
                    if self.leader.capture_hold.public()['state'] == 'GRAVITY_COMPENSATION':
                        self.ensure_both_held(token)
                    self._release_at_linked_home(token, target, robot_at_goal, trajectory)
                    return
                self._match_teaching_to_robot(token, robot)
                robot = target.driver_state()
                paths, periods = self._safe_home_teaching_paths(trajectory, robot)
                off_path_home = True
            if home_release and self._native_source and any(
                    abs(q) > HOME_TOLERANCE_RAD for side in sides for q in trajectory[side][0]):
                raise ValueError('作业轨迹的起点离 HOME 过远，请从 HOME 重新示教')
            if not paths and robot_at_goal(robot):
                if home_release:
                    if self.leader.capture_hold.public()['state'] == 'GRAVITY_COMPENSATION':
                        self.ensure_both_held(token)
                    self._release_at_linked_home(token, target, robot_at_goal, trajectory)
                return
            spec = {'active_side':test['active_side']}
            if test['active_side'] != 'both':
                spec['work_pose'] = {'position_rad':current[:],'gripper_opening':gripper_feedback(robot)}
            with self.lock:
                self.require(token)
                self.target = target
                self.leader.capture_hold.hold()
            self.wait(self.hold_settled,token,15,message='示教臂保持确认超时')
            # Keep the start check and registration atomic with respect to cancellation.
            with self.lock:
                self.require(token)
                self.p.start_follow_job({**spec,'target_device_id':test['target_device_id'],'mode':'hardware',
                    'source':'leader','task':'联动回 HOME 并卸力' if home_release else '联动轨迹测试',
                    'purpose':'debug','continuous':True,
                    'speed_mode':'source','transport':'wired' if direct_enabled(self.p) else 'ros2',
                    'velocity_mode':'adaptive','ttl_ms':1000,'fps':5,'record':False,'confirm':True,'start_mode':'absolute','handheld_capture':True},token)
            self.wait(lambda:self.sid and (self.p.db.get('job',self.job_id) or {}).get('ack_seq',0)>0,
                      token,15,message='联动跟随未收到整机确认')
            with self.lock:
                self.require(token)
                self.state='GOING_SAFE' if forward else 'RETURNING'
                self._replay=True
                self._sides_held={arm:arm not in sides for arm in ('left','right')}
                if not off_path_home:
                    self._anchor_replay_mirror(trajectory, current)
            self.control('resume',token,replay='home' if home_release else 'test')
            if paths:
                with self.lock:
                    self.require(token)
                    replay_started = True
                    self.leader.capture_hold.return_to_waypoints(paths,period=1./TRAJ_HZ,periods=periods)
            self.wait(self.hold_settled,token,300,message='示教臂轨迹回放到位超时')
            try:
                self.wait(lambda:robot_at_goal(target.driver_state()),token,15,message='整机未到达所选轨迹端点')
            except ValueError:
                if not self.current(token):raise
                raise ValueError('整机未到达所选轨迹端点（'+endpoint_gap(target.driver_state())+'）')
            self.control('hold',token)
            self._wait_capture_phase('aligning',token,8,message='整机保持确认超时')
            if home_release:self._release_at_linked_home(token, target, robot_at_goal, trajectory)
        except Exception as exc:
            with self.lock:
                if self.current(token):
                    if home_release:self.home_release_error = str(exc)
                    else:self.trajectory_test_error = str(exc)
                    if self.job_id in self.p.stops:self.p.stops[self.job_id].set()
                    if replay_started:self.leader.capture_hold.cancel_return()
                    if home_release:self.leader.capture_hold.cancel_release()
        finally:
            self._finish_linked_test(target)

    def _release_at_linked_home(self, token, target, robot_at_goal, trajectory):
        hold = self.leader.capture_hold

        def check_robot():
            if not robot_at_goal(target.driver_state()):
                raise ValueError('整机 HOME 反馈失效或偏离，已暂停卸力')

        check_robot()
        with self.lock:
            self.require(token)
            with self.leader.lock:
                pub = hold.public()
                if pub.get('error') or pub['state'] not in ('HELD','RELEASED'):
                    raise ValueError('示教臂保持未确认，已暂停卸力')
                for side in ('left','right'):
                    actual = self._raw_waypoint(side)
                    if actual is None or max(abs(a-b) for a,b in zip(actual,trajectory[side][0])) > HOME_TOLERANCE_RAD:
                        raise ValueError('示教臂未到达 HOME，已暂停卸力')
                    expected_status = 1 if hold.owns(side) else 0
                    if any(self.leader.samples[f'{side}_joint_{i}']['status'] != expected_status for i in range(1,7)):
                        raise ValueError('示教臂电机状态未确认，已暂停卸力')
                self.state = 'UNPOWERING'
        self._release_held_arms(token=token, check=check_robot)
        with self.lock:
            self.require(token)
            self.home_release_result = 'completed'

    def _finish_linked_test(self, target):
        with self.lock:
            self.enabled = False
            job_id = self.job_id
            if job_id in self.p.stops:self.p.stops[job_id].set()
        try:
            if job_id:
                deadline = time.monotonic() + 12
                while time.monotonic() < deadline and not self.p.closing.is_set():
                    job = self.p.db.get('job',job_id) or {}
                    if job.get('state') in TERMINAL:
                        if job.get('error'):
                            self._linked_cleanup_error(job['error'])
                        break
                    self.shutdown.wait(.04)
                else:
                    self._linked_cleanup_error('整机联动停止尚未确认，请检查任务状态')
        finally:
            try:
                if target is not None:target.close()
            finally:
                with self.lock:
                    self.target = self.sid = self.round_pose = None
                    self.linked_test = None
                    self._replay = self.work_pose_ready = False
                    self.state = 'DISABLED'

    def _linked_cleanup_error(self, message):
        with self.lock:
            if self.linked_test.get('home_release'):
                self.home_release_error = self.home_release_error or message
            else:
                self.trajectory_test_error = self.trajectory_test_error or message

    def _seal_trajectory(self,pose,*,validate_path=False):
        """Save demonstrated paths and derive an unrecorded counterpart."""
        with self.lock:
            traj=copy.deepcopy(self._traj) or {'left':[],'right':[]}
        recorded={s:len(traj.get(s) or []) for s in ('left','right')}
        if recorded['left']<2 and recorded['right']<2:
            if pose is not None:
                pose.pop('return_trajectory',None)
                self.p.db.put('leader','capture-start-pose',pose)
            with self.lock:self._traj=None
            return False
        moving=[s for s in ('left','right') if not self._stationary_trajectory({s:traj.get(s)})]
        mirrored_side=None
        native=(pose or {}).get('leader_angle_source')==NATIVE_ANGLE_SOURCE
        demo=moving[0] if not native and len(moving)==1 and active_side(self.config.get('active_side'))=='both' else None
        if validate_path:
            for side in ('left','right'):
                lane=traj[side]
                if lane and lane[-1]!=pose['raw_motor_rad'][side]:
                    lane.append(pose['raw_motor_rad'][side][:])
        if demo:
            mirrored_side='right' if demo=='left' else 'left'
            traj[mirrored_side]=self._mirror_path(demo,traj[demo])
            if pose is not None and 'raw_motor_rad' in pose:
                pose['raw_motor_rad'][mirrored_side]=traj[mirrored_side][-1][:]
        if pose is not None:
            side=active_side(self.config.get('active_side'))
            if native:
                # Only the free demonstration arm is sampled. The untouched
                # held arm may have just its initial HOME point; represent its
                # stationary lane explicitly so mirror/replay can use it.
                for arm in ('left','right'):
                    if len(traj[arm])==1:traj[arm].append(traj[arm][0][:])
            if side!='both':
                other='right' if side=='left' else 'left'
                traj[other]=[pose['raw_motor_rad'][other][:] for _ in range(len(traj[side]))]
            pose['return_trajectory']={'left':traj['left'],'right':traj['right'],
                'mirrored':mirrored_side is not None,'duration_s':round(max(len(traj[s]) for s in ('left','right'))/TRAJ_HZ,1)}
            if native:
                pose['return_trajectory']['demonstrated_scope'] = side
                if traj.get('robot_home_rad') is not None:
                    pose['return_trajectory']['robot_home_rad']=traj['robot_home_rad']
            if mirrored_side:
                pose['return_trajectory'].update(demonstrated_side=demo,mirrored_side=mirrored_side)
                if 'position_rad' in pose:
                    mapped=mapped_trajectory(pose['return_trajectory'],self.leader.calibration.active or {},
                                             self.leader.mapping,pose['position_rad'],pose.get('robot_joint_limits'))
                    base=0 if mirrored_side=='left' else 7
                    pose['position_rad'][base:base+6]=mapped[mirrored_side]['positions'][-1][:6]
        if validate_path:
            # Validate what was measured before persisting. Native mirroring is
            # an optional playback plan, checked separately after this save;
            # requiring its calibration here prevents saving the real path.
            checked=pose if native else self._with_native_mirror(pose)
            work_environment(checked,self.leader.calibration.active or {},self.leader.mapping)
        self.p.db.put('leader','capture-start-pose',pose)
        with self.lock:self._traj=None
        return True

    def monitor(self):
        while not self.shutdown.wait(.02) and not self.p.closing.is_set():
            if not self.enabled:continue
            try:
                with self.leader.lock:
                    now=time.monotonic();samples=copy.deepcopy(self.leader.handheld);failure=None
                    for side in ('left','right'):
                        arm=self.leader.arms.get(side,{})
                        if not arm.get('connected'):failure=(side+'串口断开',side+'_disconnect');break
                        h=samples.get(side,{})
                        if not h or now-h.get('received_monotonic',0)>.2:failure=(side+'手持反馈中断','feedback');break
                        for i in range(1,7):
                            j=self.leader.samples.get(f'{side}_joint_{i}',{})
                            if now-j.get('received_monotonic',0)>.2:failure=(side+'电机反馈中断','feedback');break
                    if not failure and self.leader.capture_hold.error:failure=(self.leader.capture_hold.error,'failed')
                if failure:self.fault(*failure)
                if not self.enabled:continue
                if self.job_id:
                    job=self.p.db.get('job',self.job_id)
                    if job and job['state'] in TERMINAL:self.fault(job.get('error') or '跟随会话已结束','failed');continue
                if self.linked_test is not None:continue
                if self.config.get('single_side') and self.config.get('toggle'):
                    toggle=binding(self.config['toggle'],'单条切换',legacy_side='left')
                    sample=samples.get(toggle['side'],{})
                    pressed=sample.get('buttons',[False]*5)[toggle['bit']]==toggle['active_high']
                    if self.buttons.feed('toggle',pressed,sample.get('seq'),now,.2):
                        try:self.switch_active_side()
                        except ValueError as exc:
                            with self.lock:self.error='左右切换未生效：'+str(exc)
                            self._say_async('failed')
                for name,b in self.config.items():
                    if name not in ('start','stop','save'):continue
                    h=samples.get(b['side'],{});pressed=(h.get('buttons',[False]*5)[b['bit']]==b.get('active_high',True))
                    # 2026-10-27 用户确认：记录姿态/开始保持长按1秒触发，防止摆臂时误碰
                    if self.buttons.feed(name,pressed,h.get('seq'),now,1. if name in ('start','save') else .06):
                        try:self.save_key_press() if name=='save' else self.command(name)
                        except ValueError as exc:
                            # 被拒绝时不静默：网页状态显示原因并播报提醒，本轮采集不中断
                            with self.lock:self.error=f'{name}键未生效：{exc}'
                            threading.Thread(target=self._deny_voice,daemon=True,name='capture-button-denied').start()
            except Exception as exc:self.fault(str(exc),'failed')

    def fault(self,message,prompt='failed'):
        # Cancellation reaches sender immediately, before audio/network finalization.
        with self.lock:
            if not self.enabled:return
            self.enabled=False;self.state='FAULT';self.error=message
            if self.linked_test is not None:
                if self.linked_test.get('home_release'):
                    self.home_release_error=message
                    self.leader.capture_hold.cancel_release()
                else:self.trajectory_test_error=message
            if self.job_id and self.job_id in self.p.stops:self.p.stops[self.job_id].set()
            old_park=self.park_id;old_target=self.target
            old_home=self.leader.home.public().get('id') if getattr(self.leader,'home',None) and self.leader.home.active else None
        self.base_motion.stop()
        self.voice.interrupt()
        cancel=getattr(self.leader.capture_hold,'cancel_return',None)
        if cancel:cancel()
        def alert():
            try:
                if old_home:self.leader.home.stop(old_home)
            except Exception:pass
            if old_park and old_target:
                self._stop_robot_preparation(old_target,old_park)
            try:self.voice.say(prompt)
            except Exception as exc:self.error=message+'；'+str(exc)
        self.cleanup_thread=threading.Thread(target=alert,daemon=True,name='capture-fault-voice');self.cleanup_thread.start()

    def call(self,suffix,body):
        if not self.target or not self.sid:raise ValueError('跟随会话尚未就绪')
        return self.target.call('follow-sessions/'+self.sid+'/'+suffix,body)

    def resume_goal(self):
        state,mapping=self._angle_input(self.leader.state())
        held=held_names(mapping);positions=self.channel()['position_rad']
        if is_control_frame_skew(state):raise LeaderFrameSkew('示教两侧采样时间差超过100毫秒')
        mapped=preview(state,mapping,{n:positions[i] for i,n in enumerate(JOINT_NAMES) if n in held})['position_rad']
        channel=self.channel();channel['holding']=False
        return capture_positions(mapped,[0.]*14,channel)

    def control(self,action,token=None,*,replay=None):
        if token is not None:self.require(token)
        if action=='hold':
            hold=getattr(self.leader,'capture_hold',None)
            clear=getattr(hold,'clear_mirror_goals',None)
            if clear:clear()
        event=uuid.uuid4().hex
        body={'action':action,'event_id':event,'scope_ready':self.linked_test is not None or self.work_pose_ready and not self.setting_pose}
        if action=='resume':
            if replay is not None:body['replay']=replay
            if direct_enabled(self.p) and self.setting_pose and self.state=='PREPARING':
                body['align_initial']=True
            deadline=time.monotonic()+.5
            waiting=False
            while True:
                if token is not None:self.require(token)
                try:
                    body['position_rad']=self.resume_goal()
                    if waiting and time.monotonic()>=deadline:
                        raise LeaderFrameSkew('示教两侧采样时间差超过100毫秒，等待新帧未恢复')
                    break
                except LeaderFrameSkew:
                    if time.monotonic()>=deadline:raise
                    waiting=True
                    self.shutdown.wait(.02)
        if self.round_pose and self.linked_test is None:body['work_pose']=self._work_environment()
        if action=='return':
            body.update(pose_id=self.round_pose['id'],position_rad=self.round_pose['position_rad'])
        result=self.call('capture-control',body)
        with self.lock:
            if token is not None:self.require(token)
            self._channel={'holding':action!='resume','generation':result['capture_generation'],
                'position_rad':result.get('capture_hold',{}).get('position_rad',result['last_target_rad'])}
        return result

    def _wait_capture_phase(self, phase, token, timeout=8, message=None):
        generation=self.channel()['generation']
        def confirmed():
            session=self.target.get(self.sid)
            if session['state']!='ACTIVE':
                reason=session.get('reason')
                raise ValueError('整机跟随会话已结束'+('：'+reason if reason else ''))
            ack=session.get('last_ack',{})
            return ack.get('phase')==phase and ack.get('capture_generation')==generation
        return self.wait(confirmed,token,timeout,message=message)

    def _restore_environment(self,token):
        """2026-10-29 用户要求:启用已存起点时自动恢复采集初始环境——先升降
        后头部(整机端按序执行并到位校验),机械臂轨迹在其后。旧起点无记录则
        跳过;能力不支持按skipped放行,运动失败则中止本轮。"""
        pose=self.round_pose or {}
        lift=pose.get('lift_position_m');head=pose.get('head')
        body={'confirm':True}
        if isinstance(lift,(int,float)):body['lift']={'position_m':float(lift)}
        if isinstance(head,dict) and (head.get('pitch_deg') is not None or head.get('yaw_deg') is not None):
            body['head']={k:head[k] for k in ('pitch_deg','yaw_deg') if head.get(k) is not None}
        if len(body)<=1:return
        self.require(token)
        self.target.call('body-restore',body,timeout=150)

    def prepare(self,token):
        self.say('setup' if self.setting_pose else 'prepare',token)
        self.require(token)
        target=self.target_factory(self.p,self.config['target_device_id'])
        with self.lock:
            self.require(token)
            self.target=target
        robot=target.driver_state();self.require(token)
        self._select_angle_source(robot)
        if direct_enabled(self.p):
            if self.p.config.get('allow_hardware_execution') is not True:
                raise ValueError('原厂有线直连真机执行尚未启用')
            self.p.ros_transport.ensure_wired(self.config['target_device_id'],commands=True)
            if not robot.get('stream_protocol'):
                raise ValueError('原厂位置接口或控制权未就绪，请先完成有线直连检查')
            target.prepare_cameras(self.config['cameras'])
            self.require(token)
            robot=target.driver_state()
        self.release_zombie_motors(token)
        self.scope_spec(robot)
        if not robot.get('valid'):raise ValueError('整机反馈未就绪，不能准备跟随')
        if not self.setting_pose:
            traj=(self.round_pose or {}).get('return_trajectory')
            if self.config.get('single_side') and traj:self._check_stationary_replay(traj)
            # 2026-10-29 用户要求:启用已存起点先自动恢复初始环境(升降→头部,
            # 整机端body-restore执行,能力不支持自动跳过),再校验与机械臂回位。
            self._restore_environment(token)
            robot=target.driver_state()
            capture_pose.validate(self.round_pose,self.leader,self.config['target_device_id'],robot)
            if (direct_enabled(self.p) and self.config.get('single_side')
                    and traj and len(traj.get('left') or [])>=2 and len(traj.get('right') or [])>=2):
                robot=self._approach_work_independently(token,target,traj,robot)
        if self.setting_pose:
            # 2026-10-27 用户要求：进入跟随调姿前示教臂先回到记录零位并保持，
            # 整机从零位附近开始跟随，避免直接跟随任意姿态窜入错误位置。
            self.home_leader_to_zero(token)
        robot_home=None
        with self.lock:
            self.require(token)
            self.leader.capture_hold.hold()
        self.wait(lambda:self.leader.capture_hold.public()['state']=='HELD',token)
        self.p.start_follow_job({**self.scope_spec(robot),'target_device_id':self.config['target_device_id'],'mode':'hardware','source':'leader','task':self.config['task'],
            'continuous':True,'purpose':'record','speed_mode':'source',
            'transport':'wired' if direct_enabled(self.p) else 'ros2','velocity_mode':'adaptive','ttl_ms':1000,
            'fps':5,'cameras':self.config['cameras'],'record':False,'confirm':True,'start_mode':'absolute','handheld_capture':True},token)
        message=('有线跟随启动超时：未确认本地 ROS 发布，请检查原厂位置订阅和双臂反馈'
                 if True else '跟随会话已启动但15秒内未收到整机确认，请检查 ROS2 链路和整机端服务')
        self.wait(lambda:self.sid and (self.p.db.get('job',self.job_id) or {}).get('ack_seq',0)>0,token,15,message=message)
        if self.setting_pose:
            if self.config.get('single_side'):
                # 单条示教：双臂保持受力，整机解除整体保持，由逐侧拼装接管目标
                mapped_now=self._preview()['position_rad']
                robot=target.driver_state()
                if not robot.get('valid'):raise ValueError('整机反馈未就绪，无法开始调姿')
                current=capture_pose.validate_robot_pose(robot['position_rad'],robot)
                for side,lo in (('left',0),('right',7)):
                    if side not in capture_sides(self.config):mapped_now[lo:lo+7]=current[lo:lo+7]
                with self.lock:
                    self._side_parked={'left':mapped_now[:7],'right':mapped_now[7:]}
                self._resume_and_wait(token)
                if self._native_source:
                    robot=target.driver_state()
                    if not robot.get('valid'):raise ValueError('整机反馈未就绪，无法记录轨迹起点')
                    q=capture_pose.validate_robot_pose(robot['position_rad'],robot)
                    if max(abs(q[i]) for i in range(14) if i not in (6,13))<=.08:robot_home=q
                with self.leader.lock:
                    initial={side:self._raw_waypoint(side) for side in capture_sides(self.config)}
                # 2026-10-29 定稿:调姿期间即录轨迹——卸力侧从HOME拖到作业姿态
                # 的动作被自动记录,长按保存时随作业姿态一起落库。
                # 先切入 ADJUSTING 再异步播报语音，避免播报期间按末端切换键被 PREPARING 拦截。
                with self.lock:
                    self.require(token);self.state='ADJUSTING'
                    self._traj={'left':[],'right':[],'started':time.monotonic(),'robot_home_rad':robot_home}
                    for side,point in initial.items():
                        if point is not None:self._traj[side].append(point)
                self._traj_thread=threading.Thread(target=self._trajectory_sampler,daemon=True,name='capture-traj-sampler')
                self._traj_thread.start()
                self._say_async('single_mode',lambda:self.current(token) and self.state=='ADJUSTING')
            else:
                self.resume_following(token)
                self.say('adjusting',token)
                with self.lock:self.require(token);self.state='ADJUSTING'
        else:
            self.return_to_start(token)

    def replay_return(self,token,traj,forward=False):
        """沿演示轨迹回放(2026-10-29 修复接入端):目标端决定方向——默认安全端
        (倒序到达),forward=True起点端(原序到达);从离当前最近的路径点接入,
        不造访另一端,已在目标端则不回放。示教臂电机走waypoint，整机实时跟随。"""
        robot = self.target.driver_state()
        capture_pose.validate(self.round_pose,self.leader,self.config['target_device_id'],robot)
        self._validate_native_mirror_limits(self.round_pose, robot.get('joint_limits'))
        if self._stationary_trajectory(traj):
            if not forward:raise ValueError('已存轨迹只记录了静止作业姿态，缺少回 HOME 路径')
            self._check_stationary_replay(traj)
            self.control('hold',token)
            self._wait_capture_phase('aligning',token,message='整机保持确认超时')
            self._refresh_parked()
            with self.lock:
                self.require(token);self.work_pose_ready=True;self.state='HOLDING'
            self._say_async('at_start',lambda:self.current(token) and self.state=='HOLDING')
            return
        paths,periods=self._replay_paths(traj,'work' if forward else 'home')
        with self.lock:
            self.require(token)
            if paths:self.state='GOING_SAFE' if forward else 'RETURNING'
            self._replay=True
            self.work_pose_ready=False
            self._sides_held={side:side not in capture_sides(self.config) for side in ('left','right')}
        # 启用已存姿态时，双方已先各自沿轨迹到位。这里没有剩余路程就不再播
        # 「即将前往」，否则人已经到了才听到这句。
        if paths:self.say('going_safe' if forward else 'returning',token)
        wired=direct_enabled(self.p)
        if wired:
            session=self.control('resume',token,replay='work' if forward else 'home')
            held=set(session['spec']['held_joint_names'])
            wrist_axes=[6 if side=='left' else 13 for side in capture_sides(self.config)
                        if side+'_joint_7' not in held]
        if paths:
            with self.leader.lock:
                self.require(token)
                self.leader.capture_hold.return_to_waypoints(paths,period=1./TRAJ_HZ,periods=periods)
        if not wired:self.control('resume',token)
        try:
            self.wait(self.hold_settled,token,300,
                message='示教臂沿轨迹返回确认超时')
            if forward:
                # 2026-12-10 现场：整机侧改逐轴容差后，“运动中路过容差窗口”也可能
                # 命中——再要求整机静止 0.4s（漂移≤0.01rad），宽容差才不会把运动
                # 中途误判成到位（否则会带着 0.2~0.4rad 残差直接开录）。
                settle={'q':None,'since':None}
                def reached():
                    if not self._work_pose_reached():
                        settle.update(q=None,since=None);return False
                    robot=self.target.driver_state()
                    if not robot.get('valid'):
                        settle.update(q=None,since=None);return False
                    goal=self.round_pose['position_rad']
                    if wired and wrist_axes and not all(abs(robot['position_rad'][i]-goal[i])<=.05 for i in wrist_axes):
                        settle.update(q=None,since=None);return False
                    now=time.monotonic();q=list(robot['position_rad'])
                    if settle['q'] is None or max(abs(a-b) for a,b in zip(q,settle['q']))>WORK_POSE_SETTLE_DRIFT:
                        settle.update(q=q,since=now);return False
                    return now-settle['since']>=WORK_POSE_SETTLE_S
                self.wait(reached,token,45 if wired else 30,message='双方实际反馈尚未回到作业姿态')
        except ValueError as exc:
            if '已结束' in str(exc):raise
            # 兜底路径必须自身可靠：这一支的目标是“本轮不中断”，
            # 不能再因为保持对象缺方法而抛成 FAULT。
            cancel=getattr(self.leader.capture_hold,'cancel_return',None)
            if cancel:
                with self.leader.lock:cancel(clear_error=True)
            detail=str(exc)[:120]
            if '尚未回到作业姿态' in detail:detail+='：'+self._work_pose_gap()
            with self.lock:self.error='轨迹返回未完成（'+detail+'）：已就地保持，请手动搬回；本轮不中断'
        else:
            self.work_pose_ready=forward
        self.control('hold',token)
        self._wait_capture_phase('aligning',token,30,message='整机保持确认超时')
        self._refresh_parked()
        with self.lock:
            self._replay=False
            self.require(token);self.state='HOLDING'
        if self.work_pose_ready:self._say_async('at_start',lambda:self.current(token) and self.state=='HOLDING')

    def forward_to_safe(self,token):
        """2026-10-28 用户需求：沿已录轨迹原序把双臂从安全位送到起点位置
        （整机跟随），到位受力保持——省去每段开始前手动拖双臂。"""
        traj=(self.round_pose or {}).get('return_trajectory') if self.config.get('single_side') else None
        if not traj or not (len(traj.get('left') or [])>=2 or len(traj.get('right') or [])>=2):
            raise ValueError('当前没有可用的轨迹，无法前往作业姿态')
        self.replay_return(token,traj,forward=True)

    def return_to_start(self,token):
        self.work_pose_ready=False
        # 2026-10-29 用户:启用本轮/每段结束应回到作业姿态(开录起点,轨迹末帧),
        # 不是回HOME——HOME仅用于卸力前回位与"整机回HOME"。
        traj=(self.round_pose or {}).get('return_trajectory') if self.config.get('single_side') else None
        if traj and (len(traj.get('left') or [])>=2 or len(traj.get('right') or [])>=2):
            return self.replay_return(token,traj,forward=True)
        if direct_enabled(self.p):
            raise ValueError('有线直连缺少已录作业轨迹，请重新跟随调姿并保存')
        capture_pose.validate(self.round_pose,self.leader,self.config['target_device_id'],self.target.driver_state())
        with self.lock:self.require(token);self.state='RETURNING'
        self.say('going_safe',token)
        with self.lock:
            self.require(token)
            self.leader.capture_hold.return_to(self.round_pose)
        self.control('return',token)
        try:
            self.wait(self.hold_settled,token,300,message='示教臂回HOME确认超时')
            def returned():
                s=self.target.get(self.sid)
                if s['state']!='ACTIVE':raise ValueError('返回起始姿态时跟随会话已结束')
                return not s.get('capture_return') and s.get('capture_hold') and max(abs(a-b) for a,b in zip(s['capture_hold']['position_rad'],self.round_pose['position_rad']))<1e-6
            self.wait(returned,token,60,message='整机返回起点确认超时')
            self.wait(self._work_pose_reached,token,30,message='双方实际反馈尚未回到作业姿态')
        except ValueError as exc:
            if '已结束' in str(exc):raise
            with self.leader.lock:self.leader.capture_hold.cancel_return(clear_error=True)
            detail=str(exc)[:120]
            if '尚未回到作业姿态' in detail:detail+='：'+self._work_pose_gap()
            with self.lock:self.error='返回起点未完成（'+detail+'）：示教臂已就地保持，请手动搬到起点附近后继续；本轮不中断'
        else:
            self.work_pose_ready=True
        self._refresh_parked()
        with self.lock:self.require(token);self.state='HOLDING'
        if self.work_pose_ready:self._say_async('at_start',lambda:self.current(token) and self.state=='HOLDING')

    def return_work(self,token):
        self.ensure_both_held(token)
        self.control('hold',token)
        self.return_to_start(token)

    def release_zombie_motors(self,token):
        """上一轮故障或服务重启后，电机可能仍使能但不归保持会话所有（"僵尸使能"）。
        健康全使能侧直接无掉电接管到保持通道，避免先卸力砸臂；仅故障/半使能侧才失能。"""
        owns=getattr(self.leader.capture_hold,'owns',lambda side:False)
        samples=getattr(self.leader,'samples',{}) or {}
        def zombie(side):
            arm=getattr(self.leader,'arms',{}).get(side,{})
            if not arm.get('connected') or owns(side):
                return False
            for i in range(1,7):
                st=samples.get(f'{side}_joint_{i}',{}).get('status')
                if isinstance(st,(int,float)) and st!=0:
                    return True
            return False
        sides=[s for s in ('left','right') if zombie(s)]
        if not sides:return
        adopt_enabled=getattr(self.leader.capture_hold,'adopt_enabled',None)
        remaining=[s for s in sides if not (callable(adopt_enabled) and adopt_enabled(s))]
        if not remaining:return
        self.say('support',token)
        self.leader.release(None if len(remaining)==2 else remaining[0])
        self.wait(lambda:all(samples.get(f'{side}_joint_{i}',{}).get('status',0)==0 for side in remaining for i in range(1,7)),
            token,5,message='示教臂失能确认超时：请托住后重试')

    def _approach_work_independently(self,token,target,traj,robot):
        """示教臂与整机各自从最近的已录点走向作业姿态，整机不跟随示教臂。"""
        from .work_trajectory import (mapped_trajectory, nearest_work_trajectory,
                                      playback_trajectory, WORK_APPROACH_VELOCITY)
        self.require(token)
        self.say('going_safe',token)
        paths,periods=self._replay_paths(traj,'work')
        with self.lock:
            self.require(token)
            self.leader.capture_hold.hold()
        self.wait(lambda:self.leader.capture_hold.public()['state']=='HELD',token,
                  message='示教臂保持确认超时')
        if paths:
            with self.leader.lock:
                self.require(token)
                self.leader.capture_hold.return_to_waypoints(paths,period=1./TRAJ_HZ,periods=periods)
        native=(robot.get('contract') or {}).get('coordinate_space')=='vendor_joint'
        recorded=mapped_trajectory(traj,self.leader.calibration.active or {},self.leader.mapping,
                                   robot['position_rad'],robot.get('joint_limits'),native=native)
        sides=playback_trajectory(nearest_work_trajectory(
            recorded,robot['position_rad'],WORK_APPROACH_VELOCITY,match_recorded_pace=False))
        rid='ret-'+uuid.uuid4().hex[:12]
        with self.lock:
            self.require(token)
            self.park_id=rid
        try:
            result=target.return_safe(sides,rid,velocity=WORK_APPROACH_VELOCITY)
            if result.get('accepted') is not True:
                raise ValueError('整机沿轨迹前往作业姿态未确认，请检查后重试')
        finally:
            with self.lock:
                if self.park_id==rid:self.park_id=None
        self.wait(self.hold_settled,token,300,message='示教臂沿轨迹前往作业姿态超时')
        robot=target.driver_state()
        if not robot.get('valid'):
            raise ValueError('整机前往作业姿态后反馈未就绪')
        return robot

    def _safe_home_teaching_paths(self, trajectory, robot):
        """已有安全回 HOME 路径的六轴途经点，节拍按准备速度，不从远处直接跳到录制点。"""
        sides = self._mapped_trajectory_sides(trajectory, robot, PREPARATION_VELOCITY)
        if not sides:
            return {}, {}
        paths, periods = {}, {}
        for side, lane in sides.items():
            points = [row[:6] for row in lane['positions']]
            if len(points) < 2:
                continue
            paths[side] = points
            periods[side] = max(lane['times'][1] - lane['times'][0], .02)
        return paths, periods

    def _match_teaching_to_robot(self, token, robot):
        """示教臂按准备速度对齐到整机当前六轴，机器人先不动。对齐后才能一起回放。"""
        from .follow_driver import vector
        from .follow_execution import REPLAY_ENTRY_GAPS
        robot_q = vector(robot['position_rad'])
        paths, periods = {}, {}
        for side, base in (('left', 0), ('right', 7)):
            current = self._raw_waypoint(side)
            if current is None:
                raise ValueError('示教臂反馈陈旧，不能接入轨迹')
            goal = [float(robot_q[base + i]) for i in range(6)]
            if all(abs(a - b) <= REPLAY_ENTRY_GAPS[base + i] for i, (a, b) in enumerate(zip(current, goal))):
                continue
            if max(abs(a - b) for a, b in zip(current, goal)) > math.pi:
                raise ValueError(side+'：与整机姿态相差超过180°，请先手动靠近')
            paths[side] = [current, goal]
            periods[side] = max(max(abs(a - b) for a, b in zip(current, goal)) / PREPARATION_VELOCITY, .02)
        if not paths:
            return
        with self.lock:
            self.require(token)
            self.leader.capture_hold.hold()
        self.wait(self.hold_settled, token, 15, message='示教臂保持确认超时')
        with self.lock:
            self.require(token)
            self.leader.capture_hold.return_to_waypoints(paths, periods=periods)
        self.wait(self.hold_settled, token, 300, message='示教臂与整机对齐超时')

    def _align_pair_at_home_if_needed(self,token,target,traj,robot,until_home=False):
        """方案1：当示教臂与整机当前脱节时，先各自沿安全路径回到HOME(0°)汇合，再联动前往作业姿态。

        until_home：回 HOME 卸力时即使两侧已经对齐、但不在 HOME，也要走完这段汇合。
        """
        from .follow_driver import vector
        from .follow_execution import REPLAY_ENTRY_GAPS

        def aligned(leader_pos,robot_pos):
            return all(abs(leader_pos[i]-robot_pos[i])<=REPLAY_ENTRY_GAPS[i]
                       for i in range(14) if i not in (6,13))

        leader_q=self._preview()['position_rad']
        robot_q=vector(robot['position_rad'])
        if aligned(leader_q,robot_q) and not until_home:
            return robot
        if max(abs(leader_q[i]) for i in range(14) if i not in (6,13))>.08:
            self.home_leader_to_zero(token)
        else:
            with self.lock:
                self.require(token)
                self.leader.capture_hold.hold()
            self.wait(lambda:self.leader.capture_hold.public()['state']=='HELD',token)
        leader_q=self._preview()['position_rad']
        robot=target.driver_state()
        if not robot.get('valid'):
            raise ValueError('整机反馈未就绪，不能准备跟随')
        if aligned(leader_q,vector(robot['position_rad'])) and not until_home:
            return robot
        sides=self._mapped_trajectory_sides(traj,robot,PREPARATION_VELOCITY)
        if sides is not None:
            rid='ret-'+uuid.uuid4().hex[:12]
            with self.lock:
                self.require(token)
                self.park_id=rid
            try:
                result=target.call(
                    'robot-return-safe',
                    {'confirm':True,'sides':sides,'velocity':PREPARATION_VELOCITY,'request_id':rid},
                    timeout=max(sides[s]['times'][-1] for s in ('left','right'))+50,
                )
                if result.get('accepted') is not True:
                    raise ValueError('整机自动回HOME结果未确认，请检查后重试')
            finally:
                with self.lock:
                    if self.park_id==rid:self.park_id=None
            self.require(token)
            robot=target.driver_state()
            if not robot.get('valid'):
                raise ValueError('整机回HOME后反馈未就绪，不能准备跟随')
        return robot

    def home_leader_to_zero(self,token):
        """示教J1–J6低速回到记录零位并保持；完成后无缝交给采集保持。"""
        home=getattr(self.leader,'home',None)
        if home is None:raise ValueError('示教端不支持回零')
        if home.active:raise ValueError('示教臂回零进行中，请等待完成')
        for side in ('left','right'):
            arm=self.leader.arms.get(side,{})
            if not arm.get('connected') or not arm.get('confirmed'):
                raise ValueError(side+'示教臂未连接，请先在网页连接示教臂再进入跟随调姿')
        hold=self.leader.capture_hold
        if hold.active:
            if hold.public().get('error'):
                raise ValueError('示教臂保持故障，请托住后检查：'+hold.public()['error'])
            held=hold.holding_sides() if hasattr(hold,'holding_sides') else set()
            if set(held)!={'left','right'}:
                if getattr(hold,'gravity_available',False):
                    # 2026-12-10 用户现场：零重力或单侧未保持时点击重新调姿，不得先
                    # supported_release 卸力（抬起的示教臂会直接砸下）。原地无掉电切入
                    # HELD，再由 Homing 接管保持通道就近慢慢走到零位。
                    hold.hold()
                    def all_held():
                        state=hold.public()
                        if state.get('error'):raise ValueError('示教臂保持故障，请托住后检查：'+state['error'])
                        return state['state']=='HELD'
                    self.wait(all_held,token,10,message='示教臂保持确认超时：请托住后重试')
                else:
                    self.say('support',token)
                    hold.supported_release()
                    self.wait(lambda:hold.public()['state']=='RELEASED',token,10)
        preview=home.preview('both',native_zero=True) if self._native_source else home.preview('both')
        if not preview['available']:
            causes=[]
            for blocker in preview['blockers']:
                cause=blocker.split('：',1)[1] if '：' in blocker else blocker
                if cause not in causes:causes.append(cause)
            raise ValueError('示教臂回零条件未满足：'+'；'.join(causes))
        spec={k:preview[k] for k in ('side','speed_deg_s','profile_version','device_ids')}|{'confirm':True,'supported':True,'after_return':'hold'}
        home.start(spec)
        def homed():
            state=home.public()
            if state['state'] in ('FAILED','CANCELLED','INTERRUPTED'):
                raise ValueError('示教臂回零未完成：'+str(state.get('message') or state['state']))
            return state['state']=='SUCCEEDED'
        self.wait(homed,token,300)
        self.wait(lambda:self.leader.capture_hold.public()['state']=='HELD',token,10)

    def _resume_and_wait(self,token):
        result=self.control('resume',token)
        alignment=(result or {}).get('capture_initial_alignment')
        timeout=alignment['timeout_s']+2. if alignment else 8.
        self._wait_capture_phase('following',token,timeout,message='整机跟随确认超时：请稍候重试')

    def resume_following(self,token):
        align_first=self.setting_pose and self.state=='PREPARING'
        if align_first:self._resume_and_wait(token)
        use_gravity=self._use_gravity()
        if not use_gravity:
            self.say('support',token)
        with self.lock:
            self.require(token)
            if use_gravity:self.leader.capture_hold.gravity_comp()
            else:self.leader.capture_hold.release()
        target_state='GRAVITY_COMPENSATION' if use_gravity else 'RELEASED'
        self.wait(lambda:self.leader.capture_hold.public()['state']==target_state,token)
        if not align_first:self._resume_and_wait(token)

    def ensure_both_held(self, token):
        self.require(token)
        # Anchor the local motors directly from their feedback, even if the
        # mapped frame or the remote capture channel has not caught up yet.
        self.leader.capture_hold.hold()
        self.wait(self.hold_settled, token, 10,
                  message='示教臂保持确认超时：请托住后重试')

    def _start_scoped_gravity(self, token):
        hold = self.leader.capture_hold
        sides = capture_sides(self.config)
        with self.lock:
            self.require(token)
            hold.gravity_comp(sides)

        def ready():
            state = hold.public()
            if state.get('error'):
                raise ValueError(state['error'])
            phases = state['sides']
            return all(phases.get(side) == 'GRAVITY_COMPENSATION' for side in sides)

        self.wait(ready, token, 10, message='示教臂零重力切换确认超时，请托住后重试')
        with self.lock:
            self.require(token)
            self._sides_held = {side:side not in sides for side in ('left','right')}

    def record_start(self,token):
        # 2026-11-04 现场修正:未回到作业姿态时开录(物理开始键绕过前端置灰)
        # 只软拒绝——置错误提示+语音、保持HOLDING待"回作业姿态",不再走通用
        # 异常分支fault()把整轮杀死(与"本轮不中断"承诺一致)。
        with self.lock:
            self.require(token);self.error=None
            blocked=self.round_pose is not None and not self.work_pose_ready
            if blocked:
                self.error='尚未回到固定作业姿态：请先点击回作业姿态（本轮不中断）'
                self.state='HOLDING'
        if blocked:
            self._say_async('failed')
            return
        if self.config.get('single_side'):
            if self._use_gravity():
                self._start_scoped_gravity(token)
            if self.channel()['holding']:
                # Wait for the current generation before opening the recorder.
                self._resume_and_wait(token)
        elif self.channel()['holding']:self.resume_following(token)
        event=uuid.uuid4().hex
        s=self.call('recording',{'action':'start','task':self.config['task'],'cameras':self.config['cameras'],'fps':5,'event_id':event})
        with self.lock:self.require(token);self.last_segment=s['recording'];self.state='RECORDING'
        def recorder_ready():
            if self.state=='STOPPING':raise ValueError('本段已请求结束')
            return self.target.call('jobs/'+self.last_segment['dataset_id']).get('recording_ready')
        message=('本地录制未收到全部原厂相机画面，请检查有线 ROS 图像话题' if True
                 else '整机录制启动超时：请检查整机摄像头与服务后重试')
        self.wait(recorder_ready,token,15,message=message)
        self._announce('ready',lambda:self.current(token) and self.state=='RECORDING')

    def record_stop(self,token):
        # 2026-10-30 用户定稿:录制的数据绝不报废——会话交互(保持/停录指令)
        # 失败时仍继续等待封存,段照常落库交训练。
        try:
            if self.config.get('single_side'):self.ensure_both_held(token)
            self.control('hold',token)
            event=uuid.uuid4().hex
            s=self.call('recording',{'action':'stop','event_id':event})
        except ValueError as exc:
            with self.lock:self.error='结束片段时整机已断开（数据仍会保存）：'+str(exc)[:120]
            self.wait(lambda:self.state=='HOLDING' or not self.current(token),0.1)  # 会话死时录制器由会话收尾封存
            self.say('saved',token)
            with self.lock:self.require(token);self.state='HOLDING'
            return
        did=s['sealing']['dataset_id']
        self.wait(lambda:self.target.get(self.sid).get('last_ack',{}).get('phase')=='aligning',token,
            message='整机保持确认超时：请稍候重试')
        self.leader.capture_hold.hold()  # ensure_both_held已使双臂在保持，此处幂等
        self.wait(lambda:self.leader.capture_hold.public()['state']=='HELD',token)
        self.say('holding',token);self.state='SEALING'
        def sealed():
            j=self.target.call('jobs/'+did)
            if j['state'] in TERMINAL:
                if j['state']!='SUCCEEDED':raise ValueError(j.get('error') or '保存片段失败')
                return j
        self.wait(sealed,token,120)
        manifest=self.target.call('datasets/'+did)
        self.last_segment={**s['sealing'],'phase':'sealed','category':manifest['category']};self.count+=1
        self.segments.append({**self.last_segment,'samples':manifest.get('samples'), 'ended_at':manifest.get('ended_at'), 'number':self.count})
        self.say('saved',token)
        self.return_to_start(token)

    def work(self):
        while not self.shutdown.is_set() and not self.p.closing.is_set():
            try:action,token=self.commands.get(timeout=.1)
            except queue.Empty:continue
            with self.lock:
                # A cancelled test can still be queued. Retire its reserved slot
                # even if cancellation won before the worker read the command.
                if not self.current(token) and action!='linked_test':continue
                self.worker_busy=True
            try:{'prepare':self.prepare,'start':self.record_start,'stop':self.record_stop,'save_following':self.save_following_pose,'traj_forward':self.forward_to_safe,'return_work':self.return_work,'linked_test':self._run_linked_test}[action](token)
            except Exception as exc:
                # 2026-10-29 现场修正:保存作业姿态被拒(未静止/反馈抖动)只回到
                # 调姿中提示重试,不杀整轮——此前一次拒绝即FAULT,重按保存无效。
                if action=='save_following' and isinstance(exc,ValueError) and self.current(token):
                    with self.lock:
                        self.error='保存未生效（扶稳后重按记录键即可重试）：'+str(exc)[:150]
                        self.state='ADJUSTING'
                    if self.config.get('single_side') and self._traj is not None and (self._traj_thread is None or not self._traj_thread.is_alive()):
                        self._traj_thread=threading.Thread(target=self._trajectory_sampler,daemon=True,name='capture-traj-sampler')
                        self._traj_thread.start()
                    self._say_async('failed')
                elif self.current(token) and not (action=='start' and self.state=='STOPPING'):self.fault(str(exc),'failed')
            finally:self.worker_busy=False

    def _stop_robot_preparation(self,target,rid):
        try:
            result=target.call('robot-park-stop',{'request_id':rid},timeout=22)
            if not (result.get('stopped') is True or result.get('already_finished') is True):
                raise ValueError('远端未确认停止')
            with self.lock:
                if self.park_id==rid:self.park_id=None
        except Exception as exc:
            with self.lock:self.error='整机准备运动停止未确认：'+str(exc)[:200]

    def end_session(self):
        """2026-10-29 拆分:结束会话——纯软件动作,任何时候一键生效。停止跟随
        会话与进行中的自动步骤,示教臂就地受力保持,不卸力、不归位;整机回零与
        卸力是独立显式动作。录制中结束则当前段不保存。"""
        with self.lock:
            if self.linked_test is not None:
                self.enabled=False
                self.base_motion.stop()
                if self.job_id in self.p.stops:self.p.stops[self.job_id].set()
                self.leader.capture_hold.cancel_return()
                if self.linked_test.get('home_release') and self.home_release_result != 'completed':
                    self.leader.capture_hold.cancel_release()
                    self.home_release_result = 'stopped'
                return self.status()
            if not self.enabled and not self.job_id and not self.park_id:
                self.base_motion.stop()
                self.state='DISABLED';return self.status()
            self.enabled=False;self.state='DISABLED';self._traj=None
            if self.job_id and self.job_id in self.p.stops:self.p.stops[self.job_id].set()
            self.base_motion.stop()
            old_home=self.leader.home.public().get('id') if getattr(self.leader,'home',None) and self.leader.home.active else None
            old_park=self.park_id;old_target=self.target
        self.voice.interrupt()
        cancel=getattr(self.leader.capture_hold,'cancel_return',None)
        if cancel:cancel()
        def tail():
            try:
                if old_home:self.leader.home.stop(old_home)
            except Exception:pass
            if old_park and old_target:
                self._stop_robot_preparation(old_target,old_park)
        self.cleanup_thread=threading.Thread(target=tail,daemon=True,name='capture-end-session');self.cleanup_thread.start()
        self._say_async('stopped')
        return self.status()

    def disable(self,body:dict):
        """2026-10-29 拆分重写:卸力=显式独立动作。托住确认后:若已录轨迹且
        双臂不在安全位,先沿轨迹倒序回安全位(仅示教臂),到位保持后左右依次
        慢速卸力(锚定当前位置、力矩约2秒渐降);无轨迹/已在安全位则就地依次
        卸力。不再与结束会话捆绑。"""
        if body.get('supported') is not True:raise ValueError('请先托住示教臂，再确认卸力')
        hold=self.leader.capture_hold
        with self.lock:
            if self.enabled or self.linked_test or self.park_id:raise ValueError('请先结束会话和回位，再卸力')
            if self.unpower_busy:raise ValueError('卸力正在进行中，请稍候')
            if not hold.active:
                self.state='DISABLED'
                return self.status()
            self.unpower_busy=True
            self.unpower_error=None
        def run():
            disconnected=[]
            try:
                # Never require a dual-arm return to recover a partial hold.
                # Dead USB leases may be retired only after support confirmation.
                discard=getattr(hold,'discard_disconnected',None)
                disconnected=discard() if discard else []
                if hold.error or any(a.get('phase') in ('FAULT','RETURNING','GRAVITY_PENDING','GRAVITY_ENTERING','GRAVITY_COMPENSATION') for a in hold.arms.values()):
                    with self.leader.lock:hold.cancel_return(clear_error=True)
                pub=hold.public()
                if hold.active and pub['state']!='HELD':
                    deadline=time.monotonic()+15
                    while time.monotonic()<deadline:
                        pub=hold.public()
                        if pub['state']=='HELD':break
                        if hold.error:raise ValueError(hold.error)
                        time.sleep(.05)
                    else:raise ValueError('示教臂未在保持状态，请稍后再卸力')
                pose = self.start_pose or self.p.db.get('leader','capture-start-pose') or {}
                if (active_side(self.config.get('active_side')) == 'both' and self._native_mirror_side(self.round_pose)
                        and self.round_pose.get('id') == pose.get('id')):
                    pose = self.round_pose
                traj = pose.get('return_trajectory') if self.config.get('single_side') else None
                if set(hold.arms)=={'left','right'} and traj and len(traj.get('left') or [])>=2 and len(traj.get('right') or [])>=2:
                    paths,periods=self._replay_paths(traj,'home')  # 就近接入,已在HOME则自动跳过
                    if paths:
                        self._say_async('returning')
                        hold.return_to_waypoints(paths,period=1./TRAJ_HZ,periods=periods)
                        deadline=time.monotonic()+300
                        while time.monotonic()<deadline:
                            pub=hold.public()
                            if pub['state']=='HELD':break
                            if hold.error:raise ValueError(hold.error)
                            time.sleep(.1)
                        else:raise ValueError('回HOME未完成，请手动搬回HOME后再卸力')
                self._release_held_arms()
                with self.lock:
                    self.state='DISABLED'
                    if disconnected:self.unpower_error='已清理断开的USB连接：'+','.join(disconnected)+'；未确认电机卸力，请保持支撑，重新连接后检查反馈'
            except Exception as exc:
                warning=('；断开的USB侧未确认电机卸力：'+','.join(disconnected)) if disconnected else ''
                with self.lock:self.unpower_error=str(exc)[:200]+warning
                self._say_async('failed')
            finally:
                self.unpower_busy=False
        threading.Thread(target=run,daemon=True,name='capture-unpower').start()
        return self.status()

    def _release_held_arms(self, *, token=None, check=None):
        hold = self.leader.capture_hold
        if not hold.arms:
            return
        self._say_async('support')
        for side in ('left','right'):
            if side not in hold.arms:
                continue
            # Standalone recovery may clear a fault and retry. Linked release
            # stops instead if the operator cancels or loses HOME feedback.
            for attempt in range(1 if token is not None else 2):
                with self.lock:
                    if token is not None:self.require(token)
                    if check:check()
                    hold.release_slow(side)
                deadline = time.monotonic()+8
                while time.monotonic() < deadline:
                    if token is not None:self.require(token)
                    if check:check()
                    if side not in hold.arms:break
                    if hold.error:
                        if token is not None:raise ValueError(hold.error)
                        with self.leader.lock:hold.cancel_return(clear_error=True)
                        break
                    self.shutdown.wait(.1)
                if side not in hold.arms:break
            else:
                raise ValueError(side+'侧卸力确认超时，请托住后重试')

    def robot_park(self,body:dict):
        """Use the recorded safe route; publish its cancellation ID before I/O."""
        if self.enabled:raise ValueError('请先结束会话，再让整机回位')
        if not self.config.get('target_device_id'):raise ValueError('请先在配置中选择整机')
        if body.get('target_device_id',self.config['target_device_id'])!=self.config['target_device_id']:
            raise ValueError('所选整机与本轮配置不一致，请先应用当前整机配置')
        pose=self._with_native_mirror(self.start_pose or self.p.db.get('leader','capture-start-pose'))
        traj=(pose or {}).get('return_trajectory')
        if not traj or not all(len(traj.get(side) or [])>=2 for side in ('left','right')):
            raise ValueError('缺少安全回HOME轨迹，禁止直线回零；请先记录可用的作业轨迹')
        target=self.target or self.target_factory(self.p,self.config['target_device_id'])
        rid='ret-'+uuid.uuid4().hex[:12];submitted=False
        with self.lock:
            if self.enabled or self.worker_busy or self.unpower_busy or self.linked_test:raise ValueError('请先结束会话和当前自动步骤，再让整机回位')
            if self.park_id:raise ValueError('整机回位仍在进行或停止未确认，请先结束会话并确认停止')
            self.target=target;self.park_id=rid
        try:
            robot=target.driver_state()
            if not robot.get('valid'):raise ValueError('整机反馈未就绪，不能沿轨迹返回')
            velocity=float(body.get('velocity',PREPARATION_VELOCITY))
            capture_pose.validate(pose,self.leader,self.config['target_device_id'],robot,require_connected=False)
            self._validate_native_mirror_limits(pose, robot.get('joint_limits'))
            sides=self._mapped_trajectory_sides(traj,robot,velocity)
            if sides is None:return {'accepted':True,'already_parked':True,'mode':'trajectory'}
            with self.lock:
                if self.park_id!=rid:raise ValueError('整机安全回位已取消，未开始运动')
                submitted=True
            result=target.call('robot-return-safe',{'confirm':True,'sides':sides,'velocity':velocity,'request_id':rid},
                timeout=max(sides[side]['times'][-1] for side in ('left','right'))+50)
            if result.get('accepted') is not True:raise ValueError('整机回位结果未确认，请结束会话并确认停止')
            with self.lock:
                if self.park_id==rid:self.park_id=None
            return {**result,'mode':'trajectory','request_id':rid}
        finally:
            if not submitted or direct_enabled(self.p):
                with self.lock:
                    if self.park_id==rid:self.park_id=None

    def _mapped_trajectory_sides(self,traj,robot,velocity=PREPARATION_VELOCITY):
        """Rewind the validated lanes from the nearest recorded point."""
        native=(robot.get('contract') or {}).get('coordinate_space')=='vendor_joint'
        trajectory=mapped_trajectory(traj,self.leader.calibration.active or {},
                                     self.leader.mapping,robot['position_rad'],robot.get('joint_limits'),native=native)
        return playback_trajectory(safe_home_trajectory(trajectory,robot['position_rad'],velocity))

    def close(self):
        self.enabled=False;self.shutdown.set();self.base_motion.disarm();self.voice.interrupt()
        if self.job_id in self.p.stops:self.p.stops[self.job_id].set()
        for t in self.threads:t.join(timeout=2)
        if self.target:self.target.close()


def register(app,p,trainer):
    c=HandheldCapture(p);p.handheld_capture=c
    from fastapi import Depends
    prefix='/api/v1/leader/handheld-capture'
    def route(method,path,fn):getattr(app,method)(prefix+path,dependencies=[Depends(trainer)])(fn)
    base_prefix='/api/v1/leader/base-control'
    app.get(base_prefix,dependencies=[Depends(trainer)])(lambda:c.base_motion.public())
    app.post(base_prefix+'/configure',dependencies=[Depends(trainer)])(c.base_motion.configure)
    app.post(base_prefix+'/enable',dependencies=[Depends(trainer)])(c.base_motion.set_enabled)
    route('get','',lambda:c.status())
    route('get','/button-map',lambda:c.button_map())
    route('post','/button-map',c.configure_buttons)
    route('post','/motion-buttons',c.set_motion_buttons)
    route('get','/button-calibration',lambda:c.get_button_calibration())
    route('post','/button-calibration',c.save_button_calibration)
    route('post','/start-pose',c.save_pose)
    route('post','/configure',c.configure);route('post','/enable',c.enable);route('post','/disable',c.disable)
    def action(body:dict):return c.command(body.get('action'))
    def test():
        if c.enabled:raise ValueError('采集中不能试听其他提示')
        c.voice.say('test');return c.voice.status()
    def abort():return c.end_session()
    route('post','/abort',abort)
    route('post','/end-session',abort)
    route('post','/robot-park',c.robot_park)
    route('post','/linked-home-release',c.linked_home_release)
    route('post','/action',action);route('post','/voice-test',test);route('post','/trajectory-test',c.trajectory_test)
    route('post','/trajectory-test-linked',c.linked_trajectory_test)
