"""Trainer capture coordinator: USB buttons -> one follow lease, many episodes."""
import copy
import json
import math
import queue
import threading
import time
import uuid
from .capture_voice import CaptureVoice
from .core import atomic_json
from .follow_sender import PeerTarget
from .leader.calibration import preview
from .leader.mapping import held_names
from .action_adapter import JOINT_NAMES
from . import capture_pose

TERMINAL=('FAILED','CANCELLED','INTERRUPTED','SUCCEEDED')
# 2026-10-27 v3：单条示教统一手势 + 安全位↔起点位置轨迹（防撞桌）。
# 2026-10-28 用户语义(最终)：轨迹录制开始的姿势=安全位(=调姿保存的姿态)，
# 录制拖动到达并保存的位置=起点位置(作业起点)。只录这一段：
# 去起点位置=原序回放、回安全位=倒序回放，无第二段录制。
TRAJ_HZ=5.;TRAJ_MAX_S=60.;TRAJ_MAX_POINTS=300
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
    def __init__(self,p,voice=None,target_factory=PeerTarget):
        self.p=p;self.leader=p.leader;self.voice=voice or CaptureVoice(p.root);self.target_factory=target_factory
        self.lock=threading.RLock();self.enabled=False;self.state='DISABLED';self.error=None
        self.config=p.db.get('leader','handheld-capture') or {};self.token=None;self.job_id=None;self.sid=None;self.target=None
        self.buttons=ButtonEdges();self.commands=queue.Queue(maxsize=8);self.shutdown=threading.Event();self.threads=[]
        self._channel={'holding':True,'generation':0,'position_rad':[0.]*14};self.last_segment=None;self.count=0
        self._sides_held={'left':True,'right':True};self._side_parked={'left':None,'right':None}
        self.park_id=None
        self.start_pose=p.db.get('leader','capture-start-pose');self.round_pose=None;self.setting_pose=False
        self.worker_busy=False;self.cleanup_thread=None;self.trajectory_test_error=None
        self._traj=None;self._traj_thread=None;self._replay=False
        self._dual={'since':None,'latched':False}
        self.button_calibration=None
        try:
            data=json.loads((p.var/'handheld-button-calibration.json').read_text())
            if all(isinstance(data.get(side),dict) and sorted(data[side])==sorted(BUTTON_DIRECTIONS)
                   and len({data[side][d] for d in BUTTON_DIRECTIONS})==5
                   and all(type(data[side][d]) is int and 0<=data[side][d]<5 for d in BUTTON_DIRECTIONS)
                   for side in ('left','right')):self.button_calibration=data
        except (OSError,ValueError):pass

    def channel(self):
        with self.lock:
            value=copy.deepcopy(self._channel)
            if self.config.get('single_side'):
                value['single_side']=True
                value['sides_held']=dict(self._sides_held)
                value['side_parked']={k:v for k,v in self._side_parked.items() if v is not None}
                if self._replay:value['replay']=True
            return value

    def _refresh_channel(self,**fields):
        with self.lock:self._channel={**self._channel,**fields}

    def toggle_side(self,side):
        """单条示教：切换一侧卸力/保持，并把该侧锚定到当前姿态。"""
        if side not in ('left','right'):raise ValueError('请指定左臂或右臂')
        with self.lock:
            if not self.enabled or self.state not in ('ADJUSTING','TRAJ_GUIDE','HOLDING','RECORDING'):raise ValueError('当前状态不支持切换（'+str(self.state)+'）')
        hold=self.leader.capture_hold;releasing=hold.owns(side)
        if releasing and self.channel().get('holding'):
            self.control('resume')  # 整机解除整体保持后由逐侧拼装接管
        mapped=preview(self.leader.state(),self.leader.mapping)
        with self.leader.lock:
            if releasing:
                with self.lock:self._sides_held[side]=False
                hold.release_side(side)
                self._say_async('side_free')
            else:
                parked=mapped['position_rad'][:7] if side=='left' else mapped['position_rad'][7:]
                with self.lock:self._sides_held[side]=True;self._side_parked[side]=parked
                hold.hold_side(side)
                self._say_async('side_locked')
        return self.status()

    def save_key_press(self):
        """2026-10-28 简化方案：保存键在轨迹引导=完成轨迹（未录样本=跳过），
        其余状态保持原语义（调姿中保存起点）。"""
        if self.state=='TRAJ_GUIDE':return self.finish_trajectory()
        return self.save_pose({})

    def dual_action(self):
        """双键同按0.5s=“下一步”，按当前状态分派。"""
        with self.lock:state=self.state
        if state=='ADJUSTING' and self.setting_pose:
            self.save_pose({})
        elif state=='TRAJ_GUIDE':
            raise ValueError('轨迹引导中请长按保存键完成轨迹（直接长按保存=跳过）')
        elif state=='HOLDING':
            self.command('start')
        elif state=='RECORDING':
            self.command('stop')
        else:
            raise ValueError('当前状态不支持该操作（'+state+'）')
        self._say_async('dual_ack')

    def attach(self,s):
        with self.lock:
            self.sid=s['id'];self._channel={'holding':True,'generation':s.get('capture_generation',0),'position_rad':s['last_target_rad'][:]}

    def status(self):
        holding=self.leader.capture_hold.public()
        with self.lock:return {'enabled':self.enabled,'state':self.state,'error':self.error,'config':self.config,
            'job_id':self.job_id,'session_id':self.sid,'segment':self.last_segment,'saved_segments':self.count,
            'trajectory':({'recording':self.state=='TRAJ_GUIDE',
                'points':{k:len(self._traj[k]) for k in ('left','right')} if self._traj else {'left':0,'right':0},
                'duration_s':round(time.monotonic()-self._traj['started'],1) if self._traj else 0.}
                if self.config.get('single_side') else None),
            'holding':holding,'voice':self.voice.status(),'start_pose':self.start_pose,'setting_pose':self.setting_pose,
            'trajectory_test':{'error':self.trajectory_test_error},
            'button_calibration':self.button_calibration}

    def start_threads(self):
        for name,fn in (('capture-buttons',self.monitor),('capture-actions',self.work)):
            t=threading.Thread(target=fn,daemon=True,name=name);self.threads.append(t);t.start()

    def configure(self,body:dict):
        if self.enabled or self.leader.capture_hold.active or self.state=='SAVING_POSE':raise ValueError('请先结束本轮采集或姿态记录后修改配置')
        task=body.get('task');cameras=body.get('cameras');target=body.get('target_device_id')
        if not isinstance(task,str) or not 1<=len(task)<=500:raise ValueError('请填写采集名称')
        if not isinstance(cameras,list) or not 1<=len(cameras)<=3 or len(set(cameras))!=len(cameras) or any(c not in ('left','right','head') for c in cameras):raise ValueError('相机配置错误')
        if self.p.paired(target)['role']!='collector':raise ValueError('请选择已配对整机')
        buttons={}
        for name in ('start','stop','save'):
            b=body.get(name,{})
            if name=='save' and not b:continue
            if b.get('side') not in ('left','right') or type(b.get('bit')) is not int or not 0<=b['bit']<5 or type(b.get('active_high',True)) is not bool:raise ValueError('请指定有效手柄按键')
            buttons[name]={'side':b['side'],'bit':b['bit'],'active_high':b.get('active_high',True)}
        if len({(b['side'],b['bit']) for b in buttons.values()})!=len(buttons):raise ValueError('记录姿态、开始和结束不能使用同一按键')
        single_side=bool(body.get('single_side',False));toggle=None
        t=body.get('toggle')
        if t is not None:
            if type(t.get('bit')) is not int or not 0<=t['bit']<5 or type(t.get('active_high',True)) is not bool:raise ValueError('请指定单条示教切换按键')
            toggle={'bit':t['bit'],'active_high':t.get('active_high',True)}
            used={(b['side'],b['bit']) for b in buttons.values()}
            if ('left',toggle['bit']) in used or ('right',toggle['bit']) in used:raise ValueError('单条示教切换键不能与开始/结束/记录键相同')
        elif single_side:raise ValueError('请指定单条示教切换按键')
        self.config={'task':task,'cameras':cameras,'target_device_id':target,**buttons,
            **({'toggle':toggle} if toggle else {}),**({'single_side':True} if single_side else {})}
        self.p.db.put('leader','handheld-capture',self.config)
        return self.status()

    def get_button_calibration(self):
        """方向键标定：上/下/左/右/中 -> 按键bit（前端示意与绑定用它落位）。"""
        return {'calibration':self.button_calibration}

    def save_button_calibration(self,body:dict):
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
        self.button_calibration=data
        atomic_json(self.p.var/'handheld-button-calibration.json',data)
        return self.get_button_calibration()

    def button_map(self):
        """独立按键映射视图：所有手柄功能键一处读。"""
        c=self.config
        return {'start':c.get('start'),'stop':c.get('stop'),'save':c.get('save'),'toggle':c.get('toggle'),'single_side':bool(c.get('single_side'))}

    def configure_buttons(self,body:dict):
        """独立按键映射配置：一次配好全部功能键，采集流程直接绑定使用。"""
        if self.enabled or self.leader.capture_hold.active or self.state=='SAVING_POSE':raise ValueError('请先结束本轮采集或姿态记录后修改按键')
        for name in ('start','stop','save'):
            b=body.get(name)
            if not isinstance(b,dict) or b.get('side') not in ('left','right') or type(b.get('bit')) is not int:
                raise ValueError('请完整配置开始/结束/记录三个按键')
        merged={k:self.config.get(k) for k in ('task','cameras','target_device_id')}
        merged.update({k:body[k] for k in ('start','stop','save')})
        if body.get('toggle') is not None:merged['toggle']=body['toggle']
        merged['single_side']=bool(body.get('single_side',self.config.get('single_side',False)))
        return self.configure(merged)

    def enable(self,body:dict):
        with self.lock:
            if self.enabled:raise ValueError('本轮已启用')
            if self.worker_busy or self.state=='SAVING_POSE' or self.cleanup_thread and self.cleanup_thread.is_alive():raise ValueError('上一项操作尚未完成，请稍候')
            if self.job_id and (self.p.db.get('job',self.job_id) or {}).get('state') not in TERMINAL:raise ValueError('上一轮跟随尚未停止')
            if body.get('confirm') is not True or body.get('supported') is not True:raise ValueError('请确认已托住示教臂、运动区域已让开且已试听声音')
            if not self.config:raise ValueError('请先设置任务和按键')
            if type(body.get('setup_pose',False)) is not bool:raise ValueError('调姿模式参数错误')
            setting_pose=body.get('setup_pose',False)
            pose=None if setting_pose else copy.deepcopy(capture_pose.validate(self.start_pose,self.leader,self.config['target_device_id']))
            self.leader.busy()
            if not self.voice.status()['available']:raise ValueError('语音提醒未就绪，请先试听')
            self.token=uuid.uuid4().hex;self.buttons=ButtonEdges();self.error=None;self.job_id=None;self.sid=None;self.last_segment=None;self.count=0
            self._sides_held={'left':True,'right':True};self._side_parked={'left':None,'right':None}
            self.setting_pose=setting_pose;self.round_pose=pose
            self.enabled=True;self.state='PREPARING';self.commands.put_nowait(('prepare',self.token))
        return self.status()

    def command(self,action):
        if action in ('traj_skip','traj_finish'):
            with self.lock:ok=self.enabled and self.state=='TRAJ_GUIDE'
            if not ok:raise ValueError('当前状态不接受该操作，请稍候或检查故障')
            self.finish_trajectory(skipped=action=='traj_skip')
            return self.status()
        if action=='traj_forward':
            with self.lock:ok=self.enabled and self.state=='HOLDING'
            if not ok:raise ValueError('当前状态不接受该操作（需在起点保持状态）')
            with self.lock:self.state='GOING_SAFE'
            self.commands.put_nowait((action,self.token))
            return self.status()
        with self.lock:
            allowed=(action=='start' and self.state=='HOLDING' or action=='stop' and self.state=='RECORDING')
            if not self.enabled or not allowed:raise ValueError('当前状态不接受该操作，请稍候或检查故障')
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

    def say(self,name,token):self.voice.say(name,lambda:self.current(token))

    def hold_settled(self):
        """回放/回位等待谓词:双方保持到位=成功;保持故障立即抛错交上层兜底,
        不再干等到300s超时(2026-10-28 用户要求:不能卡死整个流程)。"""
        pub=self.leader.capture_hold.public()
        if pub.get('error'):raise ValueError(pub['error'])
        return pub['state']=='HELD'

    def _deny_voice(self):
        try:self.voice.say('failed')
        except Exception:pass

    def _say_async(self,name):
        # 短提示异步播放，避免阻塞20ms按键监听线程
        def play():
            try:self.voice.say(name)
            except Exception:pass
        threading.Thread(target=play,daemon=True,name='capture-voice-'+name).start()

    def save_pose(self,body:dict):
        if set(body)-{'target_device_id'}:raise ValueError('起始姿态只能从当前示教反馈记录')
        target=body.get('target_device_id') or self.config.get('target_device_id')
        if self.p.paired(target)['role']!='collector':raise ValueError('请选择已配对整机')
        with self.lock:
            if not self.enabled or not self.setting_pose or self.state!='ADJUSTING' or self.worker_busy:raise ValueError('请先进入跟随调姿并摆稳，再记录起始姿态')
            if target!=self.config['target_device_id']:raise ValueError('请记录当前跟随整机的起始姿态')
            self.state='SAVING_POSE';self.error=None
            self.commands.put_nowait(('save_following',self.token))
        return self.status()

    def save_following_pose(self,token):
        # 2026-10-27 用户要求：按下记录键=立即把"整机当前角度+示教臂当前角度"一起存为起点，
        # 不再等待"整机跟到示教姿态"——两侧各存各的实际值，下轮各自回到记录值。
        if self.config.get('single_side'):self.ensure_both_held(token)
        with self.lock:
            self.require(token)
            self.leader.capture_hold.hold()
        self.wait(lambda:self.leader.capture_hold.public()['state']=='HELD',token,
            message='示教臂保持确认超时：请托住示教臂并保持静止，再重按记录键')
        self.say('holding',token)  # 按键立即有语音反馈
        self.control('hold',token)
        self.wait(lambda:self.target.get(self.sid).get('last_ack',{}).get('phase')=='aligning',token,
            message='整机保持确认超时：请稍候重按记录键')
        robot=self.target.driver_state()
        with self.lock:
            self.require(token)
            pose=capture_pose.record(self.p,self.leader,self.config['target_device_id'],robot,following_job=self.job_id)
            self.start_pose=pose;self.round_pose=copy.deepcopy(pose);self.setting_pose=False
        self.say('pose_saved',token)
        if self.config.get('single_side'):
            # v3：单条模式保存安全位后进入轨迹引导（录安全位→起点位置一段，
            # 去起点=原序、回安全位=倒序）；直接同按=跳过
            with self.lock:
                self.require(token);self.state='TRAJ_GUIDE'
                self._traj={'left':[],'right':[],'started':time.monotonic()}
            self._traj_thread=threading.Thread(target=self._trajectory_sampler,daemon=True,name='capture-traj-sampler')
            self._traj_thread.start()
            self.say('traj_guide',token)
        else:
            self.say('at_start',token)
            with self.lock:self.require(token);self.state='HOLDING'

    def _trajectory_sampler(self):
        """5Hz采样当前卸力侧的J1–J6原始角；60s/300点上限，超限抽稀保首末。"""
        period=1./TRAJ_HZ
        while not self.shutdown.wait(period) and not self.p.closing.is_set():
            with self.lock:
                active=self.state=='TRAJ_GUIDE' and self._traj is not None
                traj=self._traj
            if not active:break
            now=time.monotonic()
            if now-traj['started']>TRAJ_MAX_S:
                try:self.finish_trajectory()
                except Exception:pass
                break
            for side in ('left','right'):
                if self.leader.capture_hold.owns(side):continue  # 只录当前卸力侧
                rows=[self.leader.samples.get(f'{side}_joint_{i}',{}) for i in range(1,7)]
                stamp=max((j.get('received_monotonic') or 0) for j in rows)
                if not rows or time.monotonic()-stamp>.2:continue
                path=[j.get('raw_rad') for j in rows]
                if any(not isinstance(v,(int,float)) or not math.isfinite(v) for v in path):continue
                traj[side].append([round(v,6) for v in path])
                if len(traj[side])>TRAJ_MAX_POINTS:  # 抽稀：隔点保留，首末不动
                    keep=traj[side][:-1:2]
                    if keep[-1]!=traj[side][-1]:keep.append(traj[side][-1])
                    traj[side][:]=keep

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

    def trajectory_test(self,body:dict):
        """仅示教臂回放已录轨迹(整机不联动):双侧受力保持后沿轨迹回放
        (默认倒序回安全位,direction=forward 原序去起点位置)并保持。
        保持(HELD)状态下可再次调用连续换向测试。"""
        if self.enabled:raise ValueError('采集中不能测试轨迹')
        if self.leader.following or self.leader.home.active or self.leader.recording:raise ValueError('示教臂正忙，请稍后再测试')
        # 僵尸使能自动失能(与开轮一致,2026-10-28 现场):上次测试后释放未完成留下的
        # 受力电机,若不先失能,hold()入口会按"电机未失能"报电机状态异常。
        owns=getattr(self.leader.capture_hold,'owns',lambda side:False)
        arms=getattr(self.leader,'arms',{})
        sides=[s for s in ('left','right') if arms.get(s,{}).get('connected') and not owns(s)
            and isinstance(self.leader.samples.get(f'{s}_joint_1',{}).get('status'),(int,float))
            and self.leader.samples[f'{s}_joint_1']['status']!=0]
        if sides:
            self.voice.say('support')
            self.leader.release(None if len(sides)==2 else sides[0])
            deadline=time.monotonic()+5
            while time.monotonic()<deadline and not all(self.leader.samples.get(f'{s}_joint_1',{}).get('status')==0 for s in sides):
                time.sleep(.05)
            if not all(self.leader.samples.get(f'{s}_joint_1',{}).get('status')==0 for s in sides):
                raise ValueError('示教臂失能确认超时：请托住后重试')
        pose=self.start_pose or self.p.db.get('leader','capture-start-pose')
        traj=(pose or {}).get('return_trajectory')
        if not traj or not traj.get('left') or not traj.get('right'):raise ValueError('当前没有已录制的轨迹')
        forward=body.get('direction')=='forward'
        paths={s:[list(w) for w in (traj[s] if forward else reversed([list(w) for w in traj[s]]))] for s in ('left','right')}
        hold=self.leader.capture_hold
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
                hold.return_to_waypoints(paths,period=1./TRAJ_HZ)  # 倒带播放
            except ValueError as exc:
                with self.lock:self.trajectory_test_error=str(exc)
        threading.Thread(target=run,daemon=True,name='capture-traj-test').start()
        return self.status()

    def finish_trajectory(self,skipped=False):
        """完成/跳过轨迹录制；未演示侧按镜像符号表生成；写回起点记录。"""
        with self.lock:
            if self.state!='TRAJ_GUIDE':raise ValueError('当前不在轨迹引导状态')
            traj=self._traj or {'left':[],'right':[],'started':time.monotonic()}
            self._traj=None
        pose=self.start_pose
        recorded={s:len(traj[s]) for s in ('left','right')}
        if skipped or (recorded['left']<2 and recorded['right']<2):
            if pose is not None and pose.get('return_trajectory'):pose.pop('return_trajectory',None)
            self._say_async('traj_skipped')
        else:
            mirrored=False
            for demo,other in (('left','right'),('right','left')):
                if recorded[demo]>=2 and recorded[other]==0:
                    traj[other]=self._mirror_path(demo,traj[demo])
                    mirrored=True
            if pose is not None:
                pose['return_trajectory']={'left':traj['left'],'right':traj['right'],
                    'mirrored':mirrored,'duration_s':round(max(len(traj[s]) for s in ('left','right'))/TRAJ_HZ,1)}
                self.p.db.put('leader','capture-start-pose',pose)
            self._say_async('traj_done')
        with self.lock:self.state='HOLDING'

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
                if self.config.get('single_side') and self.config.get('toggle'):
                    # v3 统一手势：单键=切换该侧（另一侧状态不受影响，防抖0.2s）；
                    # 两侧键同时按住≥0.5s=“下一步”（保存起点/完成或跳过轨迹/开录/停录），
                    # 双键按住期间不派发单键事件，触发一次后锁存至双键全部松开。
                    toggle=self.config['toggle'];presses={}
                    for side in ('left','right'):
                        h=samples.get(side,{})
                        presses[side]=(h.get('buttons',[False]*5)[toggle['bit']]==toggle.get('active_high',True))
                    if all(presses.values()):
                        if self._dual['since'] is None:self._dual['since']=now
                        if not self._dual['latched'] and now-self._dual['since']>=.5:
                            self._dual['latched']=True
                            try:self.dual_action()
                            except ValueError as exc:
                                with self.lock:self.error='同按操作未生效：'+str(exc)
                                self._say_async('failed')
                        for side in ('left','right'):  # 双键期间不累计单键
                            self.buttons.feed('toggle-'+side,False,samples.get(side,{}).get('seq'),now,.2)
                    else:
                        if not any(presses.values()):self._dual={'since':None,'latched':False}
                        for side in ('left','right'):
                            if self.buttons.feed('toggle-'+side,presses[side],samples.get(side,{}).get('seq'),now,.2):
                                try:self.toggle_side(side)
                                except ValueError as exc:
                                    with self.lock:self.error=f'{side}侧切换未生效：{exc}'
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
            if self.job_id and self.job_id in self.p.stops:self.p.stops[self.job_id].set()
            old_park=self.park_id;old_target=self.target
            old_home=self.leader.home.public().get('id') if getattr(self.leader,'home',None) and self.leader.home.active else None
        self.voice.interrupt()
        cancel=getattr(self.leader.capture_hold,'cancel_return',None)
        if cancel:cancel()
        def alert():
            try:
                if old_home:self.leader.home.stop(old_home)
            except Exception:pass
            if old_park and old_target:
                try:old_target.call('robot-park-stop',{'request_id':old_park})
                except Exception:pass
            try:self.voice.say(prompt)
            except Exception as exc:self.error=message+'；'+str(exc)
        self.cleanup_thread=threading.Thread(target=alert,daemon=True,name='capture-fault-voice');self.cleanup_thread.start()

    def call(self,suffix,body):
        if not self.target or not self.sid:raise ValueError('跟随会话尚未就绪')
        return self.target.call('follow-sessions/'+self.sid+'/'+suffix,body)

    def resume_goal(self):
        held=held_names(self.leader.mapping);positions=self.channel()['position_rad']
        return preview(self.leader.state(),self.leader.mapping,{n:positions[i] for i,n in enumerate(JOINT_NAMES) if n in held})['position_rad']

    def control(self,action,token=None):
        if token is not None:self.require(token)
        event=uuid.uuid4().hex
        body={'action':action,'event_id':event}
        if action=='resume':
            body['position_rad']=self.resume_goal()
        if action=='return':
            body.update(pose_id=self.round_pose['id'],position_rad=self.round_pose['position_rad'])
        result=self.call('capture-control',body)
        with self.lock:
            if token is not None:self.require(token)
            self._channel={'holding':action!='resume','generation':result['capture_generation'],
                'position_rad':result.get('capture_hold',{}).get('position_rad',result['last_target_rad'])}
        return result

    def prepare(self,token):
        self.say('setup' if self.setting_pose else 'prepare',token)
        self.require(token)
        self.release_zombie_motors(token)
        target=self.target_factory(self.p,self.config['target_device_id'])
        with self.lock:
            self.require(token)
            self.target=target
        robot=target.driver_state();self.require(token)
        if not robot.get('valid'):raise ValueError('整机反馈未就绪，不能准备跟随')
        if not self.setting_pose:capture_pose.validate(self.round_pose,self.leader,self.config['target_device_id'],robot)
        if self.setting_pose:
            # 2026-10-27 用户要求：进入跟随调姿前示教臂先回到记录零位并保持，
            # 整机从零位附近开始跟随，避免直接跟随任意姿态窜入错误位置。
            self.home_leader_to_zero(token)
        with self.lock:
            self.require(token)
            self.leader.capture_hold.hold()
        self.wait(lambda:self.leader.capture_hold.public()['state']=='HELD',token)
        self.p.start_follow_job({'target_device_id':self.config['target_device_id'],'mode':'hardware','source':'leader','task':self.config['task'],
            'continuous':True,'purpose':'record','speed_mode':'source','transport':'ros2','velocity_mode':'adaptive','ttl_ms':1000,
            # 2026-10-28 现场决策:跟随目标通道改走HTTP/TLS——现场无线下DDS数据面
            # 不稳(发现通过组播可见、单播数据不可达),而两机HTTP一直可靠;5fps目标对带宽无压力。
            'fps':5,'cameras':self.config['cameras'],'record':False,'confirm':True,'start_mode':'absolute','handheld_capture':True},token)
        self.wait(lambda:self.sid and (self.p.db.get('job',self.job_id) or {}).get('ack_seq',0)>0,token,15,
            message='跟随会话已启动但15秒内未收到整机确认：多为无线/ROS2链路未恢复（刚重启后常见），请等几秒重试；连续失败请检查整机端服务')
        if self.setting_pose:
            if self.config.get('single_side'):
                # 单条示教：双臂保持受力，整机解除整体保持，由逐侧拼装接管目标
                mapped_now=preview(self.leader.state(),self.leader.mapping)
                with self.lock:
                    self._side_parked={'left':mapped_now['position_rad'][:7],'right':mapped_now['position_rad'][7:]}
                self.control('resume',token)
                self.wait(lambda:self.target.get(self.sid).get('last_ack',{}).get('phase')=='following',token,
                    message='整机跟随确认超时：请稍候重试')
                self.say('single_mode',token)
                with self.lock:self.require(token);self.state='ADJUSTING'
            else:
                self.resume_following(token)
                self.say('adjusting',token)
                with self.lock:self.require(token);self.state='ADJUSTING'
        else:self.return_to_start(token)

    def replay_return(self,token,traj,forward=False):
        """沿演示轨迹回放：默认倒序（回安全位=轨迹录制开始处）；forward=True
        原序前往起点位置（轨迹录制到达处）。示教臂电机走waypoint，整机实时跟随，双臂并行。"""
        capture_pose.validate(self.round_pose,self.leader,self.config['target_device_id'],self.target.driver_state())
        with self.lock:
            self.require(token);self.state='GOING_SAFE' if forward else 'RETURNING';self._replay=True
            self._sides_held={'left':False,'right':False}
        self.say('going_safe' if forward else 'returning',token)
        paths={side:[list(w) for w in (traj[side] if forward else reversed(traj[side]))] for side in ('left','right') if len(traj.get(side) or [])>=2}
        with self.leader.lock:
            self.require(token)
            # 2026-10-28 用户要求:回放=把录的轨迹倒带播放(按录制节拍),非匀速护送
            self.leader.capture_hold.return_to_waypoints(paths,period=1./TRAJ_HZ)
        if self.channel().get('holding'):self.control('resume',token)
        try:
            self.wait(self.hold_settled,token,300,
                message='示教臂沿轨迹返回确认超时')
        except ValueError as exc:
            if '已结束' in str(exc):raise
            with self.leader.lock:self.leader.capture_hold.cancel_return(clear_error=True)
            with self.lock:self.error='轨迹返回未完成（'+str(exc)[:120]+'）：已就地保持，请手动搬回；本轮不中断'
        else:
            if not forward:self.say('at_start',token)
        self.control('hold',token)
        self.wait(lambda:self.target.get(self.sid).get('last_ack',{}).get('phase')=='aligning',token,30,
            message='整机保持确认超时')
        with self.lock:
            self._replay=False;self._sides_held={'left':True,'right':True}
            self.require(token);self.state='HOLDING'

    def forward_to_safe(self,token):
        """2026-10-28 用户需求：沿已录轨迹原序把双臂从安全位送到起点位置
        （整机跟随），到位受力保持——省去每段开始前手动拖双臂。"""
        traj=(self.round_pose or {}).get('return_trajectory') if self.config.get('single_side') else None
        if not traj or not (len(traj.get('left') or [])>=2 or len(traj.get('right') or [])>=2):
            raise ValueError('当前没有可用的轨迹，无法前往起点位置')
        self.replay_return(token,traj,forward=True)

    def return_to_start(self,token):
        traj=(self.round_pose or {}).get('return_trajectory') if self.config.get('single_side') else None
        if traj and (len(traj.get('left') or [])>=2 or len(traj.get('right') or [])>=2):
            return self.replay_return(token,traj)
        capture_pose.validate(self.round_pose,self.leader,self.config['target_device_id'],self.target.driver_state())
        with self.lock:self.require(token);self.state='RETURNING'
        self.say('returning',token)
        with self.lock:
            self.require(token)
            self.leader.capture_hold.return_to(self.round_pose)
        self.control('return',token)
        # 2026-10-27 用户要求：段已封存，返回起点未完成不得中断本轮——
        # 超时就地保持并提示人工辅助，会话结束类错误仍然立即失败。
        try:
            self.wait(self.hold_settled,token,300,
                message='示教臂返回安全位确认超时')
            def returned():
                s=self.target.get(self.sid)
                if s['state']!='ACTIVE':raise ValueError('返回起始姿态时跟随会话已结束')
                return not s.get('capture_return') and s.get('capture_hold') and max(abs(a-b) for a,b in zip(s['capture_hold']['position_rad'],self.round_pose['position_rad']))<1e-6
            self.wait(returned,token,60,message='整机返回起点确认超时')
        except ValueError as exc:
            if '已结束' in str(exc):raise
            with self.leader.lock:self.leader.capture_hold.cancel_return(clear_error=True)
            with self.lock:self.error='返回起点未完成（'+str(exc)[:120]+'）：示教臂已就地保持，请手动搬到起点附近后继续；本轮不中断'
        else:
            self.say('at_start',token)
        with self.lock:self.require(token);self.state='HOLDING'

    def release_zombie_motors(self,token):
        """上一轮故障或服务重启后，电机可能仍使能但不归保持会话所有（"僵尸使能"）。
        反馈其实一直正常；开轮前自动失能（启用时已确认托住），不再报"电机状态异常"。"""
        owns=getattr(self.leader.capture_hold,'owns',lambda side:False)
        def zombie(side):
            arm=getattr(self.leader,'arms',{}).get(side,{})
            sample=self.leader.samples.get(f'{side}_joint_1',{}) if hasattr(self.leader,'samples') else {}
            return (arm.get('connected') and not owns(side)
                and isinstance(sample.get('status'),(int,float)) and sample['status']!=0)
        sides=[s for s in ('left','right') if zombie(s)]
        if not sides:return
        self.say('support',token)
        self.leader.release(None if len(sides)==2 else sides[0])
        self.wait(lambda:all(self.leader.samples.get(f'{side}_joint_1',{}).get('status')==0 for side in sides),
            token,5,message='示教臂失能确认超时：请托住后重试')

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
            # 上一轮保持仍占用电机（使能状态无法回零）：先卸力（启用时已确认托住）再回零
            if hold.public().get('error'):raise ValueError('示教臂保持故障，请托住后检查：'+hold.public()['error'])
            self.say('support',token)
            hold.supported_release()
            self.wait(lambda:hold.public()['state']=='RELEASED',token,10)
        preview=home.preview('both')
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

    def resume_following(self,token):
        self.say('support',token)
        with self.lock:
            self.require(token)
            self.leader.capture_hold.release()
        self.wait(lambda:self.leader.capture_hold.public()['state']=='RELEASED',token)
        self.control('resume',token)
        self.wait(lambda:self.target.get(self.sid).get('last_ack',{}).get('phase')=='following',token)

    def ensure_both_held(self,token):
        """单条示教：把仍卸力的侧自动重新保持（锚定到当前姿态），双臂保持后继续。"""
        hold=self.leader.capture_hold
        for side in ('left','right'):
            if not hold.owns(side):
                mapped=preview(self.leader.state(),self.leader.mapping)
                with self.leader.lock:
                    with self.lock:self._side_parked[side]=mapped['position_rad'][:7] if side=='left' else mapped['position_rad'][7:]
                    hold.hold_side(side)
        self.wait(lambda:hold.public()['state']=='HELD',token,10,
            message='示教臂保持确认超时：请托住后重试')

    def record_start(self,token):
        with self.lock:self.require(token);self.error=None
        if self.config.get('single_side'):
            if self.channel()['holding']:self.control('resume',token)  # 逐侧状态保持不变
        elif self.channel()['holding']:self.resume_following(token)
        event=uuid.uuid4().hex
        s=self.call('recording',{'action':'start','task':self.config['task'],'cameras':self.config['cameras'],'fps':5,'event_id':event})
        with self.lock:self.require(token);self.last_segment=s['recording'];self.state='RECORDING'
        def recorder_ready():
            if self.state=='STOPPING':raise ValueError('本段已请求结束')
            return self.target.call('jobs/'+self.last_segment['dataset_id']).get('recording_ready')
        self.wait(recorder_ready,token,15)
        self.voice.say('ready',lambda:self.current(token) and self.state=='RECORDING')

    def record_stop(self,token):
        if self.config.get('single_side'):self.ensure_both_held(token)
        self.control('hold',token)
        event=uuid.uuid4().hex
        s=self.call('recording',{'action':'stop','event_id':event});did=s['sealing']['dataset_id']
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
        self.say('saved',token)
        if manifest['category']!='trainable':self.say('quality',token)
        self.return_to_start(token)

    def work(self):
        while not self.shutdown.is_set() and not self.p.closing.is_set():
            try:action,token=self.commands.get(timeout=.1)
            except queue.Empty:continue
            if not self.current(token):continue
            self.worker_busy=True
            try:{'prepare':self.prepare,'start':self.record_start,'stop':self.record_stop,'save_following':self.save_following_pose,'traj_forward':self.forward_to_safe}[action](token)
            except Exception as exc:
                if self.current(token) and not (action=='start' and self.state=='STOPPING'):self.fault(str(exc),'failed')
            finally:self.worker_busy=False

    def disable(self,body:dict):
        if body.get('supported') is not True:raise ValueError('请先托住示教臂，再结束本轮并卸力')
        if self.enabled and self.state not in ('ADJUSTING','HOLDING','TRAJ_GUIDE','GOING_SAFE'):raise ValueError('请先结束片段并等待双方保持')
        with self.lock:
            self.enabled=False;self.state='DISABLED'
            if self.job_id in self.p.stops:self.p.stops[self.job_id].set()
        self.voice.interrupt()
        if self.leader.capture_hold.active:self.leader.capture_hold.supported_release()
        return self.status()

    def close(self):
        self.enabled=False;self.shutdown.set();self.voice.interrupt()
        if self.job_id in self.p.stops:self.p.stops[self.job_id].set()
        for t in self.threads:t.join(timeout=2)
        if self.target:self.target.close()


def register(app,p,trainer):
    if p.config['role']!='trainer':return
    c=HandheldCapture(p);p.handheld_capture=c
    from fastapi import Depends
    prefix='/api/v1/leader/handheld-capture'
    def route(method,path,fn):getattr(app,method)(prefix+path,dependencies=[Depends(trainer)])(fn)
    route('get','',lambda:c.status())
    route('get','/button-map',lambda:c.button_map())
    route('post','/button-map',c.configure_buttons)
    route('get','/button-calibration',lambda:c.get_button_calibration())
    route('post','/button-calibration',c.save_button_calibration)
    route('post','/start-pose',c.save_pose)
    route('post','/configure',c.configure);route('post','/enable',c.enable);route('post','/disable',c.disable)
    def action(body:dict):return c.command(body.get('action'))
    def test():
        if c.enabled:raise ValueError('采集中不能试听其他提示')
        c.voice.say('test');return c.voice.status()
    def abort():c.fault('操作者停止本轮采集','stopped');return c.status()
    route('post','/abort',abort)
    route('post','/action',action);route('post','/voice-test',test);route('post','/trajectory-test',c.trajectory_test)
