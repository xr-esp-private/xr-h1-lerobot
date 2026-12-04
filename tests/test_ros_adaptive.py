import copy
import math
import time
from types import SimpleNamespace
from pathlib import Path
import pytest
from xr_lerobot.ros_transport import RosTransport
from xr_lerobot.follow_execution import Execution
from xr_lerobot.follow_driver import FakeDriver
from xr_lerobot.leader.mapping import preview_velocity
from xr_lerobot.action_adapter import JOINT_NAMES
from test_follow_execution import platform,SPEC,body


def setup(tmp_path):
    p=platform(tmp_path,ros_worker_path=str(Path(__file__).parents[1]/'tools/ros/teleop_ros_worker.py'));r=RosTransport(p)
    assert r.wire
    p.ros_transport=SimpleNamespace(ready=True)
    p.follow_execution=e=Execution(p)
    s=e.begin({**SPEC,'transport':'ros2','velocity_mode':'adaptive','held_joint_names':['left_joint_7','right_joint_7']},'admin','key')
    return p,r,e,s


def frame(r,p,s,seq=1,**change):
    q=[.02]*14;q[6]=q[13]=0.
    payload=body(seq,position_rad=q,velocity_rad_s=[0.]*14,**change)
    return {'wire':r.wire.sign({'session_id':s['id'],'destination':p.device_id,'payload':payload},s['ros_key']),'received_at':time.monotonic()}


def test_signed_ros_frame_updates_only_selected_live_session(tmp_path):
    p,r,e,s=setup(tmp_path);sent=[];r.send=sent.append
    packet=frame(r,p,s);checked=r._authenticate(packet);r._receive(*checked)
    assert e.get(s['id'],'admin')['seq']==1 and e.driver.seq==1
    ack=r.wire.verify(sent[-1]['wire'],s['ros_key']);assert ack['accepted'] and ack['seq']==1
    deadline=e.deadline
    assert r._authenticate(packet) is None
    assert e.deadline==deadline
    with pytest.raises(ValueError,match='通道'):e.update(s['id'],body(),'admin')
    e.stop(s['id'],'admin')
    assert r._authenticate(frame(r,p,s,2)) is None


@pytest.mark.parametrize('fault',['mac','destination','stale','sequence','malformed','nan'])
def test_invalid_frames_never_reach_driver(tmp_path,fault):
    p,r,e,s=setup(tmp_path);packet=frame(r,p,s)
    if fault=='mac':packet['wire']['mac']='0'*64
    elif fault=='destination':packet['wire']['body']['destination']='other';packet['wire']=r.wire.sign(packet['wire']['body'],s['ros_key'])
    elif fault=='stale':packet['received_at']-=1
    elif fault=='sequence':packet['wire']['body']['payload']['seq']=True;packet['wire']=r.wire.sign(packet['wire']['body'],s['ros_key'])
    elif fault=='malformed':packet['wire']={'body':None,'mac':None}
    else:packet['wire']['body']['payload']['position_rad'][0]=math.nan
    with pytest.raises((ValueError,TypeError,AttributeError)):r._authenticate(packet)
    assert e.driver.seq==0 and e.get(s['id'],'admin')['received_count']==0
    e.close()


def test_ack_replay_does_not_refresh_liveness(tmp_path):
    p,r,e,s=setup(tmp_path);r.register(s['id'],s['ros_key'])
    wire=r.wire.sign({'session_id':s['id'],'seq':3,'accepted':True},s['ros_key'])
    r._ack(wire);at=r.latest_ack(s['id'])['received_at'];time.sleep(.01);r._ack(wire)
    assert r.latest_ack(s['id'])['received_at']==at
    forged=copy.deepcopy(wire);forged['body']['seq']=4;r._ack(forged)
    assert r.latest_ack(s['id'])['seq']==3 and r.rejected==1
    e.close()


def test_adaptive_velocities_reorder_and_held_axes(tmp_path):
    p,r,e,s=setup(tmp_path)
    names=list(reversed(JOINT_NAMES));q=[0.]*14;v=[.1 if n=='left_joint_1' else 0. for n in names]
    result=e.update(s['id'],body(joint_names=names,position_rad=q,velocity_rad_s=v),'admin',origin='ros2')
    assert result['velocity_rad_s']==[.1]+[0.]*13
    for velocities in ([math.nan]*14,[21.]*14,[.01]*14):
        with pytest.raises(ValueError):e.update(s['id'],body(2,velocity_rad_s=velocities),'admin',origin='ros2')
    e.close()


