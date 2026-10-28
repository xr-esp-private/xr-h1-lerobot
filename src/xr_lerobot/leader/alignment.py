"""Guided manual movement observer. No transport or follower commands."""
import math
import time
import uuid
from .calibration import NAMES, JOINT_SEMANTICS
from .handheld import MOTOR_LAYOUT
from ..core import utc

def readiness(state,name):
    side=name.split('_')[0]
    by_name={j['name']:j for j in state['joints']}
    expected=[n for n in NAMES if n.startswith(side+'_')]
    observed=[name] if by_name.get(name,{}).get('raw_valid') else []
    missing=[n for n in expected if not by_name.get(n,{}).get('raw_valid')]
    target=by_name.get(name,{})
    blockers=[]
    if not observed:blockers.append(target.get('capture_reason') or name+'：等待新鲜反馈')
    elif not target.get('direction_capture_ready',target.get('capture_ready')):
        blockers.append(name+'：先保持当前位置约0.6秒，记录检测起点；其他轴不参与判断')
    return {'ready':not blockers,'reason':'；'.join(blockers),'observed_names':observed,'missing_names':missing}

class Alignment:
    def __init__(self,leader,clock=time.monotonic):
        self.leader=leader;self.clock=clock;self.session=None

    def start(self,name,confirmed):
        with self.leader.lock:
            self.leader.busy()
            if name not in NAMES or confirmed is not True:raise ValueError('请确认目标关节与提示的实际动作一致')
            state=self.leader.state()
            check=readiness(state,name)
            if not check['ready']:raise ValueError(check['reason'])
            if self.session and self.session['state']=='OBSERVING':raise ValueError('请先取消当前检测')
            side=name.split('_')[0]
            semantic=JOINT_SEMANTICS[name.rsplit('_',1)[1]]
            self.session={'id':uuid.uuid4().hex,'name':name,'state':'OBSERVING','started_at':utc(),
                'device_ids':{side:state['arms'][side]['device_id']},
                'leader_session_id':state['session_id'],
                'baseline':{j['name']:j['raw_rad'] for j in state['joints'] if j['name']==name},
                'baseline_raw_rad':next(j['raw_rad'] for j in state['joints'] if j['name']==name),
                'sample_cursor':next(j.get('received_monotonic',self.clock()) for j in state['joints'] if j['name']==name),
                'algorithm':'target-axis-first-excursion/v2','phase':'WAIT_MOVEMENT',
                'first_motion_direction':None,'peak_delta_rad':0.,'delta_deg':0.,
                'observed_names':check['observed_names'],'missing_names':check['missing_names'],'source_layout':state.get('source_layout',MOTOR_LAYOUT),
                'deadline':self.clock()+90,'positive_motion':semantic['endpoint_b']['label'],
                'message':'起点已记录。现在朝'+semantic['endpoint_b']['label']+'方向轻拖5–20°，在抬起/拨动后的位置停住约0.6秒，不要放回；只检查目标轴',
                'direction':None,'motion_sent':False,'physical_correspondence':'operator_confirmation_required',
                'scale_verified':False,'zero_pose_verified':False}
            return self.public()

    def public(self):
        if not self.session:return {'state':'IDLE','motion_sent':False}
        return {k:v for k,v in self.session.items() if k not in ('baseline','deadline','sample_cursor')}

    def check(self):
        with self.leader.lock:
            s=self.session
            if not s or s['state']!='OBSERVING':return self.public()
            if self.clock()>=s['deadline']:
                s.update(state='EXPIRED',message='检测超时，请重新开始');return self.public()
            state=self.leader.state()
            side=s['name'].split('_')[0]
            devices={side:state['arms'].get(side,{}).get('device_id')}
            if state['session_id']!=s['leader_session_id'] or devices!=s['device_ids']:
                s.update(state='FAILED',message='目标臂设备连接已变化，请重新检测');return self.public()
            rows={j['name']:j for j in state['joints']}
            target=rows[s['name']]
            if not target.get('raw_valid'):
                s.update(state='FAILED',message='目标轴反馈已过期或不是卸力状态，请重新检测');return self.public()
            # Consume the reader's full target-axis trajectory, not just the latest
            # browser poll. Raising then lowering between polls cannot flip direction.
            histories=getattr(self.leader,'history',None)
            if histories is not None:
                samples=[v for v in histories[s['name']] if v[0]>s['sample_cursor']]
            else:
                # Snapshot-only test/adapter sources; real USB Leader always has history.
                samples=[(self.clock(),target['raw_rad'],0.)]
            for at,raw,_ in samples:
                if histories is not None and at-s['sample_cursor']>.2:
                    s.update(state='FAILED',message='目标轴采样出现缺口，请重新开始检测');return self.public()
                s['sample_cursor']=at
                delta=raw-s['baseline'][s['name']]
                s.update(detected_axis=s['name'],delta_deg=math.degrees(delta),final_raw_rad=raw)
                if abs(delta)>math.radians(45):
                    s.update(state='FAILED',message='目标轴变化超过45°，请用5–20°的小幅动作重新检测');return self.public()
                if s['first_motion_direction'] is None and abs(delta)>=math.radians(5):
                    s.update(first_motion_direction=1 if delta>0 else -1,first_motion_delta_rad=delta,phase='HOLD')
                if s['first_motion_direction'] is not None:
                    projected=delta*s['first_motion_direction']
                    s['peak_delta_rad']=max(s['peak_delta_rad'],projected)
                    if projected<s['peak_delta_rad']-max(math.radians(3),s['peak_delta_rad']*.4):
                        s.update(state='FAILED',phase='RETURNED',message='识别完成前目标轴已回落或反向。请重新开始，按提示拖动后保持新位置，不要放回等待成功')
                        return self.public()
            if s['first_motion_direction'] is None:
                s['message']='起点已记录，等待目标轴变化至少5°；其他轴变化不影响本次检测'
                return self.public()
            if not target.get('direction_capture_ready',target.get('capture_ready')):
                s['message']='已记住首次有效拖动方向，请保持抬起/拨动后的位置约0.6秒；其他轴无需静止'
                return self.public()
            s.update(state='PASSED',phase='COMPLETE',direction=s['first_motion_direction'],
                message='已按目标轴首次有效拖动识别方向，现在可以放回。保存前确认实际动作符合提示',finished_at=utc())
            return self.public()

    def save(self,confirmed):
        with self.leader.lock:
            self.leader.busy();s=self.session
            if not s or s['state']!='PASSED' or confirmed is not True:raise ValueError('请先完成检测并确认实际拖动方向')
            state=self.leader.state()
            side=s['name'].split('_')[0]
            if state['session_id']!=s['leader_session_id'] or {side:state['arms'].get(side,{}).get('device_id')}!=s['device_ids']:
                raise ValueError('设备已更换，请重新检测')
            evidence={k:v for k,v in self.public().items() if k not in ('message',)}
            evidence['physical_motion_confirmed']=True
            side=s['name'].split('_')[0];c=self.leader.calibration
            if c.draft['devices'].get(side) not in (None,s['device_ids'][side]):raise ValueError('示教设备已更换，请新建草稿')
            c.draft['devices'][side]=s['device_ids'][side]
            row=c.draft['joints'].setdefault(s['name'],{})
            row['verified_direction']=s['direction'];row['direction_evidence']=evidence;c.save()
            s.update(state='SAVED',message='方向检测结果已保存；不会自动应用标定或发送动作')
            return self.public()

    def cancel(self):
        with self.leader.lock:
            if self.session and self.session['state'] in ('OBSERVING','PASSED'):
                self.session.update(state='CANCELLED',message='检测已取消')
            return self.public()
