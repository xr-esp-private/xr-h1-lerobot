"""Portable HOME→work trajectories. Raw teaching motor angles never reach H1."""
import copy
from bisect import bisect_right
from .action_adapter import JOINT_NAMES, finite
from .follow_driver import vector

# Same bounded trajectory speed already used by teaching's robot return path.
PREPARATION_VELOCITY = .1745


def robot_trajectory_limits(bounds):
    if bounds is None:return None
    if not isinstance(bounds,list) or len(bounds)!=14:
        raise ValueError('整机作业轨迹需要14轴软限位')
    limits=[(finite(bound['minimum_rad']),finite(bound['maximum_rad'])) for bound in bounds]
    if any(lo>=hi for lo,hi in limits):raise ValueError('整机作业轨迹软限位无效')
    return limits


def portable_trajectory(pose, profile, mapping):
    """Use the exact teaching calibration and mapping bound to the saved pose."""
    if pose.get('leader_profile_version') != profile.get('id') or pose.get('mapping_version') != mapping.get('id'):
        raise ValueError('作业轨迹标定/映射版本不一致，不能换算示教原始角度')
    raw=pose.get('return_trajectory') or {}
    anchor=vector(pose.get('position_rad'))
    limits=robot_trajectory_limits(pose.get('robot_joint_limits'))
    lanes={}
    for side in ('left','right'):
        lane=raw.get(side)
        if not isinstance(lane,list) or len(lane)<2 or any(not isinstance(row,list) or len(row)!=6 for row in lane):
            raise ValueError('作业轨迹需要两侧至少2个示教6轴途经点')
        lanes[side]=[[finite(v) for v in row] for row in lane]
    count=max(len(v) for v in lanes.values())
    duration=finite(raw.get('duration_s',(count-1)/5))
    if duration<=0:raise ValueError('作业轨迹时长无效')
    rows=mapping.get('joints',[])
    if len(rows)!=14 or set(r['target'] for r in rows)!=set(JOINT_NAMES):raise ValueError('作业轨迹映射缺少14轴')
    out={side:{'positions':[],'times':[]} for side in lanes}
    for idx in range(count):
        logical={}
        for side,lane in lanes.items():
            location=idx*(len(lane)-1)/(count-1);lo=int(location);hi=min(lo+1,len(lane)-1);blend=location-lo
            for axis in range(1,7):
                name=f'{side}_joint_{axis}';cal=profile.get('joints',{}).get(name)
                if not cal:raise ValueError('作业轨迹换算缺少示教标定：'+name)
                value=lane[lo][axis-1]*(1-blend)+lane[hi][axis-1]*blend
                logical[name]=finite(cal.get('joint_reference_rad',0))+finite(cal['direction'])*(value-finite(cal['motor_reference_rad']))*finite(cal.get('joint_rad_per_motor_rad',1))
        target={}
        for row in rows:
            name=row['target']
            if name.endswith('_joint_7'):
                target[name]=anchor[JOINT_NAMES.index(name)]  # Roller trajectory was never sampled.
            else:
                if row['source'] not in logical:raise ValueError('未录制的J7不能作为作业轨迹活动轴的映射来源')
                target[name]=finite(logical[row['source']]*finite(row.get('ratio',1))+finite(row.get('offset_rad',0)))
        if limits:
            for i,name in enumerate(JOINT_NAMES):
                lo,hi=limits[i]
                target[name]=max(lo,min(hi,target[name]))
        for side in lanes:
            out[side]['positions'].append([target[f'{side}_joint_{axis}'] for axis in range(1,8)])
            out[side]['times'].append(duration*idx/(count-1))
    for side,base in (('left',0),('right',7)):
        lane=out[side];goal=anchor[base:base+7]
        delta=max(abs(a-b) for a,b in zip(lane['positions'][-1],goal))
        if delta>.1:raise ValueError(side+'：作业轨迹终点与保存的整机姿态不一致')
        # Preserve the sampled path and finish at the actual saved robot pose.
        lane['positions'].append(goal)
        lane['times'].append(lane['times'][-1]+max(.08,delta/.1745))
    return {'coordinate_space':'logical_joint','unit':'rad','joint_names':JOINT_NAMES,
            'leader_profile_version':profile['id'],'mapping_version':mapping['id'],**out}