def test_velocity_mapping_uses_calibrated_signed_speed_and_ratio():
    rows=[{'source':n,'target':n,'ratio':2.,'offset_rad':9.} for n in JOINT_NAMES]
    for row in rows:
        if row['source'].endswith('_7'):row['mode']='hold'
    state={'joints':[{'name':n,'logical_velocity_rad_s':None if n.endswith('_7') else -.12} for n in JOINT_NAMES]}
    result=preview_velocity(state,{'joints':rows})
    assert result==[-.24]*6+[0.]+[-.24]*6+[0.]
    state['joints'][0]['logical_velocity_rad_s']=None
    with pytest.raises(ValueError):preview_velocity(state,{'joints':rows})


def test_missing_adaptive_driver_capability_fails_closed(tmp_path):
    class Old(FakeDriver):
        def snapshot(self):return {**super().snapshot(),'stream_velocity_protocol':0}
    p=platform(tmp_path);e=Execution(p,factory=Old)
    with pytest.raises(ValueError,match='动态速度'):e.begin({**SPEC,'velocity_mode':'adaptive'},'admin','k')
    assert e.live_id is None


def test_ros_sender_ack_loss_and_no_http_targets(tmp_path,monkeypatch):
    from xr_lerobot.follow_sender import RosPeerTarget,PeerTarget
    p,r,e,s=setup(tmp_path);calls=[]
    class Ros:
        def latest_ack(self,sid):return None
        def publish(self,*a):calls.append(a)
    target=RosPeerTarget.__new__(RosPeerTarget);target.ros=Ros();target.did='robot';target.first_sent=None;target.last_seq=0;target.sent_times={}
    monkeypatch.setattr(PeerTarget,'update',lambda *a:pytest.fail('HTTP target called'))
    assert target.update(s['id'],body())['queued']
    target.first_sent=time.monotonic()-1
    # 2026-10-27 用户要求：确认中断不再结束跟随，持续发布等待链路恢复
    result=target.update(s['id'],body(2))
    assert result['queued'] and result['ack_stale'] is True and len(calls)==2
    e.close()


def test_snapshot_cache_has_bounded_feedback_age_and_no_stale_validity(tmp_path):
    p=platform(tmp_path);clock=[10.];e=Execution(p,clock=lambda:clock[0]);s=e.begin(SPEC,'admin','key');calls=[]
    native=e.driver.snapshot
    def snapshot():calls.append(1);return native()
    e.driver.snapshot=snapshot
    assert e.snapshot(max_age=.05)['feedback_age_s']==0.
    clock[0]+=.03;assert e.snapshot(max_age=.05)['feedback_age_s']==pytest.approx(.03)
    assert len(calls)==1
    clock[0]+=.03;assert e.snapshot(max_age=.05)['feedback_age_s']==0. and len(calls)==2
    e.close()


def test_source_speed_continuous_has_no_deadline_and_recovers_from_limits(tmp_path):
    p,r,e,old=setup(tmp_path);e.close()
    clock=[10.];e=Execution(p,clock=lambda:clock[0]);p.follow_execution=e
    s=e.begin({**SPEC,'transport':'ros2','velocity_mode':'adaptive','speed_mode':'source','continuous':True,'held_joint_names':['left_joint_7','right_joint_7']},'admin','source')
    assert math.isinf(e.session_deadline)
    for seq in range(1,702):
        clock[0]+=.1
        q=[0.]*14;q[0]=2. if seq%2 else -.5
        v=[0.]*14;v[0]=.8
        ack=e.update(s['id'],body(seq,position_rad=q,velocity_rad_s=v),'admin',origin='ros2')
        assert ack['position_rad'][0]==(1. if seq%2 else -.5)
        assert ack.get('joint_limit_names',[])==(['left_joint_1'] if seq%2 else [])
        assert ack['velocity_rad_s'][0]==(0. if seq%2 else .8)
        e.poll();assert e.get(s['id'],'admin')['state']=='ACTIVE'
    assert clock[0]>70 and e.get(s['id'],'admin')['received_count']==701
    assert e.stop(s['id'],'admin')['state']=='STOPPED'


