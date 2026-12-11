"""Shared logical-joint scope for capture and deployment; no hardware access."""
import copy
from .follow_driver import vector
from .policy_schema import grippers


def active_side(value=None):
    side='both' if value is None else value
    if side not in ('both','left','right'):raise ValueError('采集范围必须为左臂、右臂或双臂')
    return side


def sides(spec):
    side=active_side(spec.get('active_side'))
    return ('left','right') if side=='both' else (side,)


def apply_scope(spec,positions,opening=None,velocities=None):
    """Enforce the inactive arm at the collector, including explicit gripper hold."""
    side=active_side(spec.get('active_side'))
    if side=='both' or spec.get('scope_ready') is False:return positions,opening,velocities
    pose=spec.get('work_pose') or {}
    fixed=vector(pose.get('position_rad'))
    claws=grippers(pose.get('gripper_opening'))
    q=list(positions);g=list(opening) if opening is not None else [-1.,-1.]
    v=list(velocities) if velocities is not None else None
    index=1 if side=='left' else 0;lo=index*7
    q[lo:lo+7]=fixed[lo:lo+7];g[index]=claws[index]
    if v is not None:v[lo:lo+7]=[0.]*7
    return q,g,v


def capture_positions(mapped,offsets,channel):
    if channel.get('holding'):return channel['position_rad'][:]
    q=[a+b for a,b in zip(mapped,offsets)]
    if channel.get('single_side'):
        parked=channel.get('side_parked') or {}
        held=[side for side in ('left','right') if channel.get('sides_held',{}).get(side)]
        free=[side for side in ('left','right') if side not in held]
        if len(held)==1 and len(free)==1 and held[0] in parked and free[0] in parked:
            from .leader.mapping import native_mirror_ratios
            ratio=native_mirror_ratios()
            flo=0 if free[0]=='left' else 7
            hlo=0 if held[0]=='left' else 7
            for i in range(6):
                free_now=q[flo+i]-offsets[flo+i]
                q[hlo+i]=parked[held[0]][i]+(free_now-parked[free[0]][i])*ratio[i]+offsets[hlo+i]
            q[hlo+6]=parked[held[0]][6]+offsets[hlo+6]
        else:
            for index,side in enumerate(('left','right')):
                if channel.get('sides_held',{}).get(side) and side in parked:
                    lo=index*7;q[lo:lo+7]=[a+b for a,b in zip(parked[side],offsets[lo:lo+7])]
    return q


def work_environment(pose,profile=None,mapping=None):
    keys=('id','saved_at','position_rad','gripper_opening','lift_position_m','head','return_trajectory','robot_return_trajectory')
    result={key:copy.deepcopy(pose[key]) for key in keys if key in pose}
    if pose.get('return_trajectory') and profile is not None and mapping is not None:
        from .work_trajectory import portable_trajectory
        result['robot_return_trajectory']=portable_trajectory(pose,profile,mapping)
    return result
