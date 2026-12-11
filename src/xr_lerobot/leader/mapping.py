"""Full H1 target contract with explicit, session-frozen optional J7 inputs."""
import math
from ..action_adapter import JOINT_NAMES as NAMES

J7 = [n for n in NAMES if n.endswith('_7')]


def held_names(mapping):
    rows=mapping.get('joints',[])
    if not isinstance(rows,list) or len(rows)!=14 or any(not isinstance(v,dict) for v in rows):
        raise ValueError('映射需一一对应14个关节')
    if {v.get('source') for v in rows}!=set(NAMES) or {v.get('target') for v in rows}!=set(NAMES):
        raise ValueError('映射需一一对应14个关节')
    held=[]
    for row in rows:
        mode=row.get('mode','mapped')
        if mode not in ('mapped','hold'):raise ValueError('映射模式错误')
        if mode=='hold':
            if row['source'] not in J7 or row['source']!=row['target']:raise ValueError('仅同名J7支持保持整机位置')
            held.append(row['target'])
        ratio,offset=row.get('ratio',1),row.get('offset_rad',0)
        if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in (ratio,offset)) or not 0<ratio<=10:
            raise ValueError('映射比例需为0–10内的正数，偏移需有限')
    return [n for n in NAMES if n in held]


def required_names(mapping):return [n for n in NAMES if n not in held_names(mapping)]


def capture_pose_errors(leader,robot):
    """Preparation homes motors only; the operator aligns passive inputs later."""
    a=source_vector(leader,[]);b=source_vector(robot,[])
    return [f'{n} 差{math.degrees(abs(x-y)):.1f}°' for n,x,y in zip(NAMES,a,b)
            if n not in J7 and abs(x-y)>.1]


def source_vector(values,held):
    if not isinstance(held,list) or any(not isinstance(n,str) or n not in J7 for n in held) or len(set(held))!=len(held):raise ValueError('保持关节合同错误')
    if not isinstance(values,list) or len(values)!=14:raise ValueError('需要完整14维输入槽位')
    result=[]
    for n,v in zip(NAMES,values):
        if n in held and v is None:result.append(None);continue
        if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v):raise ValueError('输入角度需要有限数值')
        result.append(v)
    return result


def preview(state,mapping,hold_positions=None):
    held=held_names(mapping)
    names=state.get('joint_names',[])
    if not isinstance(names,list) or len(names)!=14 or len(set(names))!=14 or set(names)!=set(NAMES):raise ValueError('关节合同需要完整且唯一的14轴')
    values=state.get('position_rad',[])
    if not isinstance(values,list) or len(values)!=14:raise ValueError('关节合同需要完整且唯一的14轴')
    if not state.get('valid'):raise ValueError('；'.join(state.get('readiness_errors') or ['标定、卸力或反馈新鲜度未满足，无有效动作预览']))
    values=source_vector([dict(zip(names,values))[n] for n in NAMES],held)
    by_name=dict(zip(NAMES,values));mapped={}
    for row in mapping['joints']:
        target=row['target']
        if target in held:
            v=None if hold_positions is None else hold_positions.get(target)
            if hold_positions is not None and (isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v)):
                raise ValueError('J7保持目标缺少整机会话初始位置')
            mapped[target]=v
        else:
            v=by_name[row['source']]
            if v is None:raise ValueError('活动映射源没有有效逻辑角')
            mapped[target]=v*row.get('ratio',1)+row.get('offset_rad',0)
            if not math.isfinite(mapped[target]):raise ValueError('映射结果非有限')
    return {'joint_names':NAMES,'position_rad':[mapped[n] for n in NAMES],'unit':'rad','mapping_version':mapping['id'],
        'leader_profile_version':state['leader_profile_version'],'follower_profile_version':None,'held_joint_names':held,
        'requires_follower_positions':bool(held and hold_positions is None),'execution':False}


class LeaderFrameSkew(ValueError):
    """All required axes are valid, but their samples do not form one frame."""


def is_control_frame_skew(state):
    if state.get('valid'):
        return False
    span = state.get('control_frame_span_s')
    if not isinstance(span, (int, float)) or not .1 < span <= .2:
        return False
    required = set(state.get('controlled_joint_names') or [])
    valid = {joint['name'] for joint in state.get('joints', []) if joint.get('valid')}
    return bool(required) and required <= valid