@pytest.mark.parametrize("native",[False,True])
def test_absolute_sender_never_adds_initial_offset_and_runs_until_manual_stop(tmp_path,native):
    import threading
    from xr_lerobot.follow_sender import run
    from xr_lerobot.leader.handheld import HANDHELD_LAYOUT
    p=platform(tmp_path,'trainer');targets=[]
    raw=[.2]*14;raw[2]=1.37922484
    initial=raw if native else [.08]*14
    expected=raw if native else [.1]*14
    class Leader:
        lock=threading.RLock();following=None
        mapping={'id':'map-v1','joints':[{'source':n,'target':n} for n in JOINT_NAMES]}
        seq=0
        def busy(self):pass
        def state(self):
            self.seq+=1
            return {'joint_names':JOINT_NAMES,'position_rad':[.1]*14,'valid':True,'seq':self.seq,'leader_profile_version':'leader-v1','mapping_version':'map-v1',
                'source_layout':HANDHELD_LAYOUT,'control_raw_ready':True,
                'joints':[{'name':n,'logical_velocity_rad_s':.8,'position_rad':.1,'raw_rad':v,
                           'velocity_rad_s':.4,'raw_valid':True,'feedback_age_s':.01} for n,v in zip(JOINT_NAMES,raw)],
                'frame_span_s':.01}
    class Target:
        def driver_state(self):return {'contract':{'coordinate_space':'vendor_joint'}}
        def begin(self,b,k):
            return {'id':'sim','last_target_rad':initial[:],'spec':{'held_joint_names':[]},'joint_limits':[{'minimum_rad':-2.,'maximum_rad':2.} for _ in range(14)]}
        def update(self,sid,body):
            targets.append(body);p.stops[j['id']].set();return {'seq':body['seq']}
        def stop(self,sid):return {'state':'STOPPED'}
        def close(self):pass
    p.leader=Leader();spec={'mode':'hardware' if native else 'rehearsal','source':'leader','transport':'ros2','velocity_mode':'adaptive','speed_mode':'source','continuous':True,'start_mode':'absolute','record':False,'duration_s':1,'fps':5,'cameras':['left']}
    j,_=p.new_job('follow-control',spec);run(p,j,target_factory=Target)
    assert targets and targets[0]['position_rad']==expected and targets[0]['velocity_rad_s']==[.4 if native else .8]*14
    job=p.db.get('job',j['id']);assert job['state']=='CANCELLED' and job['result']['leader_offsets_rad']==[0.]*14


def test_packed_wire_roundtrip_and_malformed_data(tmp_path):
    import zlib
    p,r,e,s=setup(tmp_path);wire=frame(r,p,s)['wire'];packed=r.wire.pack(wire)
    assert len(packed)<len(r.wire.canonical(wire)) and r.wire.unpack(packed)==wire
    assert r.wire.unpack([bytes([b]) for b in packed])==wire
    for bad in (b'old-json',b'XR2broken',packed[:-1],packed+b'garbage',b'XR2'+zlib.compress(b'x'*70000)):
        with pytest.raises(ValueError):r.wire.unpack(bad)
    e.close()


def test_slow_disk_does_not_delay_non_recording_targets_or_motor_stop(tmp_path,monkeypatch):
    import threading
    p,r,e,old=setup(tmp_path);e.close();e=Execution(p);p.follow_execution=e
    s=e.begin({**SPEC,'transport':'ros2','velocity_mode':'adaptive','speed_mode':'source'},'admin','fast')
    entered=threading.Event();release=threading.Event()
    def fsync(fd):entered.set();assert release.wait(2)
    monkeypatch.setattr('xr_lerobot.follow_audit.os.fsync',fsync)
    payload=body(position_rad=[0.]*14,velocity_rad_s=[0.]*14)
    e.update(s['id'],payload,'admin',origin='ros2');assert entered.wait(1)
    started=time.monotonic()
    for seq in range(2,31):e.update(s['id'],{**payload,'seq':seq},'admin',origin='ros2')
    assert time.monotonic()-started<.2
    assert e.get(s['id'],'admin')['seq']==30
    driver=e.driver;t=threading.Thread(target=lambda:e.stop(s['id'],'admin'));t.start()
    for _ in range(100):
        if driver.active is None:break
        time.sleep(.001)
    assert driver.active is None
    release.set();t.join(2);assert not t.is_alive()
    assert e.get(s['id'],'admin')['state']=='STOPPED'


def test_background_audit_failure_ends_session(tmp_path,monkeypatch):
    p,r,e,old=setup(tmp_path);e.close();e=Execution(p);p.follow_execution=e
    s=e.begin({**SPEC,'transport':'ros2','velocity_mode':'adaptive','speed_mode':'source'},'admin','full')
    monkeypatch.setattr('xr_lerobot.follow_audit.os.fsync',lambda fd:(_ for _ in ()).throw(OSError('disk full')))
    e.update(s['id'],body(velocity_rad_s=[0.]*14),'admin',origin='ros2')
    assert e.audit.failed.wait(1);e.poll();assert e.get(s['id'],'admin')['state']=='FAILED' and e.live_id is None


