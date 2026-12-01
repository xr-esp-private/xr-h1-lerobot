"""Read-only master-to-H1 round trip; no execution backend or command sessions."""
import hashlib
import json
import math
import subprocess
import time
import uuid
from fastapi import Depends
from .action_adapter import JOINT_NAMES, finite
from .core import safe_id
from .leader.calibration import preview
from .leader.mapping import source_vector


def vector(values):
    if not isinstance(values, list) or len(values) != 14:
        raise ValueError('需要完整14维角度')
    return [finite(v) for v in values]


def inspect_input(body, snapshot, identity, hardware_enabled,ros_ready=False):
    source_errors=body.get('source_blockers',[])
    if not isinstance(source_errors,list) or len(source_errors)>16 or any(not isinstance(v,str) or len(v)>240 for v in source_errors):
        raise ValueError('示教反馈诊断格式错误')
    if body.get('joint_names') != JOINT_NAMES or body.get('unit') != 'rad' or body.get('coordinate_space') != 'vendor_input':
        raise ValueError('官方输入坐标合同错误')
    held=body.get('held_joint_names',[])
    raw = source_vector(body.get('raw_rad'),held)
    target = source_vector(body['target_rad'],held) if body.get('target_rad') is not None else None
    if target is not None and (body.get('target_space') not in ('logical_joint','vendor_joint') or not body.get('leader_profile_version') or not body.get('mapping_version') or body.get('raw_ready') is not True):
        raise ValueError('逻辑目标缺少标定/映射或新鲜输入')
    state = snapshot['state']; contract = snapshot['contract']
    if contract.get('joint_names') != JOINT_NAMES or contract.get('coordinate_space') not in ('logical_joint','vendor_joint') or contract.get('unit') != 'rad':
        raise ValueError('整机逻辑关节合同错误')
    by_name = {f"{j['side']}_joint_{j['index']}": j for j in state.get('joints', [])}
    if len(state.get('joints', [])) != 14 or set(by_name) != set(JOINT_NAMES):
        raise ValueError('整机关节反馈不完整')
    stream_ready = state.get('stream_protocol') == 1
    loaded_match = state.get('calibration_sha256') == contract.get('calibration_sha256') and bool(state.get('calibration_sha256'))
    rows = []; feedback_ready = True
    for i, name in enumerate(JOINT_NAMES):
        j = by_name[name]; age = j.get('feedback_age_us', -1)
        q = j.get('joint_position_rad')
        fresh = (j.get('valid') is True and isinstance(age, (int, float)) and not isinstance(age, bool) and math.isfinite(age) and 0 <= age <= 200000 and isinstance(q, (int, float)) and not isinstance(q, bool) and math.isfinite(q))
        feedback_ready &= fresh
        if target is not None and name in held:target[i]=q if fresh else None
        rows.append({'name': name, 'source_raw_rad': raw[i], 'target_rad': target[i] if target else None,
                     'held':name in held,'robot_rad': q if fresh else None, 'feedback_fresh': fresh, 'feedback_age_ms': age/1000 if age >= 0 else None,
                     'difference_rad': target[i]-q if target and target[i] is not None and fresh else None})
    blockers = []
    if body.get('raw_ready') is not True: blockers.extend(source_errors or ['遥操端反馈陈旧或不完整'])
    if target is None and body.get('calibration_ready',bool(body.get('leader_profile_version'))) is not True: blockers.append('示教零位/方向适配未应用、布局不匹配或示教臂未连接')
    elif target is None and body.get('raw_ready') is True: blockers.append('已有示教适配，但当前逻辑目标无效')
    if not feedback_ready: blockers.append('整机反馈陈旧或不完整')
    if not stream_ready: blockers.append('整机驱动尚未安装连续跟随接口')
    if not loaded_match: blockers.append('驱动尚未报告已加载标定哈希，不能确认执行合同')
    if not hardware_enabled: blockers.append('真实执行保持关闭')
    # Even fully populated diagnostics cannot prove physical correspondence.
    warnings=['真实跟随前仍需现场确认同零姿态和逐轴方向']
    return {'device': identity, 'received_request_id': safe_id(body['request_id']), 'rows': rows,
            'received_input_sha256': hashlib.sha256(json.dumps(raw, separators=(',', ':')).encode()).hexdigest(),
            'contract': contract, 'feedback_ready': feedback_ready, 'stream_ready': stream_ready,
            'stream_dynamic_ready':state.get('stream_dynamic_protocol')==1,'stream_velocity_ready':state.get('stream_velocity_protocol')==1,'ros_ready':ros_ready,'loaded_calibration_matches': loaded_match, 'hardware_enabled': hardware_enabled,
            'warnings':warnings,'held_joint_names':held,'target_ready': target is not None, 'blockers': blockers, 'execution': False, 'motion_sent': False}


