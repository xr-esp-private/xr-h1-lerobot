"""Portable HOME→work trajectories. Raw teaching motor angles never reach H1."""
import copy
import math
from bisect import bisect_right
from .action_adapter import JOINT_NAMES, finite
from .follow_driver import vector
from .leader.mapping import NATIVE_ANGLE_SOURCE

# HOME and policy preparation stay at this pace. Independent travel to a saved
# work pose is faster: it no longer has to match a slow teaching drag.
PREPARATION_VELOCITY = .1745
WORK_APPROACH_VELOCITY = math.radians(30)


def robot_trajectory_limits(bounds):
    if bounds is None:return None
    if not isinstance(bounds,list) or len(bounds)!=14:
        raise ValueError('整机作业轨迹需要14轴软限位')
    limits=[(finite(bound['minimum_rad']),finite(bound['maximum_rad'])) for bound in bounds]
    if any(lo>=hi for lo,hi in limits):raise ValueError('整机作业轨迹软限位无效')
    return limits


def portable_trajectory(pose, profile, mapping):
    """Convert a recorded path to the angle basis bound to the saved pose."""
    profile=profile or {}
    space=(pose.get('action_contract') or {}).get('coordinate_space','logical_joint')
    native=pose.get('leader_angle_source')==NATIVE_ANGLE_SOURCE
    if space=='vendor_joint' and not native:
        raise ValueError('已存作业轨迹来自旧方向换算，请重新跟随调姿并记录')
    if pose.get('mapping_version') != mapping.get('id') or (not native and pose.get('leader_profile_version') != profile.get('id')):
        raise ValueError('作业轨迹标定/映射版本不一致，不能换算示教原始角度')
    anchor=vector(pose.get('position_rad'))
    out=mapped_trajectory(pose.get('return_trajectory') or {}, profile, mapping,
                          anchor, pose.get('robot_joint_limits'),native=native)
    for side,base in (('left',0),('right',7)):
        lane=out[side];goal=anchor[base:base+7]
        delta=max(abs(a-b) for a,b in zip(lane['positions'][-1],goal))
        lane['positions'].append(goal)
        lane['times'].append(lane['times'][-1]+max(.08,delta/.1745))
    profile_version=profile.get('id') or pose.get('leader_profile_version') or NATIVE_ANGLE_SOURCE
    return {'coordinate_space':space if space in ('logical_joint','vendor_joint') else 'logical_joint','unit':'rad','joint_names':JOINT_NAMES,
            'leader_profile_version':profile_version,'mapping_version':mapping['id'],**out}


