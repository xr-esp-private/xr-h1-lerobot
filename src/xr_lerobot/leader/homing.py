"""Operator-requested return to saved master references; USB owner threads write.

No H1/network actions, firmware-zero or J7/handheld commands exist here.
"""
import copy
import math
import time
import uuid
from ..core import utc
from .handheld import HANDHELD_LAYOUT
from .mapping import NATIVE_ANGLE_SOURCE, held_names
from .gravity import TORQUE_LIMITS_NM
from .official_gravity import OfficialGravity

TERMINAL=('SUCCEEDED','FAILED','CANCELLED','INTERRUPTED')
DEFAULT_SPEED_DEG_S=10.
MAX_SPEED_DEG_S=10.
START_RAMP_S=1.


def number(v):
    if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v):raise ValueError('回零参数需要有限数值')
    return float(v)


class Homing:
    def __init__(self,leader,clock=time.monotonic):
        self.leader=leader;self.p=leader.p;self.clock=clock;self.session=None;self.tokens={};self.saved_at=0.
        for s in self.p.db.all('leader-home'):
            if s['state'] not in TERMINAL:
                s.update(state='INTERRUPTED',message='服务重启，未恢复运动；请检查示教臂状态',ended_at=utc())
                self.p.db.put('leader-home',s['id'],s)
        old=self.p.db.all('leader-home')
        if old:self.session=max(old,key=lambda s:s['started_at'])

    @property
    def active(self):return bool(self.session and self.session['state'] not in TERMINAL)

    def public(self):
        if not self.session:return {'state':'IDLE','motion_scope':'leader-only','manual_j7':True}
        def clean(v):
            if isinstance(v,dict):return {k:clean(x) for k,x in v.items() if not k.startswith('_')}
            if isinstance(v,list):return [clean(x) for x in v]
            return v
        result=clean(copy.deepcopy(self.session))
        if len(held_names(self.leader.mapping))==2:
            result["message"]=result.get("message","").replace("J7滚轮请手动回中","J7未参与映射，无需回中")
        return result

    def persist(self,force=False):
        now=self.clock()
        if force or now-self.saved_at>=.2:
            self.p.db.put('leader-home',self.session['id'],self.public());self.saved_at=now

    def holding_sides(self):
        hold=getattr(self.leader,'capture_hold',None)
        if hold is None or not hold.active:return set()
        return {s for s in ('left','right') if hold.is_holding(s)}

    def preview(self,side='both',speed_deg_s=DEFAULT_SPEED_DEG_S,*,native_zero=False):
        if side not in ('left','right','both'):raise ValueError('请选择左臂、右臂或双臂')
        speed=number(speed_deg_s)
        if not 1<=speed<=MAX_SPEED_DEG_S:raise ValueError('示教回零速度限定1–10°/s')
        sides=['left','right'] if side=='both' else [side]
        profile=self.leader.calibration.active;now=self.clock();rows=[];blockers=[];devices={};maximum=0.
        alignment=getattr(self.leader,'alignment',None)
        if alignment and alignment.public().get('state') in ('OBSERVING','PASSED'):blockers.append('请先取消或保存当前方向检测，再返回零位')
        if self.leader.layout!=HANDHELD_LAYOUT:blockers.append('仅支持已确认的6电机+手持布局')
        if not native_zero and (not profile or profile.get('source_layout')!=HANDHELD_LAYOUT):blockers.append('请先应用当前示教设备的完整零位/方向适配')
        holding=self.holding_sides()
        for s in sides:
            arm=self.leader.arms.get(s,{})
            devices[s]=arm.get('device_id')
            if not arm.get('connected') or not arm.get('confirmed') or arm.get('passive_only'):blockers.append(s+'：需连接已确认的可查询USB-CAN')
            for i in range(1,7):
                n=f'{s}_joint_{i}';j=self.leader.samples.get(n,{})
                target=0.0 if native_zero else (profile or {}).get('joints',{}).get(n,{}).get('motor_reference_rad')
                try:target=number(target)
                except ValueError:target=None
                raw=j.get('raw_rad');age=now-j.get('received_monotonic',-1)
                healthy=bool(j and 0<=age<=.2 and j.get('status')==0 and isinstance(raw,(int,float)) and math.isfinite(raw))
                # 保持中的臂本来就使能着：直接从保持位慢慢走到零位，不先卸力。
                if not healthy and s in holding:
                    healthy=bool(j and 0<=age<=.2 and j.get('status')==1 and isinstance(raw,(int,float)) and math.isfinite(raw))
                    if not healthy:blockers.append(n+'：保持中的反馈异常，请检查示教臂')
                elif not healthy:blockers.append(n+'：需新鲜卸力反馈')
                if target is None or abs(target)>12.5:blockers.append(n+'：没有有效记录零位')
                delta=abs(target-raw) if target is not None and healthy else None
                if delta is not None:
                    maximum=max(maximum,delta)
                    if delta>math.pi:blockers.append(n+'：距离记录零位超过180°，请先手动靠近')
                try:self.guard_sample(j,now,initial=s not in holding,index=i,
                        torque_limit=(12. if i<=4 else 4.) if s in holding else None)
                except ValueError as exc:blockers.append(n+'：'+str(exc))
                rows.append({'name':n,'current_raw_rad':raw,'target_raw_rad':target,'difference_rad':target-raw if delta is not None else None})
        duration=maximum/math.radians(speed)
        if duration+12>180:blockers.append('预计时长超过180秒，请手动靠近记录姿态后重试')
        manual_inputs=[]
        for s in sides:
            target=0.0 if native_zero else (profile or {}).get('joints',{}).get(f'{s}_joint_7',{}).get('motor_reference_rad')
            sample=getattr(self.leader,'handheld',{}).get(s,{})
            valid_target=isinstance(target,(int,float)) and math.isfinite(target)
            j7_rad=sample.get('official_j7_rad',sample.get('j7_input_rad')) if native_zero else sample.get('j7_input_rad')
            manual_inputs.append({'side':s,'name':f'{s}_joint_7','current_adc1':sample.get('adc1_raw'),
                'reference_adc1':2047.5 if native_zero else (round(2000+target*1000,1) if valid_target else None),
                'logical_rad':None if not valid_target or j7_rad is None else
                    (j7_rad if native_zero else (j7_rad-target)*(profile['joints'][f'{s}_joint_7'].get('direction',1))),
                'source_kind':'handheld_adc','actuated':False})
        profile_version=NATIVE_ANGLE_SOURCE if native_zero else (profile['id'] if profile else None)
        return {'manual_inputs':manual_inputs,'available':not blockers,'blockers':list(dict.fromkeys(blockers)),'rows':rows,'side':side,'speed_deg_s':speed,
            'estimated_s':round(duration+2,1),'profile_version':profile_version,'device_ids':devices,
            'motion_scope':'leader-only','manual_j7':True,'holding':list(holding),'j7_note':('J7滚轮未参与映射，无需回中' if held_names(self.leader.mapping) else 'J7为手持滚轮输入，需手动回到参考中位；不会发送CAN8动作'),
            'after_return':'disable-and-verify','execution':False}

    @staticmethod
    def guard_sample(j,now,initial=False,index=1,torque_limit=None):
        if not j or not 0<=now-j.get('received_monotonic',-1)<=.2:raise ValueError('反馈过期')
        if j.get('status') not in ((0,) if initial else (0,1)):raise ValueError('电机状态异常(关节'+str(index)+' status='+str(j.get('status'))+')')
        # 2026-10-27 用户要求：温度只作诊断不再软件否决；电机驱动器固件自身的温度保护仍在。
        number(j.get('mos_c'));number(j.get('rotor_c'))
        torque=abs(number(j.get('torque_nm')))
        limit=(5. if index<=4 else 1.5) if torque_limit is None else torque_limit
        if torque>limit:
            if torque_limit is None:raise ValueError('反馈力矩超出回零预设')
            raise ValueError(f'J{index}反馈力矩超出回放堵转上限（{torque:.1f}N·m，上限{limit:g}）')
        # 2026-10-27 用户要求：实测速度只作诊断，不再作为软件否决；
        # 调姿/长按记录时手部移动天然会超20°/s，超速保护由电机驱动器自身执行。
        number(j.get('velocity_rad_s'))
        number(j.get('raw_rad'))

    def start(self,body,key=None):
        with self.leader.lock:
            if set(body)-{'side','speed_deg_s','profile_version','device_ids','confirm','supported','after_return'}:raise ValueError('回零只使用已保存参考，禁止额外目标参数')
            spec={k:body.get(k) for k in ('side','speed_deg_s','profile_version','device_ids','confirm','supported')}
            if body.get('after_return') is not None:
                if body['after_return']!='hold':raise ValueError('回零结束模式错误')
                spec['after_return']='hold'
            spec['side']=spec['side'] or 'both';spec['speed_deg_s']=DEFAULT_SPEED_DEG_S if spec['speed_deg_s'] is None else spec['speed_deg_s']
            if key:
                old=next((s for s in self.p.db.all('leader-home') if s.get('key')==key),None)
                if old:
                    if old['spec']!=spec:raise ValueError('幂等键已用于其他回零参数')
                    return old
            self.leader.busy(allow_held_home=True)
            if spec['confirm'] is not True or spec['supported'] is not True:raise ValueError('请确认已托住示教臂并让开运动范围；结束将卸力')
            v=self.preview(spec['side'],spec['speed_deg_s'],native_zero=spec['profile_version']==NATIVE_ANGLE_SOURCE)
            if not v['available']:raise ValueError('；'.join(v['blockers']))
            if spec['profile_version']!=v['profile_version'] or spec['device_ids']!=v['device_ids']:raise ValueError('零位版本或USB绑定已变化，请重新预览')
            now=self.clock();arms={}
            holding=v.get('holding') or set()
            for side in v['device_ids']:
                targets=[r['target_raw_rad'] for r in v['rows'] if r['name'].startswith(side+'_')]
                positions=[self.leader.samples[f'{side}_joint_{i}']['raw_rad'] for i in range(1,7)]
                arms[side]={'phase':'PENDING','target_raw_rad':targets,'current_raw_rad':positions,'command_raw_rad':positions[:],
                    'adopted':side in holding,
                    'progress':0,'release_confirmed':False,'_last_tick':now,'_started_at':now,'_initial_distance':max(abs(a-b) for a,b in zip(targets,positions)),
                    '_deadline':now+max(abs(a-b) for a,b in zip(targets,positions))/math.radians(v['speed_deg_s'])+12}
            self.tokens={};self.session={'id':uuid.uuid4().hex,'state':'RETURNING','spec':spec,'key':key,'started_at':utc(),
                'profile_version':v['profile_version'],'device_ids':v['device_ids'],'arms':arms,'progress':0,
                'message':'等待USB所有者线程低速返回已记录零位，结束后卸力','motion_scope':'leader-only','manual_j7':True,
                '_desired_state':'SUCCEEDED'}
            self.persist(True);return self.public()

    def request_release(self,reason,state='FAILED'):
        if not self.active:return
        self.session.update(state='RELEASING',message=reason,_desired_state=state)
        for a in self.session['arms'].values():
            if a['phase'] not in ('DONE','UNCERTAIN'):a['phase']='RELEASING'
        self.persist(True)

    def stop(self,sid):
        with self.leader.lock:
            if not self.session or self.session['id']!=sid:raise ValueError('回零会话不存在')
            if self.active:self.request_release('操作者停止，正在卸力并等待状态确认','CANCELLED')
            return self.public()

    def finish_if_done(self):
        if all(a['phase'] in ('DONE','UNCERTAIN') for a in self.session['arms'].values()):
            holding=self.session['spec'].get('after_return')=='hold' and self.session['_desired_state']=='SUCCEEDED'
            uncertain=any(not a.get('hold_confirmed' if holding else 'release_confirmed') for a in self.session['arms'].values())
            final=self.session['_desired_state']
            if uncertain and final!='INTERRUPTED':final='FAILED'
            self.session.update(state=final,ended_at=utc(),progress=100 if final=='SUCCEEDED' else self.session['progress'],
                message=(('J1–J6已回到记录零位并确认卸力；J7未参与映射，无需回中' if held_names(self.leader.mapping) else 'J1–J6已回到记录零位并确认卸力；J7滚轮请手动回中') if final=='SUCCEEDED' else self.session['message'])+
                    ('；存在未确认卸力的电机，请现场检查' if uncertain else ''))
            self.persist(True)
            if holding and final=='SUCCEEDED':
                self.session['message']='J1–J6已回到记录零位并保持受力'
                self.persist(True)

    def _gravity_effort(self,side,positions,ramp):
        """回零时叠加静态重力前馈：只靠 Kp 顺不住抬起的手臂，会一直掉在指令下方。"""
        try:
            model=self._gravity.get(side) if hasattr(self,'_gravity') else None
            if model is None:
                if not hasattr(self,'_gravity'):self._gravity={}
                model=self._gravity[side]=OfficialGravity(side)
            values=model.static_effort(positions)
        except Exception:return None
        return [max(-limit,min(limit,tau*ramp)) for tau,limit in zip(values,TORQUE_LIMITS_NM)]

    def _hold_in_place(self,reason):
        """调姿流程（after_return=hold）回零失败时：双臂就地保持，不卸力。

        2026-12-09 用户现场：失败即卸力会让抬起的示教臂直接砸下。只有每侧反馈新鲜、
        电机均使能时才接管到保持通道；否则仍走原卸力流程。
        """
        hold=getattr(self.leader,'capture_hold',None)
        if hold is None or not hasattr(hold,'adopt') or self.session['spec'].get('after_return')!='hold':return False
        if self.leader.p.closing.is_set() or hold.error:return False
        if 'RELEASING' in [a['phase'] for a in self.session['arms'].values()]:return False
        now=self.clock();plan={}
        for side,a in self.session['arms'].items():
            if a['phase'] in ('DONE','UNCERTAIN'):continue
            token=self.tokens.get(side)
            if token is None:
                if a['phase']!='PENDING':return False
                plan[side]=None;continue
            rows=[self.leader.samples.get(f'{side}_joint_{i}',{}) for i in range(1,7)]
            if (not self.leader.arms[side].get('connected')
                or self.leader.arms[side]['device_id']!=self.session['device_ids'][side]):return False
            try:
                for i,j in enumerate(rows,1):
                    self.guard_sample(j,now,index=i,torque_limit=12. if i<=4 else 4.)
            except ValueError:return False
            if not all(j.get('status')==1 and isinstance(j.get('raw_rad'),(int,float)) and math.isfinite(j['raw_rad'])
                       and 0<=now-j.get('received_monotonic',-1)<=.2 for j in rows):return False
            plan[side]=(token,[j['raw_rad'] for j in rows])
        for side,item in plan.items():
            a=self.session['arms'][side]
            if item is not None:
                token,positions=item
                hold.adopt(side,token,positions)
                self.tokens.pop(side,None)
            a.update(phase='DONE',hold_confirmed=item is not None,release_confirmed=item is None)
        self.session.update(state='FAILED',_desired_state='FAILED',ended_at=utc(),
                            message=reason+'；示教臂已就地保持，未卸力')
        self.persist(True)
        return True

    def release_tick(self,side,now):
        a=self.session['arms'][side];t=self.leader.arms[side]['transport'];token=self.tokens.get(side)
        if a.get('adopted') and self.session.get('_desired_state')=='SUCCEEDED':
            # 接管保持的臂已回到零位：交回保持通道，不再卸力。
            hold=getattr(self.leader,'capture_hold',None)
            if hold is not None and self.tokens.get(side) is not None:
                hold.adopt(side,self.tokens.pop(side),a['target_raw_rad'])
                a.update(phase='DONE',hold_confirmed=True,release_confirmed=True,progress=100)
                self.finish_if_done();return
        if token is None:a.update(phase='DONE',release_confirmed=True);self.finish_if_done();return
        if now-a.get('_disable_last',-100)>=.2:
            a.setdefault('_disable_at',now);a['_disable_last']=now
            errors=[]
            for i in range(1,7):
                try:t.disable(i)
                except Exception as exc:errors.append(str(exc))
            if errors:a['release_error']='；'.join(errors)[:300]
        rows=[self.leader.samples.get(f'{side}_joint_{i}',{}) for i in range(1,7)]
        if all(j.get('status')==0 and j.get('received_monotonic',-1)>a['_disable_at'] and 0<=now-j['received_monotonic']<=.2 for j in rows):
            t.end_home(token);self.tokens.pop(side,None);a.update(phase='DONE',release_confirmed=True,progress=100 if self.session['_desired_state']=='SUCCEEDED' else a['progress'])
        elif now-a['_disable_at']>2:
            t.end_home(token);self.tokens.pop(side,None);a.update(phase='UNCERTAIN',release_confirmed=False)
        self.finish_if_done()

    def tick(self,side,now=None):
        with self.leader.lock:
            if not self.active or side not in self.session['arms']:return
            now=self.clock() if now is None else now;a=self.session['arms'][side];t=self.leader.arms[side]['transport']
            if a['phase'] in ('DONE','UNCERTAIN'):return
            if a['phase']=='RELEASING':
                if now<a.get('_control_at',-1):return
                a['_control_at']=now+.02;self.release_tick(side,now);return
            try:
                if self.leader.p.closing.is_set():raise ValueError('服务关闭')
                profile=self.leader.calibration.active
                native_zero=self.session['profile_version']==NATIVE_ANGLE_SOURCE
                if (not native_zero and (not profile or profile['id']!=self.session['profile_version'])) or self.leader.arms[side]['device_id']!=self.session['device_ids'][side]:raise ValueError('零位或USB设备版本变化')
                rows=[self.leader.samples.get(f'{side}_joint_{i}',{}) for i in range(1,7)]
                # Holding an arm (adopted or caught) needs the hold torque envelope,
                # not the free-travel one; a raised shoulder already draws ~4 N·m.
                holding=a.get('adopted') or a['phase'] in ('PENDING','ENABLING','HOLDING')
                for i,j in enumerate(rows,1):
                    try:self.guard_sample(j,now,index=i,torque_limit=(12. if i<=4 else 4.) if holding else None)
                    except ValueError as exc:
                        def finite(v):return v if isinstance(v,(int,float)) and math.isfinite(v) else None
                        velocity=finite(j.get('velocity_rad_s'))
                        self.session['fault']={'side':side,'joint':f'{side}_joint_{i}','phase':a['phase'],
                            'elapsed_s':round(now-a['_started_at'],3),'reason':str(exc),
                            'velocity_deg_s':math.degrees(velocity) if velocity is not None else None,
                            'raw_rad':finite(j.get('raw_rad')),
                            'command_raw_rad':a['command_raw_rad'][i-1],'target_raw_rad':a['target_raw_rad'][i-1],
                            'status':finite(j.get('status')),'mos_c':finite(j.get('mos_c')),'rotor_c':finite(j.get('rotor_c')),
                            'torque_nm':finite(j.get('torque_nm')),
                            'feedback_age_s':now-j['received_monotonic'] if finite(j.get('received_monotonic')) is not None else None}
                        raise ValueError(f'J{i}：{exc}') from exc
                a['current_raw_rad']=[j['raw_rad'] for j in rows]
                if now>=a['_deadline']:raise ValueError('回零超时，未能确认到位')
                # 2026-12-10 现场：抬臂姿态重力稳态差约 0.05–0.08rad（旧门槛 0.051rad
                # 比 HOLDING 整定门槛 0.07rad 还紧，切入 MOVING 首拍必败卸力）。放宽到
                # 0.15rad 容纳重力/手部微阻，仍拦截 ≥0.2rad 的突发外力偏移且不跳目标。
                if a['phase']=='MOVING' and any(abs(old-j['raw_rad'])>.15+math.radians(self.session['spec']['speed_deg_s'])*.05 for old,j in zip(a['command_raw_rad'],rows)):
                    raise ValueError('反馈位置偏离允许跟踪范围，停止并卸力')
                if now<a.get('_control_at',-1):return
                a['_control_at']=now+.02  # Health is checked every read; position TX stays <=50Hz.

                if a['phase']=='PENDING':
                    hold=getattr(self.leader,'capture_hold',None)
                    if a.get('adopted') and hold is not None and hold.is_holding(side):
                        # 2026-12-09 用户要求：示教臂已在受力保持时就近回零——接管
                        # 现有回零通道（不 disable、不卸力），从当前保持位以设定
                        # 速度慢慢走到零位，不再"先卸力让它砸下来再重新使能"。
                        hold_arm=hold.arms[side]
                        token=hold_arm.get('token')
                        if token is None:raise ValueError('示教臂保持通道无效，请结束本轮后重试')
                        t.begin_home(token);self.tokens[side]=token
                        hold_target=hold_arm.get('target')
                        prev_effort=hold_arm.get('last_effort')
                        if isinstance(hold_target,list) and len(hold_target)==6 and all(isinstance(v,(int,float)) and math.isfinite(v) for v in hold_target):
                            g_effort=self._gravity_effort(side,hold_target,1.0)
                            if isinstance(prev_effort,(list,tuple)) and len(prev_effort)==6:
                                tau_prev_vec=list(prev_effort)
                            elif hold_arm.get('hold_gravity') is not None:
                                try:tau_prev_vec=hold._bounded_effort(hold_arm['hold_gravity'].static_effort(hold_target))
                                except Exception:tau_prev_vec=[0.0]*6
                            else:
                                tau_prev_vec=None
                            start_cmd=[]
                            for i,(j,q_hold) in enumerate(zip(rows,hold_target),1):
                                q_raw=j['raw_rad']
                                if abs(q_hold-q_raw)>.15:
                                    start_cmd.append(q_raw)
                                    continue
                                kp=40. if i<=4 else 12.
                                tau_new=g_effort[i-1] if g_effort is not None else 0.0
                                if tau_prev_vec is not None:
                                    q_cmd=q_hold+(tau_prev_vec[i-1]-tau_new)/kp
                                elif (q_hold-q_raw)*tau_new>0:
                                    shifted=q_hold-tau_new/kp
                                    lo,hi=min(q_raw,q_hold),max(q_raw,q_hold)
                                    q_cmd=max(lo,min(hi,shifted))
                                else:
                                    q_cmd=q_hold
                                start_cmd.append(max(q_raw-.14,min(q_raw+.14,q_cmd)))
                        else:
                            start_cmd=[j['raw_rad'] for j in rows]
                        del hold.arms[side]
                        a.update(phase='MOVING',_enable_at=now,_moving_at=now,_last_tick=now,
                                 command_raw_rad=start_cmd)
                    else:
                        a['adopted']=False
                        token=object();t.begin_home(token);self.tokens[side]=token
                        a.update(phase='ENABLING',_enable_at=now)
                        for i,q in enumerate(a['current_raw_rad'],1):
                            t.home_command(i,token,q,0.,0.);t.home_command(i,token)
                elif a['phase']=='ENABLING':
                    if all(j['status']==1 for j in rows):
                        # The arm was released before this return, so it may still be
                        # falling. Catch it where it is and hold before travelling.
                        a.update(phase='HOLDING',_hold_at=now,
                                 _hold_target=[j['raw_rad'] for j in rows],
                                 command_raw_rad=[j['raw_rad'] for j in rows])
                    elif now-a['_enable_at']>2:raise ValueError('未收到6电机使能确认')
                if a['phase'] in ('ENABLING','HOLDING','MOVING'):
                    dt=max(0.,min(.05,now-a['_last_tick']))
                    acceleration=min(1.,max(0.,now-a.get('_moving_at',now))/START_RAMP_S)
                    step=math.radians(self.session['spec']['speed_deg_s'])*dt*acceleration
                    # Take the gains up quickly: at this point the arm may be in free
                    # fall, and a slow ramp lets it drop out of tracking range.
                    ramp=1. if a.get('adopted') else min(1.,.4+max(0.,now-a['_enable_at'])/.3);token=self.tokens[side]
                    for i,(q,target) in enumerate(zip(a['current_raw_rad'],a['target_raw_rad']),1):
                        old=a['command_raw_rad'][i-1]
                        if a['phase']=='MOVING':
                            if abs(old-q)>.3:raise ValueError('实际位置偏离回零轨迹超过0.3rad')
                            command=old+max(-step,min(step,target-old))
                            lower=max(old-step,q-.15);upper=min(old+step,q+.15)
                            if lower>upper:raise ValueError('实际位置偏离允许跟踪范围，停止并卸力')
                            command=max(lower,min(upper,command))
                        else:
                            # Hold the pose the arm was caught at. Never chase the zero
                            # target while the servo is still taking over.
                            command=q if a['phase']=='ENABLING' else a['_hold_target'][i-1]
                            if abs(old-q)>.5:raise ValueError('示教臂未能保持，停止并卸力')
                        a['command_raw_rad'][i-1]=command
                    effort=self._gravity_effort(side,a['command_raw_rad'],1.0)
                    for i,command in enumerate(a['command_raw_rad'],1):
                        kp,kd=(40. if i<=4 else 12.)*ramp,(1. if i<=4 else .3)*ramp
                        if effort is None:t.home_command(i,token,command,kp,kd)
                        else:
                            try:t.home_command(i,token,command,kp,kd,torque_ff=effort[i-1])
                            except TypeError:t.home_command(i,token,command,kp,kd)
                    if a['phase']=='HOLDING':
                        settled=all(j['status']==1 and abs(j['raw_rad']-c)<=.07 and abs(j['velocity_rad_s'])<=.06
                                    for j,c in zip(rows,a['command_raw_rad']))
                        if settled:a.setdefault('_hold_settled',now)
                        else:a.pop('_hold_settled',None)
                        if a.get('_hold_settled') is not None and now-a['_hold_settled']>=.25:
                            a.update(phase='MOVING',_moving_at=now);a.pop('_hold_settled',None)
                        elif now-a['_hold_at']>4:raise ValueError('示教臂未能稳定保持，请托住后重试')
                    distance=max(abs(q-target) for q,target in zip(a['current_raw_rad'],a['target_raw_rad']))
                    a['progress']=min(99,max(0,round(100*(1-distance/max(.001,a['_initial_distance'])))))
                    command_reached=all(abs(q-target)<=1e-6 for q,target in zip(a['command_raw_rad'],a['target_raw_rad']))
                    if a['phase']=='MOVING' and command_reached and distance<=math.radians(2) and all(abs(j['velocity_rad_s'])<=.05 for j in rows):
                        a.setdefault('_settled_at',now)
                        if now-a['_settled_at']>=.6:
                            if self.session['spec'].get('after_return')=='hold':
                                hold=getattr(self.leader,'capture_hold',None)
                                if hold is not None and hold.is_holding(side) and hold.arms[side].get('token') is self.tokens.get(side):
                                    # The arm never left the hold lease; keep it as is.
                                    hold.arms[side].update(target=a['target_raw_rad'][:],began=now)
                                    self.tokens.pop(side,None)
                                else:
                                    self.leader.capture_hold.adopt(side,self.tokens.pop(side),a['target_raw_rad'])
                                a.update(phase='DONE',hold_confirmed=True,progress=100);self.finish_if_done()
                            else:a['phase']='RELEASING'
                    else:a.pop('_settled_at',None)
                a['_last_tick']=now
            except Exception as exc:
                if not self._hold_in_place(side+'：'+str(exc)):
                    self.request_release(side+'：'+str(exc))
            self.session['progress']=round(sum(a['progress'] for a in self.session['arms'].values())/len(self.session['arms']))
            self.persist()

    def transport_closed(self,side):
        with self.leader.lock:
            if not self.active or side not in self.session['arms']:return
            self.request_release('示教连接或服务关闭，已请求停止','INTERRUPTED')
            a=self.session['arms'][side];t=self.leader.arms[side]['transport'];token=self.tokens.pop(side,None)
            if token is not None:
                for i in range(1,7):
                    try:t.disable(i)
                    except Exception:pass
                t.end_home(token)
            a.update(phase='UNCERTAIN' if token else 'DONE',release_confirmed=token is None)
            self.finish_if_done()
