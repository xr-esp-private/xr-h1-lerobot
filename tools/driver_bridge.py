"""Isolated ROS gateway worker. Never opens CAN or a system bus."""
import json
import hashlib
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from xr_lerobot.action_adapter import contract, dispatch


class Backend:
    def __init__(self):
        from xr_motion_guard.gateway_client import GatewayClient
        self.client=GatewayClient()
    def call(self,method,signature=None,values=()):
        return self.client.call(method,signature,values)
    def cached_state(self):
        return self.client.state(max_feedback_age=.15)
    def close(self): self.client.close()


def gateway_contract(state):
    from xr_lerobot.action_adapter import JOINT_NAMES
    if state.get('backend')!='vendor_ros':raise ValueError('需要官方机械臂网关')
    return {'version':1,'robot_model':'xr-aih1','coordinate_space':state.get('coordinate_space'),
            'unit':'rad','representation':'absolute','joint_names':JOINT_NAMES,
            'gripper':'separate_opening_0_1','calibration_sha256':state.get('calibration_sha256','')}


def halt_preparation(backend,rid,reason):
    errors=[]
    for side in ('left','right'):
        try:
            reply=backend.call('Halt','(ss)',(rid+'-'+side,reason))
            if not reply or reply[0] is not True:errors.append(side)
        except Exception:errors.append(side)
    deadline=time.monotonic()+2.
    while time.monotonic()<deadline:
        try:state=json.loads(backend.call('GetState')[0])
        except Exception as exc:raise ValueError('准备运动停止状态无法确认') from exc
        if not any(state.get('active_commands',{}).get(side) for side in ('left','right')):
            return {'accepted':True,'stopped':True}
        time.sleep(.02)
    raise ValueError('准备运动部分停止未确认：'+','.join(errors or ['active_commands']))


def check_preparation_cancel(backend,request):
    cancel=request.get('cancel_file')
    if cancel and Path(cancel).exists():
        halt_preparation(backend,request['id'],'capture_prepare_cancelled')
        raise ValueError('准备运动已取消')


def stream_operation(backend, request):
    try:return _stream_operation(backend,request)
    except Exception as exc:
        if request.get('operation') in ('move_zero','move_trajectory'):
            try:halt_preparation(backend,request['id'],'capture_prepare_failed')
            except Exception as halt_error:raise ValueError(str(exc)+'；'+str(halt_error)) from exc
        raise