class VelocityNotReady(ValueError):
    pass


def preview_velocity(state,mapping,held_sides=()):
    held=held_names(mapping);by_name={j['name']:j for j in state.get('joints',[])};mapped={}
    for row in mapping['joints']:
        target=row['target']
        if target in held or target.split('_')[0] in held_sides:mapped[target]=0.;continue
        v=by_name.get(row['source'],{}).get('logical_velocity_rad_s')
        if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v):
            joint=by_name.get(row['source'],{})
            raise VelocityNotReady('示教逻辑速度尚未就绪：%s，反馈年龄=%s秒'%(row['source'],joint.get('feedback_age_s')))
        mapped[target]=v*row.get('ratio',1)
    return [mapped[n] for n in NAMES]


def gripper_opening(side,state,mapping):
    """单侧爪子开度(0=全闭,1=全开);未标定/示教手持不新鲜返回None(不命令该侧)。"""
    row=(mapping.get('grippers') or {}).get(side)
    if not isinstance(row,dict) or row.get('enabled') is not True:return None
    closed,open_=row.get('closed_raw'),row.get('open_raw')
    if any(isinstance(v,bool) or not isinstance(v,(int,float)) for v in (closed,open_)) or abs(open_-closed)<64:
        raise ValueError(side+'：爪子行程标定无效，闭合/张开原始值间隔需≥64')
    handheld=(state.get('handheld') or {}).get(side)
    if not isinstance(handheld,dict) or handheld.get('fresh') is not True:return None
    raw=handheld.get('joy_raw')
    if isinstance(raw,bool) or not isinstance(raw,(int,float)):return None
    value=(raw-closed)/(open_-closed)
    dead=row.get('deadband',0.02)
    if value>=1-dead:return 1.
    if value<=dead:return 0.
    return min(1.,max(0.,value))


def preview_gripper(state,mapping):
    """跟随帧携带的爪子目标[左,右];None槽位发送端替换为-1(保持该侧不动)。"""
    return [gripper_opening(side,state,mapping) for side in ('left','right')]


NATIVE_ANGLE_SOURCE = 'vendor-handheld-raw-v1'

# Physical motion directions from the existing verified teaching profiles
# (2026-10-14, 2026-11-05 and 2026-11-18). These are encoder/semantic motion
# directions, not the abstract frames used to identify gravity torques.
# Order: shoulder swing/open, upper roll, elbow, forearm roll, wrist pitch.
_NATIVE_SEMANTIC_DIRECTIONS = {
    'left': (-1, 1, -1, -1, -1, 1),
    'right': (1, -1, 1, 1, 1, -1),
}


def native_mirror_ratios():
    """Same physical posture = same semantic angle, as in legacy _mirror_path.

    Both encoder inputs use radians with a 1:1 transmission. Compute the
    cross-side travel ratio from known physical directions. Zero offsets come
    from the current measured HOME, never from another device's old profile.
    The inverse ratio is identical because every magnitude is one.
    """
    return [left/right for left,right in zip(_NATIVE_SEMANTIC_DIRECTIONS['left'],
                                            _NATIVE_SEMANTIC_DIRECTIONS['right'])]

OFFICIAL_POSITION_ALPHA_100HZ = 0.35
OFFICIAL_POSITION_TAU_S = -0.01 / math.log(1.0 - OFFICIAL_POSITION_ALPHA_100HZ)
OFFICIAL_FILTER_RESET_S = 0.25
OFFICIAL_VELOCITY_ALPHA = 0.25
OFFICIAL_MAX_VELOCITY_RAD_S = 6.0


def native_handheld(contract, source_layout):
    from .handheld import HANDHELD_LAYOUT
    return (contract or {}).get('coordinate_space') == 'vendor_joint' and source_layout == HANDHELD_LAYOUT