def deployment_trajectory(environment):
    trajectory=environment.get('robot_return_trajectory') or environment.get('return_trajectory')
    if trajectory is None:
        if environment.get('position_rad') and max(abs(v) for v in vector(environment['position_rad']))>.1:
            raise ValueError('模型记录了作业姿态但缺少整机作业轨迹，请先补全准备轨迹；尚未发送回HOME或策略动作')
        return None
    if not isinstance(trajectory,dict) or any(not isinstance(trajectory.get(s),dict) for s in ('left','right')):
        raise ValueError('模型作业轨迹是示教6轴原始角度，需使用对应标定转换为整机7轴逻辑轨迹；尚未发送回HOME或策略动作')
    if trajectory.get('coordinate_space','logical_joint')!='logical_joint' or trajectory.get('unit','rad')!='rad':
        raise ValueError('整机作业轨迹必须为逻辑角度/弧度')
    out={}
    anchor=vector(environment['position_rad']) if environment.get('position_rad') is not None else None
    for side,base in (('left',0),('right',7)):
        lane=trajectory[side];positions=lane.get('positions');times=lane.get('times')
        if (not isinstance(positions,list) or not isinstance(times,list) or len(positions)!=len(times) or len(times)<2
                or any(not isinstance(q,list) or len(q)!=7 for q in positions)):
            raise ValueError(side+'：整机作业轨迹需要匹配的7轴途经点和时间')
        positions=[[finite(v) for v in q] for q in positions];times=[finite(v) for v in times]
        if times[0]!=0 or any(b<=a for a,b in zip(times,times[1:])):raise ValueError('作业轨迹时间必须从0递增')
        if max(abs(v) for v in positions[0][:6])>.08:raise ValueError('已录作业轨迹首点不是HOME，不能从未知姿态拼接启动')
        if anchor and max(abs(a-b) for a,b in zip(positions[-1],anchor[base:base+7]))>.1:
            raise ValueError(side+'：整机作业轨迹终点与模型作业姿态不一致')
        out[side]={'positions':positions,'times':times}
    return copy.deepcopy(out)


def _trajectory_rows(trajectory):
    timeline=sorted({round(t,9) for lane in trajectory.values() for t in lane['times']})
    def sample(lane,t):
        times=lane['times'];positions=lane['positions']
        index=max(0,min(len(times)-2,bisect_right(times,t)-1))
        blend=max(0.,min(1.,(t-times[index])/(times[index+1]-times[index])))
        return [a+(b-a)*blend for a,b in zip(positions[index],positions[index+1])]
    return [(t,sample(trajectory['left'],t)+sample(trajectory['right'],t)) for t in timeline]


def synchronized_preparation(trajectory,current,velocity=.10):
    """Stretch both arms on one clock, preserving the recorded joint path."""
    current=vector(current);velocity=finite(velocity)
    if velocity<=0:raise ValueError('准备轨迹速度必须为正')
    out={side:{'positions':[current[base:base+7]],'times':[0.]} for side,base in (('left',0),('right',7))}
    previous=current;scheduled=0.;previous_time=None
    for t,combined in _trajectory_rows(trajectory):
        interval=.08 if previous_time is None else max(.02,t-previous_time)
        scheduled+=max(interval,max(abs(a-b) for a,b in zip(combined,previous))/velocity)
        for side,base in (('left',0),('right',7)):
            out[side]['positions'].append(combined[base:base+7]);out[side]['times'].append(scheduled)
        previous=combined;previous_time=t
    return out


class HomePathUnavailable(ValueError):
    """No usable recorded connection from the current pose."""