def _stream_operation(backend, request):
    if request.get('operation')=='halt_park':
        from xr_lerobot.artifacts import safe_id
        rid=safe_id(request['id'])
        if not rid.startswith(('park-','ret-')):raise ValueError('只能停止本轮准备运动')
        return halt_preparation(backend,rid,'capture_prepare_cancelled')
    # Stopping never depends on calibration files, state freshness or model bindings.
    if request.get('operation')=='stream_finish':
        from xr_lerobot.artifacts import safe_id
        sid=safe_id(request['id']);results=[];errors=[]
        for side in ('left','right'):
            try:
                reply=backend.call('FinishJointStream','(s)',(sid+'-'+side,))
                if not reply or (not reply[0] and reply[1]!='no_active_goal'):raise ValueError(str(reply))
                results.append({'side':side,'accepted':True})
            except Exception as exc:errors.append(side+': '+str(exc))
        if errors:raise ValueError('停止被拒绝: '+'; '.join(errors))
        return {'accepted':True,'sides':results}

    # Updates use the capability negotiated on begin/read. Native 官方网关 validates
    # every target and its feedback at 50Hz; explicit snapshots still read fresh state.
    state=getattr(backend,'stream_state',None) if request.get('operation')=='stream_update' else None
    if state is None:
        backend.snapshot_monotonic_s=time.monotonic()
        if request.get('operation')=='snapshot' and request.get('prefer_cached') and hasattr(backend,'cached_state'):
            state=backend.cached_state()
        else:
            state=json.loads(backend.call("GetState")[0])
        backend.stream_state=state
    current=gateway_contract(state)
    if request.get('operation') not in ('snapshot','halt_park') and not state.get('calibration',{}).get('command_ready'):
        raise ValueError(state.get('calibration',{}).get('blocker_code') or '官方执行合同未就绪')
    joints=state.get("joints",[])
    by_name={f"{j['side']}_joint_{j['index']}":j for j in joints}
    from xr_lerobot.action_adapter import JOINT_NAMES, finite
    if set(by_name)!=set(JOINT_NAMES):raise ValueError("官方网关状态不完整")
    from xr_lerobot.follow_driver import vector
    op=request['operation']
    if op=='snapshot':
        active=state.get('active_commands',{})
        sampled=state.get('monotonic_us')
        sample_age=0.
        if isinstance(sampled,(int,float)) and sampled>0:
            sample_age=max(0.,backend.snapshot_monotonic_s-sampled/1e6)
        ids=[active.get(side,{}).get('request_id') if active.get(side) else None for side in ('left','right')]
        bases=[v.rsplit('-',1)[0] if v else None for v in ids]
        grippers={g.get('side'):g for g in state.get('grippers',[]) if isinstance(g,dict)}
        return {'contract':current,'snapshot_monotonic_s':backend.snapshot_monotonic_s,'position_rad':[by_name[n].get('joint_position_rad') for n in JOINT_NAMES],
            'valid':current['coordinate_space'] in ('logical_joint','vendor_joint') and all(by_name[n].get('valid') and isinstance(by_name[n].get('joint_position_rad'),(int,float)) for n in JOINT_NAMES),
            'feedback_age_s':max(by_name[n].get('feedback_age_us',-1) for n in JOINT_NAMES)/1e6+sample_age,
            'stream_protocol':state.get('stream_protocol',0),'stream_velocity_protocol':state.get('stream_velocity_protocol',0),'active_id':bases[0] if bases[0] and bases[0]==bases[1] else None,
            'stream_dynamic_protocol':state.get('stream_dynamic_protocol',0),
            'stream_gripper_protocol':state.get('stream_gripper_protocol',0),
            'gripper_opening':[grippers.get(s,{}).get('opening') for s in ('left','right')],
            'gripper_valid':[grippers.get(s,{}).get('valid') is True for s in ('left','right')],
            'gripper_feedback_age_s':[grippers.get(s,{}).get('feedback_age_us',-1)/1e6+sample_age for s in ('left','right')],
            'joint_limits':[{'minimum_rad':by_name[n].get('joint_minimum_rad'),'maximum_rad':by_name[n].get('joint_maximum_rad')} for n in JOINT_NAMES],
            'stream_sequence':min((active[side].get('stream_sequence',0) if active.get(side) else 0) for side in ('left','right')),
            'synthetic':False,'state':state}
    if op=='move_zero':
        # 标准位准备:双臂回到逻辑0°并以保持受力停泊,治本腕部下垂出限位。
        # 会话互斥由平台侧保证;速度必须落在驱动策略[1°/s,10°/s]内。
        velocity=finite(request.get("velocity",.17));timeout=int(request.get('timeout_ms',20000))
        if not .01745329252<=velocity<=.1745329252 or not 500<=timeout<=60000:raise ValueError('回零速度/超时参数错误')
        results=[]
        for side in ('left','right'):
            check_preparation_cancel(backend,request)
            rid=request['id']+'-'+side
            rows=[[i+1,0.,velocity,state.get('execution_limits',{}).get('maximum_effort_nm')] for i in range(7)]
            reply=backend.call('MoveJoints','(ssa(yddd)bu)',(rid,side,rows,True,timeout))
            check_preparation_cancel(backend,request)
            if not reply or not reply[0]:raise ValueError('官方网关拒绝回零 '+side+': '+str(reply))
            results.append({'side':side,'accepted':True,'code':reply[1]})
        # MoveJoints是异步的:轮询到双臂命令结束且实际到达0°附近才返回,
        # 防止上层在运动中启动跟随再次触发stream_start_misaligned。
        import time as _time
        deadline=_time.monotonic()+timeout/1000.+5.
        while _time.monotonic()<deadline:
            check_preparation_cancel(backend,request)
            state=json.loads(backend.call('GetState')[0])
            active=state.get('active_commands',{})
            if all(not active.get(s) for s in ('left','right')):
                error=max(abs(j.get('joint_position_rad',1.)) for j in state.get('joints',[]))
                if error<.05:return {'accepted':True,'sides':results,'max_offset_rad':error}
                raise ValueError('回零未到位(最大偏差%.3frad),请检查负载后重试'%error)
            _time.sleep(.2)
        raise ValueError('回零超时未完成')
    if op=='move_trajectory':
        # 2026-10-29 用户要求:整机沿已录安全轨迹返回安全位——不直线插补(会扫
        # 桌)。ExecuteTrajectory按时间戳走途经点(含走廊监督),velocities为
        # 零前馈;完成轮询双臂命令结束并校验到末点。
        sides=request.get('sides') or {}
        if set(sides)!= {'left','right'}:raise ValueError('需要双侧轨迹数据')
        velocity=finite(request.get('velocity',.10))
        if not .01745329252<=velocity<=.1745329252:raise ValueError('轨迹速度参数错误')
        # 2026-10-30 用户定稿:途经点逐关节钳位进软限位(与流目标钳位语义一致),
        # 不再因个别点超限被驱动整条拒收(target_outside_soft_limits)。
        state0=json.loads(backend.call('GetState')[0])
        limits={}
        for j in state0.get('joints',[]):
            lo,hi=j.get('joint_minimum_rad'),j.get('joint_maximum_rad')
            if lo is not None and hi is not None:limits[(j['side'],j['index'])]=(float(lo),float(hi))
        clamped=0
        results=[];longest=0.
        for side in ('left','right'):
            check_preparation_cancel(backend,request)
            wp=sides[side]
            times=[finite(t) for t in wp.get('times',[])]
            positions=[[finite(v) for v in row] for row in wp.get('positions',[])]
            if len(times)<2 or len(positions)!=len(times) or any(len(r)!=7 for r in positions):
                raise ValueError(side+'：轨迹需要≥2个途经点且每点7关节')
            for row in positions:
                for i in range(7):
                    bound=limits.get((side,i+1))
                    if bound:
                        v=min(bound[1],max(bound[0],row[i]))
                        if v!=row[i]:clamped+=1;row[i]=v
            flat=[v for row in positions for v in row];feed=[0.]*len(flat)
            timeout=int(min(58000,max(3000,(times[-1]+10.)*1000)))  # 驱动上限60s,留余量
            # 2026-10-29 修正:'@ad'是C侧g_variant_get的写法;PyGObject构造需
            # 用普通类型串ad并直接传list(线上签名=ssadadadbu)。
            reply=backend.call('ExecuteTrajectory','(ssadadadbu)',
                (request['id']+'-'+side,side,times,flat,feed,True,timeout))
            check_preparation_cancel(backend,request)
            if not reply or reply[0] is not True:
                raise ValueError('官方网关拒绝轨迹 '+side+': '+str(reply[2] if len(reply)>2 else reply))
            results.append({'side':side,'accepted':True,'code':reply[1]})
            longest=max(longest,times[-1])
        import time as _time
        deadline=_time.monotonic()+longest+20.
        while _time.monotonic()<deadline:
            check_preparation_cancel(backend,request)
            state=json.loads(backend.call('GetState')[0])
            if all(not state.get('active_commands',{}).get(s) for s in ('left','right')):
                off=max(abs(j.get('joint_position_rad',1.)-sides[j['side']]['positions'][-1][j['index']-1])
                        for j in state.get('joints',[]) if j['index']<=7)
                if off<.08:return {'accepted':True,'sides':results,'max_offset_rad':off,'clamped_points':clamped}
                raise ValueError('沿轨迹返回未到位(最大偏差%.3frad),请检查负载后重试'%off)
            _time.sleep(.2)
        raise ValueError('沿轨迹返回超时未完成')
    sid=request['id']
    from xr_lerobot.artifacts import safe_id
    safe_id(sid)
    positions=vector(request['positions']) if op!='stream_finish' else None
    results=[]
    try:
        if op=='stream_update' and state.get('stream_pair_protocol')==1:
            velocities=request.get('velocities')
            openings=request.get('gripper')
            if openings is not None and (velocities is None or state.get('stream_gripper_protocol')!=1):
                raise ValueError('官方网关尚未支持关节流爪子')
            if openings is not None and (not isinstance(openings,list) or len(openings)!=2):
                raise ValueError('爪子目标需左右各一项')
            reply=backend.call('UpdateJointStreamPair',values=(
                sid,request['seq'],positions,vector(velocities) if velocities is not None else [0.]*14,
                [finite(v) for v in openings] if openings is not None else [-1.]*2))
            if not reply or not reply[0]:raise ValueError('官方网关拒绝双臂目标: '+str(reply))
            return {'accepted':True,'seq':request['seq'],'sides':[
                {'side':side,'accepted':True,'code':reply[1]} for side in ('left','right')]}
        for si,side in enumerate(('left','right')):
            rid=sid+'-'+side
            if op=='stream_begin':
                velocity=finite(request['velocity'])
                rows=[[i+1,positions[si*7+i],velocity,state.get('execution_limits',{}).get('maximum_effort_nm')] for i in range(7)]
                method='BeginDynamicJointStream' if request.get('dynamic') else 'BeginJointStream'
                if request.get('dynamic') and state.get('stream_dynamic_protocol')!=1:raise ValueError('官方网关尚未支持持续原速随动')
                reply=backend.call(method,'(ssa(yddd)u)',(rid,side,rows,request['ttl_ms']))
            elif op=='stream_update':
                gripper=request.get('gripper')
                if gripper is not None:
                    # 爪子随关节流同帧下发:-1表示该侧本帧不命令爪子。
                    if request.get('velocities') is None:raise ValueError('爪子跟随需速度前馈流')
                    if state.get('stream_gripper_protocol')!=1:raise ValueError('官方网关尚未支持关节流爪子')
                    if not isinstance(gripper,list) or len(gripper)!=2:raise ValueError('爪子目标需左右各一项')
                    opening=finite(gripper[si])
                    if opening!=-1 and not 0<=opening<=1:raise ValueError('爪子开度需为-1或0..1')
                    velocities=vector(request['velocities'])
                    reply=backend.call('UpdateJointStreamWithVelocityAndGripper','(stadadd)',(rid,request['seq'],positions[si*7:si*7+7],velocities[si*7:si*7+7],opening))
                elif request.get('velocities') is not None:
                    if state.get('stream_velocity_protocol')!=1:raise ValueError('官方网关尚未支持动态跟速')
                    velocities=vector(request['velocities'])
                    reply=backend.call('UpdateJointStreamWithVelocity','(stadad)',(rid,request['seq'],positions[si*7:si*7+7],velocities[si*7:si*7+7]))
                else:reply=backend.call('UpdateJointStream','(stad)',(rid,request['seq'],positions[si*7:si*7+7]))
            elif op=='stream_finish':reply=backend.call('FinishJointStream','(s)',(rid,))
            else:raise ValueError('未知流式操作')
            if not reply or not reply[0]:
                if op=='stream_finish' and reply and reply[1]=='no_active_goal':continue
                raise ValueError('官方网关拒绝 '+side+': '+str(reply))
            results.append({'side':side,'accepted':True,'code':reply[1]})
    except Exception:
        for side in ('left','right'):
            try:backend.call('Halt','(ss)',(sid+'-'+side,'stream_dispatch_failed'))
            except Exception:pass
        raise
    return {'accepted':True,'seq':request.get('seq',0),'sides':results}