def execution_input(state, mapping, native):
    """Select the input basis once per execution contract.

    The official leader publishes encoder positions 1:1 by side and joint number,
    and derives J7 from the handheld roller ADC (±2.87 rad, same +1 sign on both
    arms). Keep optional J7 holds while ignoring legacy manual calibration.
    """
    if not native:
        return state, mapping
    held = held_names(mapping)
    by_name = {j['name']: j for j in state['joints']}
    joints = []
    for name in NAMES:
        j = by_name[name]
        ready = bool(j.get('raw_valid'))
        is_j7_adc = name in J7 and 'official_j7_rad' in j
        pos = j['official_j7_rad'] if is_j7_adc else j.get('raw_rad')
        vel = (j.get('official_j7_velocity_rad_s', j.get('velocity_rad_s'))
               if is_j7_adc else (j.get('motor_velocity_rad_s') if j.get('motor_velocity_rad_s') is not None else j.get('velocity_rad_s')))
        if isinstance(vel, (int, float)) and not isinstance(vel, bool) and math.isfinite(vel):
            vel = max(-OFFICIAL_MAX_VELOCITY_RAD_S, min(OFFICIAL_MAX_VELOCITY_RAD_S, float(vel)))
        else:
            vel = None
        joints.append({**j, 'valid': ready,
                      'position_rad': pos if ready else None,
                      'logical_velocity_rad_s': vel if ready else None})
    return ({**state, 'joints': joints, 'joint_names': NAMES, 'position_rad': [j['position_rad'] for j in joints],
             'valid': bool(state.get('control_raw_ready')),
             'calibration_ready': True,
             'leader_profile_version': state.get('leader_profile_version') or NATIVE_ANGLE_SOURCE,
             'readiness_errors': []},
            {**mapping, 'joints': [
                {'source': n, 'target': n, 'mode': 'hold' if n in held else 'mapped'}
                for n in NAMES
            ]})


class OfficialArmFilter:
    """Matches onero_h1_lerobot OneroH1RosJointTeleop + OneroH1Robot /record_data smoothing.

    - First frame or gap > 0.25s seeds directly from raw input (zero startup lag).
    - Continuous frames apply dt-normalized EMA matching alpha=0.35 @ 100Hz (tau≈23.2ms).
    - Velocities are clamped to ±6.0 rad/s and smoothed with EMA alpha=0.25 on J7 ADC.
    """

    def __init__(self):
        self.positions = None
        self.velocities = None
        self.last_at = None

    def reset(self):
        self.positions = None
        self.velocities = None
        self.last_at = None

    def step(self, positions, velocities=None, *, now=None, pinned_indices=()):
        q = [float(v) for v in positions]
        v_in = [max(-OFFICIAL_MAX_VELOCITY_RAD_S, min(OFFICIAL_MAX_VELOCITY_RAD_S, float(v)))
                for v in (velocities if velocities is not None else [0.] * len(q))]
        if self.positions is None or now is None or self.last_at is None or now - self.last_at > OFFICIAL_FILTER_RESET_S or now < self.last_at:
            self.positions = q[:]
            self.velocities = v_in[:]
            self.last_at = now
            return self.positions[:], (self.velocities[:] if velocities is not None else None)
        dt = max(1e-4, now - self.last_at)
        alpha = 1.0 - math.exp(-dt / OFFICIAL_POSITION_TAU_S)
        pinned = set(pinned_indices)
        out_q = []
        out_v = []
        for i, (raw_q, prev_q, raw_v, prev_v) in enumerate(zip(q, self.positions, v_in, self.velocities)):
            if i in pinned:
                out_q.append(raw_q)
                out_v.append(0.)
                continue
            filt_q = prev_q + alpha * (raw_q - prev_q)
            # J7 roller velocity comes from 12-bit ADC finite differences; smooth like robot.py.
            filt_v = (prev_v + OFFICIAL_VELOCITY_ALPHA * (raw_v - prev_v)) if i in (6, 13) else raw_v
            if abs(filt_v) < 0.01:
                filt_v = 0.
            out_q.append(filt_q)
            out_v.append(max(-OFFICIAL_MAX_VELOCITY_RAD_S, min(OFFICIAL_MAX_VELOCITY_RAD_S, filt_v)))
        self.positions = out_q
        self.velocities = out_v
        self.last_at = now
        return out_q[:], (out_v[:] if velocities is not None else None)