def mapped_trajectory(raw, profile, mapping, anchor, bounds=None, *, native=False):
    """Convert every recorded lane on a shared clock, preserving the measured HOME entry."""
    anchor=vector(anchor)
    limits=robot_trajectory_limits(bounds)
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
    timeline=sorted({i/(len(lane)-1) for lane in lanes.values() for i in range(len(lane))})
    for progress in timeline:
        logical={}
        for side,lane in lanes.items():
            location=progress*(len(lane)-1);lo=int(location);hi=min(lo+1,len(lane)-1);blend=location-lo
            for axis in range(1,7):
                name=f'{side}_joint_{axis}';cal=profile.get('joints',{}).get(name)
                value=lane[lo][axis-1]*(1-blend)+lane[hi][axis-1]*blend
                if native:
                    logical[name]=value
                    continue
                if not cal:raise ValueError('作业轨迹换算缺少示教标定：'+name)
                logical[name]=finite(cal.get('joint_reference_rad',0))+finite(cal['direction'])*(value-finite(cal['motor_reference_rad']))*finite(cal.get('joint_rad_per_motor_rad',1))
        target={}
        for row in rows:
            name=row['target']
            if name.endswith('_joint_7'):
                target[name]=anchor[JOINT_NAMES.index(name)]  # Roller trajectory was never sampled.
            elif native:
                target[name]=logical[name]
            else:
                if row['source'] not in logical:raise ValueError('未录制的J7不能作为作业轨迹活动轴的映射来源')
                target[name]=finite(logical[row['source']]*finite(row.get('ratio',1))+finite(row.get('offset_rad',0)))
        if limits:
            for i,name in enumerate(JOINT_NAMES):
                lo,hi=limits[i]
                target[name]=max(lo,min(hi,target[name]))
        for side in lanes:
            out[side]['positions'].append([target[f'{side}_joint_{axis}'] for axis in range(1,8)])
            out[side]['times'].append(duration*progress)
    if native and raw.get('robot_home_rad') is not None:
        home=vector(raw['robot_home_rad'])
        for i in range(14):
            if i in (6,13):
                home[i]=out[('left','right')[i//7]]['positions'][0][6]
                continue
            if abs(home[i])>.08 or (limits and not limits[i][0]<=home[i]<=limits[i][1]):
                raise ValueError('整机作业轨迹实测HOME起点无效')
        first=out['left']['positions'][0]+out['right']['positions'][0]
        entry_time=max(.08,max(abs(a-b) for a,b in zip(home,first))/PREPARATION_VELOCITY)
        for side,base in (('left',0),('right',7)):
            lane=out[side]
            lane['positions'].insert(0,home[base:base+7])
            lane['times']=[0.]+[t+entry_time for t in lane['times']]
    return out


def deployment_trajectory(environment):
    trajectory=environment.get('robot_return_trajectory') or environment.get('return_trajectory')
    if trajectory is None:
        if environment.get('position_rad') and max(abs(v) for v in vector(environment['position_rad']))>.1:
            raise ValueError('模型记录了作业姿态但缺少整机作业轨迹，请先补全准备轨迹；尚未发送回HOME或策略动作')
        return None
    if not isinstance(trajectory,dict) or any(not isinstance(trajectory.get(s),dict) for s in ('left','right')):
        raise ValueError('模型作业轨迹是示教6轴原始角度，需使用对应标定转换为整机7轴逻辑轨迹；尚未发送回HOME或策略动作')
    if trajectory.get('coordinate_space','logical_joint') not in ('logical_joint','vendor_joint') or trajectory.get('unit','rad')!='rad':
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


def _sample_lane(lane,t):
    times=lane['times'];positions=lane['positions']
    index=max(0,min(len(times)-2,bisect_right(times,t)-1))
    blend=max(0.,min(1.,(t-times[index])/(times[index+1]-times[index])))
    return [a+(b-a)*blend for a,b in zip(positions[index],positions[index+1])]


def trajectory_target(trajectory,t):
    return _sample_lane(trajectory['left'],t)+_sample_lane(trajectory['right'],t)


def _trajectory_rows(trajectory):
    timeline=sorted({round(t,9) for lane in trajectory.values() for t in lane['times']})
    return [(t,trajectory_target(trajectory,t)) for t in timeline]


def synchronized_preparation(trajectory,current,velocity=.10,*,match_recorded_pace=True):
    """Stretch both arms on one clock, preserving the recorded joint path.

    match_recorded_pace keeps a slow drag from being sped up. Independent travel
    to a saved work pose turns that off and uses the requested speed instead.
    """
    current=vector(current);velocity=finite(velocity)
    if velocity<=0:raise ValueError('准备轨迹速度必须为正')
    out={side:{'positions':[current[base:base+7]],'times':[0.]} for side,base in (('left',0),('right',7))}
    previous=current;scheduled=0.;previous_time=None
    for t,combined in _trajectory_rows(trajectory):
        interval=.08 if previous_time is None else max(.02,t-previous_time)
        travel=max(abs(a-b) for a,b in zip(combined,previous))/velocity
        scheduled+=max(interval,travel) if match_recorded_pace else max(.02,travel)
        for side,base in (('left',0),('right',7)):
            out[side]['positions'].append(combined[base:base+7]);out[side]['times'].append(scheduled)
        previous=combined;previous_time=t
    return out


class HomePathUnavailable(ValueError):
    """No usable recorded connection from the current pose."""


def safe_home_trajectory(trajectory,current,velocity=PREPARATION_VELOCITY):
    """Each arm joins its own nearest recorded point, then rewinds to HOME.

    A missing path still cannot become a straight line to zero. The two arms do
    not share one timestamp: an arm already near HOME is not pulled out to the
    other arm's work pose. Keep that arm's J7 until its own six axes reach HOME.
    """
    current=vector(current);velocity=finite(velocity)
    if max(abs(q) for q in current)<=.05:return None
    if trajectory is None:raise HomePathUnavailable('缺少安全回HOME轨迹，禁止直线回零；请先恢复可用的录制作业轨迹')
    if velocity<=0:raise ValueError('安全回HOME速度必须为正')
    samples=_trajectory_rows(trajectory)
    out={}
    for side,base in (('left',0),('right',7)):
        def distance(row,base=base):return max(abs(current[base+i]-row[base+i]) for i in range(6))
        entry=min(range(len(samples)),key=lambda i:distance(samples[i][1]))
        positions=[current[base:base+7]];times=[0.];previous_time=None
        for t,recorded in reversed(samples[:entry+1]):
            point=recorded[base:base+7];point[6]=current[base+6]
            interval=.08 if previous_time is None else max(.02,previous_time-t)
            times.append(times[-1]+max(interval,max(abs(a-b) for a,b in zip(point,positions[-1]))/velocity))
            positions.append(point);previous_time=t
        times.append(times[-1]+max(.08,max(abs(q) for q in positions[-1])/velocity))
        positions.append([0.]*7)
        out[side]={'positions':positions,'times':times}
    duration=max(lane['times'][-1] for lane in out.values())
    for lane in out.values():
        span=lane['times'][-1]
        lane['times']=[t*duration/span for t in lane['times']] if span else lane['times']
    return out


def playback_trajectory(sides,period=.02,max_points=300):
    """Sample a corner path densely without exceeding the collector's 64KB request line.

    300 waypoints of 7 full-precision joints on both arms stays under that limit.
    A longer return uses a coarser period instead of being rejected.
    """
    if sides is None:return None
    period=finite(period)
    if period<=0 or max_points<2:raise ValueError('回放采样周期必须为正')
    duration=max(lane['times'][-1] for lane in sides.values())
    if duration/period+1>max_points:period=duration/(max_points-1)
    out={}
    for side in ('left','right'):
        lane=sides[side];times=lane['times'];positions=lane['positions']
        grid=[0.]
        t=period
        while t<times[-1]-1e-6:
            grid.append(round(t,6));t+=period
        if grid[-1]!=times[-1]:grid.append(times[-1])
        def at(moment,times=times,positions=positions):
            index=max(0,min(len(times)-2,bisect_right(times,moment)-1))
            span=times[index+1]-times[index]
            blend=0. if span<=0 else max(0.,min(1.,(moment-times[index])/span))
            return [round(a+(b-a)*blend,5) for a,b in zip(positions[index],positions[index+1])]
        out[side]={'positions':[at(moment) for moment in grid],'times':grid}
    return out


def nearest_work_trajectory(trajectory,current,velocity=PREPARATION_VELOCITY,*,match_recorded_pace=True):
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
    result=synchronized_preparation(tail,current,velocity,match_recorded_pace=match_recorded_pace)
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