def serve():
    backend=Backend()
    try:
        if '--ready-handshake' in sys.argv:
            print(json.dumps({'ready':True}),flush=True)
        for line in sys.stdin:
            try:
                if len(line)>65536:raise ValueError('请求过大')
                result=stream_operation(backend,json.loads(line))
                response={'ok':True,'result':result}
            except Exception as exc:response={'ok':False,'error':str(exc)[:1000]}
            print(json.dumps(response,allow_nan=False),flush=True)
    finally:
        backend.close()


def main(backend):
    if sys.argv[1] == "halt":
        request = json.load(sys.stdin)
        print(json.dumps({"result": backend.call("Halt", "(ss)", (request["request_id"], "vla_user_halt"))}))
        return
    state = json.loads(backend.call("GetState")[0])
    if state.get("contract_version") != 3:
        raise ValueError("官方网关 合同版本不匹配")
    current = gateway_contract(state)
    if sys.argv[1] == "snapshot":
        print(json.dumps({"contract": current, "state": state}))
    elif sys.argv[1] == "move":
        if state.get("calibration_sha256")!=current["calibration_sha256"]:
            raise ValueError("驱动加载标定与磁盘版本不一致")
        from xr_lerobot.action_adapter import move_calls
        request = json.load(sys.stdin)
        if request.get("confirm") is not True:
            raise ValueError("真实动作需要 confirm=true")
        calls = move_calls(request["actions"], request["action_contract"], current,
            request_id=request["request_id"], velocity=request.get("velocity", .0872664626),
            efforts=request["efforts"], timeout_ms=request.get("timeout_ms", 8000))
        print(json.dumps({"results": dispatch(calls, backend), "geometry_check": False}))
    elif sys.argv[1] == "halt":
        request = json.load(sys.stdin)
        print(json.dumps({"result": backend.call("Halt", "(ss)", (request["request_id"], "vla_user_halt"))}))
    else:
        raise ValueError("未知操作")


if __name__ == "__main__":
    if len(sys.argv)>1 and sys.argv[1]=="serve":
        serve()
    else:
        backend = Backend()
        try: main(backend)
        finally: backend.close()