def test_fresh_ack_progress_is_not_rejected_by_sequence_count(tmp_path):
    from xr_lerobot.follow_sender import RosPeerTarget
    class Ros:
        def latest_ack(self,sid):return {'seq':1,'accepted':True,'received_at':time.monotonic(),'received_count':1}
        def publish(self,*a):pass
    target=RosPeerTarget.__new__(RosPeerTarget);target.ros=Ros();target.did='robot';target.first_sent=time.monotonic()-2;target.last_seq=100;target.sent_times={};target.ack_timeout=.5
    assert target.update('sid',body(101))['queued']
    target.ros.latest_ack=lambda sid:{'seq':2,'accepted':True,'received_at':time.monotonic()-.51,'received_count':2}
    result=target.update('sid',body(102))
    assert result['queued'] and result['ack_stale'] is True


def test_ack_gap_within_ttl_aligned_timeout_is_tolerated():
    from xr_lerobot.follow_sender import RosPeerTarget
    class Ros:
        def latest_ack(self,sid):return {'seq':2,'accepted':True,'received_at':time.monotonic()-.9,'received_count':2}
        def publish(self,*a):pass
    target=RosPeerTarget.__new__(RosPeerTarget);target.ros=Ros();target.did='robot';target.first_sent=time.monotonic()-2;target.last_seq=100;target.sent_times={};target.ack_timeout=1.3
    assert target.update('sid',body(101))['queued']


def test_receive_surfaces_recorded_reason_when_snapshot_races_session_end(tmp_path,monkeypatch):
    p,r,e,s=setup(tmp_path);sent=[];r.send=sent.append
    def racing_snapshot(max_age=0.):
        e.stop(s['id'],'admin','driver_ended_or_state_stale')
        raise ValueError('无活动驱动')
    monkeypatch.setattr(e,'snapshot',racing_snapshot)
    checked=r._authenticate(frame(r,p,s));r._receive(*checked)
    ack=r.wire.verify(sent[-1]['wire'],s['ros_key'])
    assert not ack['accepted'] and 'driver_ended_or_state_stale' in ack['error']


def test_gripper_position_passthrough_validation_and_hash_conflict(tmp_path):
    p,r,e,s=setup(tmp_path)
    q=[.02]*14;q[6]=q[13]=0.
    ack=e.update(s['id'],body(position_rad=q,velocity_rad_s=[0.]*14,gripper_position=[0.,1.]),'admin',origin='ros2')
    assert ack['gripper_position']==[0.,1.] and e.driver.gripper==[0.,1.]
    assert e.update(s['id'],body(position_rad=q,velocity_rad_s=[0.]*14,gripper_position=[0.,1.]),'admin',origin='ros2')['seq']==1
    with pytest.raises(ValueError,match='内容冲突'):e.update(s['id'],body(position_rad=q,velocity_rad_s=[0.]*14,gripper_position=[.5,1.]),'admin',origin='ros2')
    for bad in ([-.5,0.],[1.5,0.],[0.],[0.,'x'],[0.,True]):
        with pytest.raises(ValueError,match='爪子'):e.update(s['id'],body(2,position_rad=q,velocity_rad_s=[0.]*14,gripper_position=bad),'admin',origin='ros2')
    ack=e.update(s['id'],body(2,position_rad=q,velocity_rad_s=[0.]*14,gripper_position=[-1,0.]),'admin',origin='ros2')
    assert ack['gripper_position']==[-1.,0.]
    e.close()


def test_preview_gripper_maps_joy_with_calibration_and_freshness():
    from xr_lerobot.leader.mapping import preview_gripper
    mapping={'id':'m1','joints':[],'grippers':{
        'right':{'enabled':True,'input':'joy','closed_raw':800.,'open_raw':4095.,'deadband':.02},
        'left':{'enabled':False}}}
    def state(joy_right,fresh_right=True):
        return {'handheld':{'right':{'joy_raw':joy_right,'fresh':fresh_right},'left':{'joy_raw':0,'fresh':True}}}
    # 右臂静止4095→全开;按到800→全闭;中途线性;死区吸收端部噪声。
    assert preview_gripper(state(4095),mapping)==[None,1.]
    assert preview_gripper(state(800),mapping)[1]==0.
    mid=preview_gripper(state(2447.5),mapping)[1]
    assert .48<mid<.52
    assert preview_gripper(state(4090),mapping)[1]==1.
    # 手持不新鲜→None(该侧保持不动);反向标定(静止0,按压增大)同公式自动适配。
    assert preview_gripper(state(4095,fresh_right=False),mapping)==[None,None]
    inverse={'id':'m2','joints':[],'grippers':{'right':{'enabled':True,'closed_raw':3000.,'open_raw':0.,'deadband':.02}}}
    assert preview_gripper({'handheld':{'right':{'joy_raw':0,'fresh':True},'left':{}}},inverse)[1]==1.
    assert preview_gripper({'handheld':{'right':{'joy_raw':3000,'fresh':True},'left':{}}},inverse)[1]==0.