def safe_home_trajectory(trajectory,current,velocity=PREPARATION_VELOCITY):
    """Join the recorded path nearby, rewind to HOME, then park the wrists.

    Missing paths and distant starting poses must never become direct-zero moves.
    Keep J7 at its measured angle until the six arm axes reach the HOME end.
    """
    current=vector(current);velocity=finite(velocity)
    if max(abs(q) for q in current)<=.05:return None
    if trajectory is None:raise HomePathUnavailable('缺少安全回HOME轨迹，禁止直线回零；请先恢复可用的录制作业轨迹')
    if velocity<=0:raise ValueError('安全回HOME速度必须为正')
    samples=_trajectory_rows(trajectory)
    axes=[i for i in range(14) if i not in (6,13)]
    if max(abs(samples[0][1][i]) for i in axes)>.08:
        raise HomePathUnavailable('已录安全轨迹的HOME端不在HOME范围内，禁止拼接直线归零')
    def distance(row):return max(abs(current[i]-row[i]) for i in axes)
    entry=min(range(len(samples)),key=lambda i:distance(samples[i][1]))
    gap=distance(samples[entry][1])
    if gap>.35:
        raise HomePathUnavailable('当前姿态离已录安全轨迹过远（最大关节差%.3frad），禁止直接拼接回HOME；请先人工接回安全路径附近'%gap)
    positions=[current[:]];times=[0.];previous_time=None
    for t,recorded in reversed(samples[:entry+1]):
        point=recorded[:];point[6]=current[6];point[13]=current[13]
        interval=.08 if previous_time is None else max(.02,previous_time-t)
        times.append(times[-1]+max(interval,max(abs(a-b) for a,b in zip(point,positions[-1]))/velocity))
        positions.append(point);previous_time=t
    # At the recorded HOME end, only small arm offsets and the held wrists remain.
    times.append(times[-1]+max(.08,max(abs(q) for q in positions[-1])/velocity))
    positions.append([0.]*14)
    return {side:{'positions':[q[base:base+7] for q in positions],'times':times[:]}
            for side,base in (('left',0),('right',7))}


def nearest_work_trajectory(trajectory,current,velocity=PREPARATION_VELOCITY):
    """Explicit nearest-entry mode: join the closest path segment, then go forward.

    This constructs a bounded joint-space connection, not a collision-free plan.
    The caller must explicitly select this mode; normal HOME guards are unchanged.
    """
    current=vector(current)
    if trajectory is None:raise ValueError('就近接入需要已录整机作业轨迹')
    samples=_trajectory_rows(trajectory)
    axes=[i for i in range(14) if i not in (6,13)]
    choices=[]
    for index,((ta,a),(tb,b)) in enumerate(zip(samples,samples[1:])):
        delta=[b[i]-a[i] for i in axes]
        norm=sum(v*v for v in delta)
        fraction=max(0.,min(1.,sum((current[i]-a[i])*v for i,v in zip(axes,delta))/norm)) if norm else 0.
        point=[x+(y-x)*fraction for x,y in zip(a,b)]
        cost=sum((current[i]-point[i])**2 for i in axes)
        choices.append((cost,index,fraction,point,ta+(tb-ta)*fraction))
    _,index,fraction,point,at=min(choices,key=lambda c:(c[0],c[4]))
    rows=[(0.,point)]
    rows.extend((max(.02,t-at),row) for t,row in samples[index+1:] if t>at+1e-9)
    if len(rows)==1:rows.append((.02,point[:]))
    tail={side:{'positions':[row[base:base+7] for _,row in rows],
                'times':[t for t,_ in rows]} for side,base in (('left',0),('right',7))}
    result=synchronized_preparation(tail,current,velocity)
    for side in ('left','right'):
        result[side]['positions'][-1]=trajectory[side]['positions'][-1][:]
    return result


def align_constant_wrists(trajectory,targets):
    """Copy preparation waypoints using proven constant policy wrist targets."""
    result=copy.deepcopy(trajectory)
    if result is None:return None
    if not isinstance(targets,dict) or set(targets)-{'left','right'}:raise ValueError('固定腕部统计格式错误')
    for side,value in targets.items():
        value=finite(value)
        for row in result[side]['positions']:row[6]=value
    return result