def read_snapshot(p):
    result = subprocess.run(['/usr/bin/python3', str(p.root/'tools/driver_bridge.py'), 'snapshot'], capture_output=True, text=True, timeout=5)
    if result.returncode: raise ValueError('整机只读状态读取失败: '+result.stderr[-500:])
    return json.loads(result.stdout)


def register(app, p, collector, trainer):
    @app.post('/api/v1/teleop/inspect', dependencies=[Depends(collector)])
    def inspect(body: dict):
        return inspect_input(body, read_snapshot(p), p.identity(), p.config.get('allow_hardware_execution') is True,getattr(p,'ros_transport',None) is not None and p.ros_transport.ready)

    def probe_ros(peer):
        ros = getattr(p, 'ros_transport', None)
        if not ros or not ros.ready:
            return False, (getattr(ros, 'error', None) or 'ROS2通信尚未就绪')
        try:
            ros.ensure_peer(peer['device_id'], timeout=3)
        except ValueError as exc:
            return False, str(exc)
        return True, None

    @app.get('/api/v1/leader/robot-link', dependencies=[Depends(trainer)])
    def robot_link(target_device_id: str):
        peer = p.paired(safe_id(target_device_id))
        if peer['role'] != 'collector': raise ValueError('目标必须为已配对的整机采集端')
        leader = p.leader.state()
        if not leader.get('control_raw_ready',leader['raw_ready']):
            ros_ready, ros_error = probe_ros(peer)
            return {'device':{k:peer.get(k) for k in ('device_id','name','role','url')},'network_verified':False,'feedback_ready':False,'target_ready':False,
                'stream_ready':False,'loaded_calibration_matches':False,'hardware_enabled':False,'ros_ready':ros_ready,'ros_error':ros_error,
                'rows':[],'contract':{'calibration_sha256':''},'round_trip_ms':0,'execution':False,'motion_sent':False,
                'source_seq':leader['seq'],'source_layout':leader['source_layout'],'calibration_ready':leader.get('calibration_ready',False),
                'blockers':leader.get('readiness_errors') or ['示教输入反馈尚未就绪，未进行跨机目标对照']}
        raw = [j.get('raw_rad') for j in leader['joints']]
        held=leader.get('held_joint_names',[])
        source_vector(raw,held)
        target = None
        if leader['valid']: target = preview(leader, p.leader.mapping)['position_rad']
        request_id = uuid.uuid4().hex
        body = {'request_id': request_id, 'joint_names': JOINT_NAMES, 'unit': 'rad', 'coordinate_space': 'vendor_input',
                'raw_rad': source_vector(raw,held), 'held_joint_names':held, 'raw_ready': leader.get('control_raw_ready',leader['raw_ready']), 'target_rad': target, 'target_space': 'logical_joint',
                'leader_profile_version': leader['leader_profile_version'], 'mapping_version': leader['mapping_version'],
                'calibration_ready':leader.get('calibration_ready',bool(leader['leader_profile_version'])),'source_blockers':leader.get('readiness_errors',[])}
        started = time.monotonic()
        try:
            with p.peer_client(peer, timeout=6) as client:
                response = client.post('/api/v1/teleop/inspect', json=body)
                response.raise_for_status(); result = response.json()
        except Exception as exc:
            raise ValueError('整机联调连接失败: '+str(exc)[:350]) from exc
        if result.get('received_request_id') != request_id or result.get('device', {}).get('device_id') != peer['device_id']:
            raise ValueError('整机回复身份/请求不匹配')
        expected = hashlib.sha256(json.dumps(body['raw_rad'], separators=(',', ':')).encode()).hexdigest()
        if result.get('received_input_sha256') != expected: raise ValueError('整机输入回显哈希不匹配')
        if result.get('execution') is not False or result.get('motion_sent') is not False: raise ValueError('整机不支持只读联调')
        if result.get('ros_ready'):
            result['ros_ready'], result['ros_error'] = probe_ros(peer)
        else:
            result['ros_ready'], result['ros_error'] = False, '整机 ROS2 worker 尚未就绪'
        return {**result, 'round_trip_ms': (time.monotonic()-started)*1000, 'source_device_id': p.device_id,
                'source_seq': leader['seq'], 'source_layout': leader['source_layout'], 'network_verified': True}