def test_sender_payload_carries_gripper_when_calibrated(tmp_path):
    import threading
    from xr_lerobot.follow_sender import run
    p=platform(tmp_path,'trainer');targets=[]
    class Leader:
        lock=threading.RLock();following=None
        mapping={'id':'map-v1','joints':[{'source':n,'target':n} for n in JOINT_NAMES],
            'grippers':{'right':{'enabled':True,'input':'joy','closed_raw':800.,'open_raw':4095.,'deadband':.02}}}
        seq=0
        def busy(self):pass
        def state(self):
            self.seq+=1
            return {'joint_names':JOINT_NAMES,'position_rad':[.1]*14,'valid':True,'seq':self.seq,'leader_profile_version':'leader-v1','mapping_version':'map-v1',
                'joints':[{'name':n,'logical_velocity_rad_s':.8,'position_rad':.1,'raw_rad':.2,'raw_valid':True,'feedback_age_s':.01} for n in JOINT_NAMES],
                'frame_span_s':.01,'handheld':{'left':{'joy_raw':0,'fresh':True},'right':{'joy_raw':800.,'fresh':True}}}
    class Target:
        def begin(self,b,k):
            return {'id':'sim','last_target_rad':[.08]*14,'spec':{'held_joint_names':[]},'joint_limits':[{'minimum_rad':-1.,'maximum_rad':1.} for _ in range(14)]}
        def update(self,sid,body):
            targets.append(body);p.stops[j['id']].set();return {'seq':body['seq']}
        def stop(self,sid):return {'state':'STOPPED'}
        def close(self):pass
    p.leader=Leader();spec={'mode':'rehearsal','source':'leader','transport':'ros2','velocity_mode':'adaptive','speed_mode':'source','continuous':True,'start_mode':'absolute','record':False,'duration_s':1,'fps':5,'cameras':['left']}
    j,_=p.new_job('follow-control',spec);run(p,j,target_factory=Target)
    assert targets and targets[0]['gripper_position']==[-1.,0.]


def test_peer_call_retries_transient_tls_handshake_timeouts(monkeypatch):
    # 2026-10-27 用户要求：TLS握手/连接瞬断自动重试，网络抖动不直接失败
    from xr_lerobot.follow_sender import PeerTarget
    import httpx
    monkeypatch.setattr('xr_lerobot.follow_sender.time.sleep',lambda s:None)
    attempts=[]
    class Response:
        is_error=False
        def json(self):return {'ok':True}
    class Flaky:
        def get(self,path):
            attempts.append(path)
            if len(attempts)<3:raise httpx.ConnectTimeout('The handshake operation timed out')
            return Response()
    target=PeerTarget.__new__(PeerTarget);target.client=Flaky()
    assert target.call('follow-driver-state')=={'ok':True} and len(attempts)==3
    class Dead:
        def get(self,path):raise httpx.ConnectError('no route')
    target.client=Dead()
    with pytest.raises(ValueError,match='连接整机失败'):target.call('follow-driver-state')


def test_transient_native_rejections_do_not_kill_follow(tmp_path):
    # 2026-10-27 用户要求：断流恢复期的stream_ended/driver_busy等瞬态拒绝不杀会话
    from xr_lerobot.follow_sender import RosPeerTarget
    import time as _t
    class Ros:
        def __init__(self,error):self.error=error
        def latest_ack(self,sid):return {'seq':1,'accepted':False,'error':self.error,'received_at':_t.monotonic(),'received_count':1}
        def publish(self,*a):pass
    for tolerated in ("(False, 'stream_ended', 'stream expired or finishing')","driver_busy: parked hold appeared","stream_not_active"):
        target=RosPeerTarget.__new__(RosPeerTarget);target.ros=Ros(tolerated);target.did='r';target.first_sent=None;target.last_seq=0;target.sent_times={}
        assert target.update('sid',body(1))['queued']  # 不抛异常，继续发布
    target=RosPeerTarget.__new__(RosPeerTarget);target.ros=Ros('目标跳变超过0.35rad');target.did='r';target.first_sent=None;target.last_seq=0;target.sent_times={}
    with pytest.raises(ValueError,match='整机拒绝'):target.update('sid',body(1))  # 真实拒绝仍失败
