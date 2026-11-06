"""Capture-only fixed-pose hold. Only Reader's USB owner thread transmits."""
import copy
import math
import time
from .handheld import HANDHELD_LAYOUT
from .homing import Homing


class CaptureHold:
    def __init__(self, leader, clock=time.monotonic):
        self.leader=leader; self.clock=clock; self.arms={}; self.error=None

    @property
    def active(self): return bool(self.arms)

    def owns(self, side): return side in self.arms

    def adopt(self,side,token,targets):
        # Transfer the existing home lease without a disable/re-enable gap.
        self.arms[side]={'phase':'HELD','target':targets[:],'token':token,'leased':True,'began':self.clock()-1}

    def public(self):
        with self.leader.lock:
            phases=[a['phase'] for a in self.arms.values()]
            state=('FAULT' if self.error else 'HELD' if phases and all(v=='HELD' for v in phases)
                   else 'RELEASED' if not phases else 'TRANSITION')
            return {'state':state,'error':self.error,'sides':{s:a['phase'] for s,a in self.arms.items()}}

    def hold(self):
        with self.leader.lock:
            if self.error: raise ValueError(self.error)
            if self.leader.home.active: raise ValueError('回零尚未完成')
            profile=self.leader.calibration.active
            if self.leader.layout!=HANDHELD_LAYOUT or not profile: raise ValueError('需要已标定的官方示教臂')
            # 2026-10-30 现场修正:不再"有任一侧保持就整体早退"——轮次故障时常
            # 留下只有一侧保持的半状态,早退使另一侧永远补不上,回HOME被"请先
            # 等待双方示教臂保持确认"永久卡死。改为逐侧补齐:已在保持的侧不动,
            # 缺失的侧按当前反馈锚定并保持。
            now=self.clock()
            for side in ('left','right'):
                if side in self.arms: continue
                arm=self.leader.arms.get(side,{})
                if not arm.get('connected') or not arm.get('confirmed') or arm.get('passive_only') or profile['devices'].get(side)!=arm.get('device_id'):
                    raise ValueError(side+'：示教USB连接或绑定失效')
                rows=[self.leader.samples.get(f'{side}_joint_{i}',{}) for i in range(1,7)]
                for i,j in enumerate(rows,1): Homing.guard_sample(j,now,initial=True,index=i)
                self.arms[side]={'phase':'PENDING','target':[j['raw_rad'] for j in rows], 'token':object(), 'leased':True,'began':now}
            return self.public()

    def hold_side(self,side):
        """单条示教：仅使能并保持一侧（另一侧状态不变）。"""
        if side not in ('left','right'):raise ValueError('请指定左臂或右臂')
        with self.leader.lock:
            if self.error: raise ValueError(self.error)
            if side in self.arms: return self.public()
            if self.leader.home.active: raise ValueError('回零尚未完成')
            profile=self.leader.calibration.active
            if self.leader.layout!=HANDHELD_LAYOUT or not profile: raise ValueError('需要已标定的官方示教臂')
            arm=self.leader.arms.get(side,{})
            if not arm.get('connected') or not arm.get('confirmed') or arm.get('passive_only') or profile['devices'].get(side)!=arm.get('device_id'):
                raise ValueError(side+'：示教USB连接或绑定失效')
            now=self.clock()
            rows=[self.leader.samples.get(f'{side}_joint_{i}',{}) for i in range(1,7)]
            for i,j in enumerate(rows,1): Homing.guard_sample(j,now,initial=True,index=i)
            self.arms[side]={'phase':'PENDING','target':[j['raw_rad'] for j in rows], 'token':object(), 'began':now}
            return self.public()

    def release_side(self,side):
        """单条示教：仅卸力一侧（另一侧保持不变）。"""
        if side not in ('left','right'):raise ValueError('请指定左臂或右臂')
        with self.leader.lock:
            if self.error: raise ValueError(self.error)
            arm=self.arms.get(side)
            if not arm: return self.public()
            if arm['phase']!='HELD': raise ValueError(side+'侧尚未保持确认，请稍候再切换')
            arm.update(phase='RELEASING',release_at=self.clock())

    def release(self):
        with self.leader.lock:
            if self.error: raise ValueError('保持故障，请托住示教臂后人工检查：'+self.error)
            for a in self.arms.values():
                if a['phase']!='HELD': raise ValueError('请等待双方保持确认')
            for a in self.arms.values(): a.update(phase='RELEASING',release_at=self.clock())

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

    def cancel_return(self,clear_error=False):
        with self.leader.lock:
            for side,a in self.arms.items():
                # FAULT侧一并恢复:回放超时/故障被上层就地取消后,该侧要能重新
                # 受力保持继续本轮,不能永远停在FAULT卡死后续切换/结束。
                if a['phase'] not in ('RETURNING','FAULT'):continue
                a.update(phase='HELD');a.pop('goal',None)
                rows=[self.leader.samples.get(f'{side}_joint_{i}',{}) for i in range(1,7)]
                if all(isinstance(j.get('raw_rad'),(int,float)) and math.isfinite(j['raw_rad']) and 0<=self.clock()-j.get('received_monotonic',-1)<=.2 for j in rows):
                    a['target']=[j['raw_rad'] for j in rows]
            if clear_error:self.error=None  # 恢复性取消：就地保持是有效状态，清掉故障显示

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

    def tick(self, side):
        with self.leader.lock:
            a=self.arms.get(side)
            if not a or self.error: return
            now=self.clock(); arm=self.leader.arms[side]; transport=arm['transport']
            try:
                if not arm.get('connected'): raise ValueError('串口已断开')
                rows=[self.leader.samples.get(f'{side}_joint_{i}',{}) for i in range(1,7)]
                for i,j in enumerate(rows,1): Homing.guard_sample(j,now,index=i)
                # 2026-10-28 用户要求:回放(RETURNING)允许执行偏差——不暂停等执行、
                # 也不触发漂移FAULT。2026-10-29 现场修正:卸力(RELEASING)阶段同样
                # 豁免——力矩渐降手臂下坠是卸力的预期过程(操作者托住),此前下坠
                # >0.15rad被判"保持位置漂移超限"FAULT,把卸力流程杀死并报
                # "卸力确认超时"。纯受力保持阶段的漂移保护保留。
                if a['phase'] not in ('RETURNING','RELEASING') and any(abs(j['raw_rad']-q)>.15 for j,q in zip(rows,a['target'])): raise ValueError('保持位置漂移超限，请托住示教臂')
                if now<a.get('next',0): return
                a['next']=now+.02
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
                        step=math.radians(5)*dt*min(1.,max(0,now-a['return_at']))
                        desired=a['goal']
                    a['target']=[q+max(-step,min(step,d-q)) for q,d in zip(a['target'],desired)]
                    if not a.get('period') and all(abs(g-q)<1e-6 for g,q in zip(a['goal'],a['target'])) and a.get('path') is not None and a['wp']+1<len(a['path']):
                        a['wp']+=1;a['goal']=a['path'][a['wp']]  # 当前途经点到达，推进下一点
                    a['last_step']=now
                if a['phase']=='PENDING':
                    transport.begin_home(a['token']); a['leased']=True; a['phase']='ENABLING'; a['began']=now
                    for i,q in enumerate(a['target'],1):
                        transport.home_command(i,a['token'],q,0.,0.); transport.home_command(i,a['token'])
                releasing=a['phase']=='RELEASING'
                ramp=max(0.,1-(now-a['release_at'])/(a.get('release_ramp') or .5)) if releasing else min(1.,(now-a['began'])/.5)
                for i,q in enumerate(a['target'],1):
                    transport.home_command(i,a['token'],q,(40. if i<=4 else 12.)*ramp,(1. if i<=4 else .3)*ramp)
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
                        if now-a['settled']>=(.3 if strict else 2.): a['phase']='HELD'
                    else: a.pop('settled',None)
            except Exception as exc:
                # Do not blindly disable a suspended arm on a hold fault.
                self.error=side+'：'+str(exc); a['phase']='FAULT'

    def closed(self, side):
        with self.leader.lock:
            if side in self.arms:
                self.error=side+'：串口断开，无法确认保持，请立即托住示教臂'
                self.arms[side]['phase']='FAULT'
