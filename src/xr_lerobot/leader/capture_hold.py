"""Capture-only fixed-pose hold and official leader zero-gravity compensation.

Only Reader's USB owner thread transmits.
"""
import copy
import math
import time
from .gravity import TORQUE_LIMITS_NM
from .handheld import HANDHELD_LAYOUT
from .homing import Homing
from .official_gravity import OfficialGravity, PERIOD_S


class CaptureHold:
    def __init__(self, leader, clock=time.monotonic):
        self.leader=leader; self.clock=clock; self.arms={}; self.error=None

    @property
    def gravity_available(self):
        return self.leader.layout == HANDHELD_LAYOUT

    @property
    def active(self): return bool(self.arms)

    def owns(self, side): return side in self.arms

    def is_holding(self, side):
        a=self.arms.get(side)
        return bool(a and a['phase'] in ('PENDING','ENABLING','HELD','RETURNING'))

    def holding_sides(self):
        return {side for side in ('left','right') if self.is_holding(side)}

    def is_free(self, side):
        a=self.arms.get(side)
        return not a or a['phase']=='GRAVITY_COMPENSATION'

    def adopt(self,side,token,targets):
        # Transfer the existing home lease without a disable/re-enable gap.
        self.arms[side]={'phase':'HELD','target':targets[:],'token':token,'leased':True,'began':self.clock()-1}
        # 2026-12-09：接管后的保持同样叠加静态重力前馈，否则停在抬起位置的臂
        # 只靠 Kp 撑着会慢慢下沉。
        try:
            gravity=OfficialGravity(side)
            effort=self._bounded_effort(gravity.static_effort(targets))
            self.arms[side].update(hold_gravity=gravity,hold_from=effort,last_effort=effort)
        except Exception:
            pass

    def adopt_enabled(self, side):
        """Adopt already-enabled healthy motors into HELD without disabling them."""
        with self.leader.lock:
            if (side not in ('left', 'right') or self.error or not self.gravity_available
                    or self.leader.home.active or side in self.arms):
                return False
            arm = self.leader.arms.get(side, {})
            if not arm.get('connected') or not arm.get('confirmed') or arm.get('passive_only'):
                return False
            transport = arm.get('transport')
            if transport is None:
                return False
            rows = [self.leader.samples.get(f'{side}_joint_{i}', {}) for i in range(1, 7)]
            now = self.clock()
            for i, row in enumerate(rows, 1):
                if row.get('status') != 1:
                    return False
                try:
                    Homing.guard_sample(row, now, initial=False, index=i, torque_limit=12. if i <= 4 else 4.)
                except ValueError:
                    return False
            positions = [row['raw_rad'] for row in rows]
            gravity = OfficialGravity(side)
            effort = self._bounded_effort(gravity.static_effort(positions))
            targets = []
            for i, (row, q, tau_g) in enumerate(zip(rows, positions, effort), 1):
                kp = 40. if i <= 4 else 12.
                measured_tau = row['torque_nm']
                if abs(row['velocity_rad_s']) <= 0.1 and abs(measured_tau) >= 0.05:
                    delta = max(-0.08, min(0.08, (measured_tau - tau_g) / kp))
                else:
                    delta = 0.0
                targets.append(q + delta)
            # 零重力或上一轮保持留下的通道还在时直接沿用，不能先卸力再重使能。
            token = getattr(transport, '_home_token', None)
            created = token is None
            if created:
                token = object()
                try:
                    transport.begin_home(token)
                except Exception:
                    return False
            state = {
                'phase': 'HELD',
                'target': targets,
                'token': token,
                'leased': True,
                'began': now - 1,
                'next': now + .02,
                'hold_gravity': gravity,
                'hold_from': effort,
                'last_effort': effort,
            }
            try:
                self._position_commands(transport, state, 1.0, effort)
            except Exception:
                if created:
                    try:
                        transport.end_home(token)
                    except Exception:
                        pass
                return False
            self.arms[side] = state
            return True

    def public(self):
        with self.leader.lock:
            phases=[a['phase'] for a in self.arms.values()]
            state=('FAULT' if self.error else 'HELD' if phases and all(v=='HELD' for v in phases)
                   else 'GRAVITY_COMPENSATION' if phases and all(v=='GRAVITY_COMPENSATION' for v in phases)
                   else 'RELEASED' if not phases else 'TRANSITION')
            return {'state':state,'error':self.error,'sides':{s:a['phase'] for s,a in self.arms.items()},
                    'gravity_available':self.gravity_available}

    def hold(self):
        return self._hold_arms(('left', 'right'))

    def hold_side(self, side):
        return self._hold_arms((side,))

    def _hold_arms(self, sides):
        with self.leader.lock:
            if self.error:
                raise ValueError(self.error)
            if self.leader.home.active:
                raise ValueError('回零尚未完成')
            if not self.gravity_available:
                raise ValueError('需要官方手持示教臂')
            now = self.clock()
            transitions = {}
            for side in sides:
                if side not in ('left', 'right'):
                    raise ValueError('请指定左臂或右臂')
                existing = self.arms.get(side)
                if existing and existing['phase'] not in ('GRAVITY_ENTERING', 'GRAVITY_COMPENSATION'):
                    continue
                arm = self.leader.arms.get(side, {})
                if not arm.get('connected') or not arm.get('confirmed') or arm.get('passive_only'):
                    raise ValueError(side+'：示教USB连接不可用')
                rows = [self.leader.samples.get(f'{side}_joint_{i}', {}) for i in range(1, 7)]
                # 零重力或已受力时 status=1 是正常使能。会话没登记这条臂时直接接管，
                # 不能要求先卸力，否则轨迹测试会报电机状态异常。
                if existing is None and all(row.get('status') == 1 for row in rows):
                    if self.adopt_enabled(side):
                        continue
                    for i, row in enumerate(rows, 1):
                        Homing.guard_sample(row, now, initial=False, index=i,
                                            torque_limit=12. if i <= 4 else 4.)
                    raise ValueError(side+'：已使能示教臂无法接管，请托住后重试')
                for i, row in enumerate(rows, 1):
                    limit = (12. if i <= 4 else 4.) if existing else None
                    Homing.guard_sample(row, now, initial=existing is None, index=i, torque_limit=limit)
                transitions[side] = (existing, [row['raw_rad'] for row in rows])

            for side, (existing, positions) in transitions.items():
                if existing:
                    existing.update(phase='ENABLING', target=positions, began=now, next=now,
                                    hold_gravity=existing['gravity'],
                                    hold_from=existing.get('last_effort', (0.,)*6))
                    existing.pop('settled', None)
                else:
                    self.arms[side] = dict(phase='PENDING', target=positions, token=object(), began=now)
            return self.public()

    def gravity_comp_side(self, side):
        """Enter zero gravity at the current pose and retain the USB lease."""
        return self.gravity_comp((side,))

    def gravity_comp(self, sides=('left', 'right')):
        with self.leader.lock:
            if self.error:
                raise ValueError(self.error)
            if self.leader.home.active:
                raise ValueError('回零尚未完成')
            if not self.gravity_available:
                raise ValueError('需要官方手持示教臂')

            now = self.clock()
            transitions = {}
            for side in sides:
                if side not in ('left', 'right'):
                    raise ValueError('请指定左臂或右臂')
                existing = self.arms.get(side)
                if existing and existing['phase'] in ('GRAVITY_ENTERING', 'GRAVITY_COMPENSATION'):
                    continue
                if existing and existing['phase'] != 'HELD':
                    raise ValueError(side+'侧尚未保持确认，请稍候再切换零重力')
                arm = self.leader.arms.get(side, {})
                if not arm.get('connected') or not arm.get('confirmed') or arm.get('passive_only'):
                    raise ValueError(side+'：示教USB连接不可用')
                rows = [self.leader.samples.get(f'{side}_joint_{i}', {}) for i in range(1, 7)]
                for i, row in enumerate(rows, 1):
                    limit = (12. if i <= 4 else 4.) if existing else None
                    Homing.guard_sample(row, now, initial=existing is None, index=i, torque_limit=limit)
                transitions[side] = (existing, [row['raw_rad'] for row in rows])

            for side, (existing, positions) in transitions.items():
                state = dict(target=positions, gravity_at=now, next=now, gravity=OfficialGravity(side))
                if existing:
                    state['target'] = existing['target']
                    existing.update(state, phase='GRAVITY_ENTERING',
                                    gravity_from=existing.get('last_effort', (0.,)*6))
                    existing.pop('last_gravity_at', None)
                    existing.pop('settled', None)
                else:
                    self.arms[side] = dict(state, phase='GRAVITY_PENDING', token=object(), began=now)
            return self.public()

    def release_side(self,side):
        """单条示教：仅卸力一侧（另一侧保持不变）。"""
        if side not in ('left','right'):raise ValueError('请指定左臂或右臂')
        with self.leader.lock:
            if self.error: raise ValueError(self.error)
            arm=self.arms.get(side)
            if not arm: return self.public()
            if arm['phase'] not in ('HELD','GRAVITY_COMPENSATION'): raise ValueError(side+'侧尚未保持确认，请稍候再切换')
            now=self.clock()
            if arm['phase']=='GRAVITY_COMPENSATION':
                rows=[self.leader.samples.get(f'{side}_joint_{i}',{}) for i in range(1,7)]
                if all(isinstance(j.get('raw_rad'),(int,float)) and math.isfinite(j['raw_rad']) for j in rows):
                    arm['target']=[j['raw_rad'] for j in rows]
            arm.update(phase='RELEASING',release_at=now)

    def release(self):
        with self.leader.lock:
            if self.error: raise ValueError('保持故障，请托住示教臂后人工检查：'+self.error)
            for a in self.arms.values():
                if a['phase'] not in ('HELD','GRAVITY_COMPENSATION'): raise ValueError('请等待双方保持确认')
            now=self.clock()
            for side,a in self.arms.items():
                if a['phase']=='GRAVITY_COMPENSATION':
                    rows=[self.leader.samples.get(f'{side}_joint_{i}',{}) for i in range(1,7)]
                    if all(isinstance(j.get('raw_rad'),(int,float)) and math.isfinite(j['raw_rad']) for j in rows):
                        a['target']=[j['raw_rad'] for j in rows]
                a.update(phase='RELEASING',release_at=now)

    def return_to(self,pose):
        """Move only to a coordinator-validated recorded pose, keeping USB leases."""
        with self.leader.lock:
            if self.error or set(self.arms)!={'left','right'} or any(a['phase']!='HELD' for a in self.arms.values()):
                raise ValueError('请先等待双方示教臂保持确认')
            now=self.clock();goals={}
            for side,a in self.arms.items():
                q=pose['raw_motor_rad'][side]
                if len(q)!=6 or any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or abs(v)>12.5 for v in q):raise ValueError('起始姿态编码器目标无效')
                if max(abs(x-y) for x,y in zip(q,a['target']))>math.pi:raise ValueError('距离起始姿态超过180°，请先手动靠近')
                goals[side]=q[:]
            for side,a in self.arms.items():
                distance=max(abs(x-y) for x,y in zip(goals[side],a['target']))
                a.update(phase='RETURNING',goal=goals[side],return_at=now,last_step=now,deadline=now+distance/math.radians(5)+45)
                a.pop('settled',None)

    def return_to_waypoints(self,paths,period=None,periods=None):
        """按演示轨迹回放途经点；paths={side:[[6],...]}。period=录制节拍时
        为"倒带播放"模式(2026-10-28 用户要求):按录制节奏从后往前播放,
        限速30°/s兜底;允许执行偏差,电机跟不上不暂停(2026-10-28 用户要求,
        不能因偏差卡死流程),仅末点整定;None=旧匀速5°/s护送。"""
        with self.leader.lock:
            if self.error:raise ValueError(self.error)
            if set(self.arms)!={'left','right'} or any(a['phase']!='HELD' for a in self.arms.values()):
                raise ValueError('请先等待双方示教臂保持确认')
            now=self.clock()
            for side,raw in paths.items():
                goals=[list(w) for w in raw if len(w)==6 and all(isinstance(v,(int,float)) and math.isfinite(v) and abs(v)<=12.5 for v in w)]
                if len(goals)<2:raise ValueError(side+'：轨迹数据无效')
                chain=[self.arms[side]['target']]+goals
                for a,b in zip(chain,chain[1:]):
                    if max(abs(x-y) for x,y in zip(a,b))>math.pi:raise ValueError(side+'：距离轨迹超过180°，请先手动靠近')
                total=sum(max(abs(x-y) for x,y in zip(a,b)) for a,b in zip(chain,chain[1:]))
                pace=(periods or {}).get(side) or period  # 2026-10-29:双侧同步节拍
                a=self.arms[side]
                a.update(phase='RETURNING',path=goals,wp=0,goal=goals[0],
                    return_at=now,last_step=now,deadline=now+total/math.radians(5)+45,
                    **({'period':pace} if pace else {}))
                a.pop('settled',None)
                a.pop('mirror_goal',None)
                a.pop('mirror_pace',None)

    def set_mirror_goal(self, side, target):
        """Hold this arm on the live mirror of the arm being dragged."""
        if side not in ('left','right'):return False
        if (len(target)!=6 or any(isinstance(v,bool) or not isinstance(v,(int,float))
                                  or not math.isfinite(v) or abs(v)>12.5 for v in target)):
            return False
        with self.leader.lock:
            arm=self.arms.get(side)
            if not arm or arm['phase']!='HELD':return False
            if max(abs(a-b) for a,b in zip(target, arm['target']))>math.pi:return False
            arm['mirror_goal']=[float(v) for v in target]
            return True

    def clear_mirror_goals(self):
        with self.leader.lock:
            for arm in self.arms.values():
                arm.pop('mirror_goal',None)

    def mirroring_sides(self):
        with self.leader.lock:
            return [side for side, arm in self.arms.items() if arm.get('mirror_goal')]

    def move_side_to(self, side, goal):
        """Slew one held arm to a pose. The other arm stays where it is."""
        if side not in ('left','right'):raise ValueError('请指定左臂或右臂')
        with self.leader.lock:
            if self.error:raise ValueError(self.error)
            arm=self.arms.get(side)
            if not arm or arm['phase']!='HELD':raise ValueError('请先等待该侧示教臂保持确认')
            if (len(goal)!=6 or any(isinstance(v,bool) or not isinstance(v,(int,float))
                                    or not math.isfinite(v) or abs(v)>12.5 for v in goal)):
                raise ValueError('镜像目标无效')
            if max(abs(a-b) for a,b in zip(goal, arm['target']))>math.pi:
                raise ValueError('距离镜像姿态超过180°，请先手动靠近')
            now=self.clock()
            distance=max(abs(a-b) for a,b in zip(goal, arm['target']))
            arm.pop('mirror_goal',None)
            arm.update(phase='RETURNING',goal=[float(v) for v in goal],return_at=now,last_step=now,
                       deadline=now+distance/math.radians(30)+45,mirror_pace=True)
            arm.pop('settled',None)
            arm.pop('path',None)
            arm.pop('period',None)
            arm.pop('wp',None)

    def cancel_return(self,clear_error=False):
        with self.leader.lock:
            now=self.clock()
            for side,a in list(self.arms.items()):
                a.pop('mirror_goal',None)
                if a['phase']=='GRAVITY_PENDING' and not a.get('leased'):
                    del self.arms[side]
                    continue
                rows=[self.leader.samples.get(f'{side}_joint_{i}',{}) for i in range(1,7)]
                fresh=all(isinstance(j.get('raw_rad'),(int,float)) and math.isfinite(j['raw_rad'])
                          and 0<=now-j.get('received_monotonic',-1)<=.2 for j in rows)
                if a['phase'] in ('GRAVITY_ENTERING','GRAVITY_COMPENSATION','GRAVITY_PENDING'):
                    positions=[j['raw_rad'] for j in rows] if fresh else list(a['target'])
                    a.update(phase='ENABLING',target=positions,began=now,next=now,
                             hold_gravity=a.get('gravity'),hold_from=a.get('last_effort',(0.,)*6))
                    a.pop('settled',None)
                    a.pop('goal',None)
                    continue
                # FAULT侧一并恢复:回放超时/故障被上层就地取消后,该侧要能重新
                # 受力保持继续本轮,不能永远停在FAULT卡死后续切换/结束。
                if a['phase'] not in ('RETURNING','FAULT'):continue
                a.update(phase='HELD');a.pop('goal',None)
                if fresh:
                    a['target']=[j['raw_rad'] for j in rows]
            if clear_error:self.error=None  # 恢复性取消：就地保持是有效状态，清掉故障显示

    def cancel_release(self):
        """Stop a slow release while the motors are still enabled."""
        with self.leader.lock:
            now = self.clock()
            for side, arm in self.arms.items():
                if arm['phase'] != 'RELEASING' or 'disabled_at' in arm:
                    continue
                rows = [self.leader.samples.get(f'{side}_joint_{i}', {}) for i in range(1,7)]
                if all(isinstance(j.get('raw_rad'),(int,float)) and math.isfinite(j['raw_rad'])
                       and 0<=now-j.get('received_monotonic',-1)<=.2 for j in rows):
                    arm['target'] = [j['raw_rad'] for j in rows]
                arm.update(phase='ENABLING', began=now-.5, next=now)
                arm.pop('settled', None)
                arm.pop('release_effort', None)

    def discard_disconnected(self):
        """After explicit support confirmation, retire dead USB leases only.

        This cannot confirm physical motor disable; return affected sides.
        """
        with self.leader.lock:
            dropped=[]
            for side,a in list(self.arms.items()):
                device=self.leader.arms.get(side,{})
                if device.get('connected'):continue
                transport=device.get('transport')
                if transport:transport.end_home(a['token'])
                del self.arms[side];dropped.append(side)
            if dropped and not any(a['phase']=='FAULT' for a in self.arms.values()):self.error=None
            return dropped

    def supported_release(self):
        with self.leader.lock:
            now=self.clock()
            for side,a in list(self.arms.items()):
                if not self.leader.arms.get(side,{}).get('connected'):
                    self.leader.arms.get(side,{}).get('transport').end_home(a['token'])
                    del self.arms[side]
                    continue
                rows=[self.leader.samples.get(f'{side}_joint_{i}',{}) for i in range(1,7)]
                for i,j in enumerate(rows,1):Homing.guard_sample(j,now,index=i)
            self.error=None
            for side,a in self.arms.items():
                a.update(phase='RELEASING',release_at=now,target=[self.leader.samples[f'{side}_joint_{i}']['raw_rad'] for i in range(1,7)])

    def release_slow(self,side):
        """卸力专用(2026-10-29 拆分):单侧慢速卸力——锚定当前实际位置、力矩
        约2秒渐降后失能。与supported_release的区别:一次只放一侧且更慢,配合
        "先沿轨迹回安全位再卸力"的受控卸力流程(左→右依次)。"""
        if side not in ('left','right'):raise ValueError('请指定左臂或右臂')
        with self.leader.lock:
            a=self.arms.get(side)
            if not a:return
            rows=[self.leader.samples.get(f'{side}_joint_{i}',{}) for i in range(1,7)]
            if all(isinstance(j.get('raw_rad'),(int,float)) and math.isfinite(j['raw_rad']) for j in rows):
                a['target']=[j['raw_rad'] for j in rows]
            a.update(phase='RELEASING',release_at=self.clock(),release_ramp=2.0)

    @staticmethod
    def _bounded_effort(values):
        return [max(-limit, min(limit, tau)) for tau, limit in zip(values, TORQUE_LIMITS_NM)]

    @staticmethod
    def _position_commands(transport, arm, gain, effort=None):
        for i, q in enumerate(arm['target'], 1):
            kp = (40. if i <= 4 else 12.) * gain
            kd = (1. if i <= 4 else .3) * gain
            if effort is None:
                transport.home_command(i, arm['token'], q, kp, kd)
            else:
                try:
                    transport.home_command(i, arm['token'], q, kp, kd, torque_ff=effort[i-1])
                except TypeError:
                    transport.home_command(i, arm['token'], q, kp, kd)

    def _gravity_tick(self, arm, side, transport, rows, now):
        if now-arm['began'] > 2 and not all(row['status'] == 1 for row in rows):
            raise ValueError('未确认零重力使能')
        positions = [row['raw_rad'] for row in rows]
        if now - arm.get('last_gravity_at', now) > 2.5 * PERIOD_S:
            arm['gravity'] = OfficialGravity(side)
        arm['last_gravity_at'] = now
        effort = self._bounded_effort(arm['gravity'].step(positions))
        blend = min(1., (now-arm['gravity_at'])/.15)
        if arm['phase'] == 'GRAVITY_ENTERING':
            effort = [start + blend*(tau-start) for start, tau in zip(arm['gravity_from'], effort)]
            if blend < 1. or not all(row['status'] == 1 for row in rows):
                self._position_commands(transport, arm, 1.-blend, effort)
                arm['last_effort'] = effort
                return
            arm['phase'] = 'GRAVITY_COMPENSATION'
        else:
            # Only a cold entry from a disabled state uses the initial torque ramp.
            effort = [tau*min(1., .2+blend) for tau in effort]
        arm['target'] = positions
        for i, tau in enumerate(effort, 1):
            transport.gravity_command(i, arm['token'], 0., tau)
        arm['last_effort'] = effort

    def tick(self, side):
        with self.leader.lock:
            a=self.arms.get(side)
            if not a or self.error: return
            now=self.clock(); arm=self.leader.arms[side]; transport=arm['transport']
            try:
                if not arm.get('connected'): raise ValueError('串口已断开')
                rows=[self.leader.samples.get(f'{side}_joint_{i}',{}) for i in range(1,7)]
                # Homing keeps 5/1.5 N·m. A raised shoulder already needs about 4 N·m,
                # so hold, replay and in-place release use a higher stall cutoff.
                for i,j in enumerate(rows,1):
                    Homing.guard_sample(j,now,index=i,torque_limit=12. if i<=4 else 4.)
                due = a.get('next', 0.)
                if now < due:
                    return
                if a['phase'] in ('GRAVITY_PENDING', 'GRAVITY_ENTERING', 'GRAVITY_COMPENSATION'):
                    # Keep the nominal 100 Hz schedule without replaying missed sends.
                    a['next'] = due + PERIOD_S if now - due < PERIOD_S else now + PERIOD_S
                else:
                    a['next'] = now + .02
                if a['phase']=='RETURNING':
                    if now>=a['deadline']:raise ValueError('返回起始姿态超时')
                    dt=min(.05,max(0.,now-a['last_step']))
                    if a.get('period'):
                        # 倒带播放:目标=相邻记录点按时间线性插值(50Hz连续推进),
                        # 30°/s限速兜底,按录制节拍推进不因执行偏差暂停——平滑不跳台阶。
                        step=math.radians(30)*dt
                        played=now-a['return_at']
                        pos=played/a['period'];i0=min(int(pos),len(a['path'])-1)
                        if i0!=a['wp']:a['wp']=i0;a['goal']=a['path'][i0]
                        if i0+1<len(a['path']):
                            frac=pos-i0;p0=a['path'][i0];p1=a['path'][i0+1]
                            desired=[u+frac*(v-u) for u,v in zip(p0,p1)]
                        else:desired=a['path'][-1]
                    else:
                        pace=math.radians(30) if a.get('mirror_pace') else math.radians(5)
                        step=pace*dt*min(1.,max(0,now-a['return_at']))
                        desired=a['goal']
                    a['target']=[q+max(-step,min(step,d-q)) for q,d in zip(a['target'],desired)]
                    if not a.get('period') and all(abs(g-q)<1e-6 for g,q in zip(a['goal'],a['target'])) and a.get('path') is not None and a['wp']+1<len(a['path']):
                        a['wp']+=1;a['goal']=a['path'][a['wp']]  # 当前途经点到达，推进下一点
                    a['last_step']=now
                if a['phase']=='HELD' and a.get('mirror_goal'):
                    goal=a['mirror_goal']
                    gap=max(abs(d-q) for q,d in zip(a['target'],goal))
                    if gap>.35:
                        dt=min(.05,max(0.,now-a.get('mirror_step',now)))
                        step=math.radians(30)*dt
                        a['target']=[q+max(-step,min(step,d-q)) for q,d in zip(a['target'],goal)]
                    else:
                        a['target']=[float(v) for v in goal]
                    a['mirror_step']=now
                if a['phase']=='GRAVITY_PENDING':
                    transport.begin_home(a['token']); a['leased']=True; a['phase']='GRAVITY_COMPENSATION'; a['began']=now; a['gravity_at']=now
                    for i,q in enumerate(a['target'],1):
                        transport.home_command(i,a['token'],q,0.,0.); transport.home_command(i,a['token'])
                if a['phase'] in ('GRAVITY_ENTERING', 'GRAVITY_COMPENSATION'):
                    self._gravity_tick(a, side, transport, rows, now)
                    return
                if a['phase']=='PENDING':
                    transport.begin_home(a['token']); a['leased']=True; a['phase']='ENABLING'; a['began']=now
                    for i,q in enumerate(a['target'],1):
                        transport.home_command(i,a['token'],q,0.,0.); transport.home_command(i,a['token'])
                releasing=a['phase']=='RELEASING'
                ramp=max(0.,1-(now-a['release_at'])/(a.get('release_ramp') or .5)) if releasing else min(1.,(now-a['began'])/.5)
                effort = None
                if releasing and 'last_effort' in a:
                    a.setdefault('release_effort', a['last_effort'])
                    effort = [ramp*tau for tau in a['release_effort']]
                elif a.get('hold_gravity'):
                    target_effort = self._bounded_effort(a['hold_gravity'].static_effort(a['target']))
                    effort = [start + ramp*(tau-start) for start, tau in zip(a['hold_from'], target_effort)]
                self._position_commands(transport, a, ramp, effort)
                if effort is not None:
                    a['last_effort'] = effort
                if releasing and ramp==0:
                    if 'disabled_at' not in a:
                        for i in range(1,7): transport.disable(i)
                        a['disabled_at']=now
                    if all(j['status']==0 and j['received_monotonic']>a['disabled_at'] for j in rows):
                        transport.end_home(a['token']); del self.arms[side]
                    elif now-a['disabled_at']>2: raise ValueError('未确认卸力，请保持支撑')
                elif not releasing:
                    if now-a['began']>2 and not all(j['status']==1 for j in rows): raise ValueError('未确认保持使能')
                    # 2026-10-29 根因修复:整定只允许发生在最后一个途经点。轨迹
                    # 录制末尾有自然静止段,反向回放从静止端起步时目标在首个途经
                    # 点即满足"到位+静止0.3s",旧条件0.5s内误判回放完成——双臂
                    # 零移动零报错,表现为"回安全位不动"。
                    last_wp=a.get('path') is None or a['wp']>=len(a['path'])-1
                    reached=a['phase']!='RETURNING' or (last_wp and all(abs(q-g)<1e-6 for q,g in zip(a['target'],a['goal'])))
                    # 2026-10-29 现场修正:宽松整定——严格0.06/静止0.3s,或
                    # 0.15内静止2s(弱臂稳态误差到不了0.06时不再卡到超时FAULT,
                    # 全部按钮灰死等80s)。
                    strict=all(j['status']==1 and abs(j['raw_rad']-q)<.06 and abs(j['velocity_rad_s'])<.05 for j,q in zip(rows,a['target']))
                    loose=all(j['status']==1 and abs(j['raw_rad']-q)<.15 and abs(j['velocity_rad_s'])<.02 for j,q in zip(rows,a['target']))
                    if reached and ramp==1 and (strict or loose):
                        a.setdefault('settled',now)
                        if now-a['settled']>=(.3 if strict else 2.):
                            a['phase']='HELD'
                            a.pop('mirror_pace',None)
                    else: a.pop('settled',None)
            except Exception as exc:
                # Do not blindly disable a suspended arm on a hold fault.
                self.error=side+'：'+str(exc); a['phase']='FAULT'

    def closed(self, side):
        with self.leader.lock:
            if side in self.arms:
                self.error=side+'：串口断开，无法确认保持，请立即托住示教臂'
                self.arms[side]['phase']='FAULT'
