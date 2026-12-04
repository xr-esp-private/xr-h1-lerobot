"""Recorded capture start pose; separate from calibration and never a raw target API."""
import copy
import math
import uuid
from .core import utc
from .action_adapter import JOINT_NAMES
from .follow_driver import vector
from .leader.mapping import preview,held_names,execution_input,native_handheld,NATIVE_ANGLE_SOURCE

LIFT_TOLERANCE_M = 0.05  # 升降与记录差 5cm 内视为一致


def validate_robot_pose(positions,state):
    """Software limits clamp. An axis past its stop is stored at the stop and does not reject the pose."""
    q=vector(positions)
    if not state.get('valid'):raise ValueError('整机反馈未就绪，无法确认起始姿态')
    bounds=state.get('joint_limits')
    if not isinstance(bounds,list) or len(bounds)!=14:raise ValueError('缺少整机关节限位')
    clamped=[]
    for n,v,b in zip(JOINT_NAMES,q,bounds):
        lo,hi=b['minimum_rad'],b['maximum_rad']
        if isinstance(lo,bool) or isinstance(hi,bool) or not isinstance(lo,(int,float)) or not isinstance(hi,(int,float)) or not math.isfinite(lo) or not math.isfinite(hi) or lo>hi:
            raise ValueError(n+'：整机关节限位无效')
        clamped.append(min(hi,max(lo,v)))
    return clamped


def motors_aligned(leader,state):
    if not state.get('valid'):raise ValueError('整机反馈未就绪，无法记录起始姿态')
    actual=vector(state.get('position_rad'))
    source=leader.state()
    source,mapping=execution_input(source,leader.mapping,native_handheld(state.get('contract'),source.get('source_layout')))
    mapped=preview(source,mapping,{n:actual[i] for i,n in enumerate(JOINT_NAMES) if n in held_names(mapping)})
    # J7 is a passive roller: it never blocks setup or recording.
    return all(abs(a-b)<.035 for i,(a,b) in enumerate(zip(mapped['position_rad'],actual)) if i not in (6,13))


def pose_sample_usable(sample,*,native=False):
    """2026-10-28 用户批准：保存起点时双臂受力保持/静止，两侧采样时间差
    （control_span>0.1s 的瞬时抖动）不影响记录的姿态——各轴反馈新鲜有效、
    标定就绪且静止（逻辑速度≈0）即放行。录制开始仍严格要求时间对齐。"""
    if sample.get('valid'):return True
    names=sample.get('controlled_joint_names') or []
    joints=[j for j in sample.get('joints',[]) if j['name'] in names]
    if not names or len(joints)!=len(names) or (not native and not sample.get('calibration_ready')):return False
    return all(j.get('valid') and (j.get('logical_velocity_rad_s') or 0.)==0. for j in joints)


def record(p,leader,target,state,*,following_job=None,persist=True):
    with leader.lock:
        if following_job is None:leader.busy()
        elif (not isinstance(following_job,str) or not following_job or leader.following!=following_job
              or leader.home.active or leader.recording or leader.capture_hold.public()['state']!='HELD'):
            raise ValueError('只能在本轮跟随已保持后记录起始姿态')
        if not state.get('valid'):raise ValueError('整机反馈未就绪，无法确认起始姿态')
        sample=leader.state()
        native=native_handheld(state.get('contract'),sample.get('source_layout'))
        sample,mapping=execution_input(sample,leader.mapping,native)
        if not pose_sample_usable(sample,native=native):raise ValueError('示教反馈或标定未就绪，不能记录起始姿态')
        if not sample.get('valid'):
            # 静止且各轴新鲜有效、仅两侧时间差抖动:本次静态快照按有效处理(只影响记录)。
            sample={**sample,'valid':True}
        rows={j['name']:j for j in sample['joints']}
        raw={}
        for side in ('left','right'):
            joints=[rows[f'{side}_joint_{i}'] for i in range(1,7)]
            if any(j.get('status')!=(1 if following_job else 0) or not j.get('raw_valid') or not 0<=j.get('feedback_age_s',1)<=.2
                   for j in joints):  # 2026-10-29 用户要求:不再检测摆稳/速度,受力保持即保存
                raise ValueError(side+'：示教控制状态或反馈异常，请稍候重按记录键')
            raw[side]=[j['raw_rad'] for j in joints]
            if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or abs(v)>12.5 for v in raw[side]):raise ValueError('示教编码器姿态无效')
        held=held_names(mapping)
        if following_job:
            # 2026-10-27 用户要求：直接记录整机当前实际角度作为起点，
            # 不再要求整机先跟到示教姿态——两侧各存各的实际值。
            q=validate_robot_pose(state['position_rad'],state)
        else:
            mapped=preview(sample,mapping,{n:state['position_rad'][i] for i,n in enumerate(JOINT_NAMES) if n in held})
            q=validate_robot_pose(mapped['position_rad'],state)
        lift=state.get('lift_position_m')
        pose={'id':uuid.uuid4().hex,'saved_at':utc(),'target_device_id':target,
            'leader_profile_version':sample['leader_profile_version'],'mapping_version':sample['mapping_version'],
            'device_ids':{s:sample['arms'][s]['device_id'] for s in ('left','right')},
            'raw_motor_rad':raw,'position_rad':q,'action_contract':state['contract'],
            'robot_joint_limits':copy.deepcopy(state['joint_limits'])}
        if native:pose['leader_angle_source']=NATIVE_ANGLE_SOURCE
        if isinstance(lift,(int,float)) and math.isfinite(lift):
            pose['lift_position_m']=float(lift)  # 升降高度影响抓取几何，随起点一起绑定
        # 2026-10-29 用户要求:头部角度是采集初始环境(固定环境,不入训练数据),
        # 随起点一起记录,启用时由body-restore自动恢复。
        pitch=state.get('head_pitch_deg');yaw=state.get('head_yaw_deg')
        if isinstance(pitch,(int,float)) and isinstance(yaw,(int,float)):
            pose['head']={'pitch_deg':float(pitch),'yaw_deg':float(yaw)}
        from .policy_schema import feedback
        try:pose['gripper_opening']=feedback(state)
        except ValueError:pass
        if persist:p.db.put('leader','capture-start-pose',pose)
        return pose


HEAD_TOLERANCE_DEG = 15.0  # 头部俯仰/偏航与记录差 15° 内视为一致


def validate(pose,leader,target,robot=None,*,require_connected=True):
    if not pose:raise ValueError('请先摆好示教臂并记录自定义起始姿态')
    if (pose.get('action_contract') or {}).get('coordinate_space')=='vendor_joint' and pose.get('leader_angle_source')!=NATIVE_ANGLE_SOURCE:
        raise ValueError('已存作业姿态来自旧方向换算，请重新跟随调姿并记录后再联动')
    native=pose.get('leader_angle_source')==NATIVE_ANGLE_SOURCE
    with leader.lock:
        profile=leader.calibration.active
        # Native poses retain the saved J7/handheld mapping contract. Direction
        # evidence is only consumed when generating a missing mirrored lane.
        if pose['mapping_version']!=leader.mapping['id'] or (not native and (not profile or pose['leader_profile_version']!=profile['id'])):
            raise ValueError('标定或映射已变化，请重新记录起始姿态')
        if pose['target_device_id']!=target:
            raise ValueError('绑定整机已变化，请重新记录起始姿态')
        if require_connected and not all(leader.arms.get(side,{}).get('connected') for side in ('left','right')):
            raise ValueError('请先连接左右示教臂，并按实体侧选择串口')
    if robot is not None:
        if robot.get('contract')!=pose['action_contract']:raise ValueError('整机标定已变化，请重新记录起始姿态')
        validate_robot_pose(pose['position_rad'],robot)
        recorded=pose.get('lift_position_m');current=robot.get('lift_position_m')
        if recorded is not None and current is not None and abs(current-recorded)>LIFT_TOLERANCE_M:
            raise ValueError(f'升降高度与起点不一致（当前{current:.3f}m，起点{recorded:.3f}m），请先把升降调回起点高度')
        recorded_head=pose.get('head')
        if isinstance(recorded_head,dict):
            for k,label in (('pitch_deg','俯仰'),('yaw_deg','偏航')):
                want=recorded_head.get(k);have=robot.get('head_'+k)
                if isinstance(want,(int,float)) and isinstance(have,(int,float)) and abs(have-want)>HEAD_TOLERANCE_DEG:
                    raise ValueError(f'头部{label}与起点不一致（当前{have:.1f}°，起点{want:.1f}°），请先恢复头部角度')
    return pose
