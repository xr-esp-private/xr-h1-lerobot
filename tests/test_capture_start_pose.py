import copy
import math
import threading
from types import SimpleNamespace
import pytest
from xr_lerobot import capture_pose
from xr_lerobot.action_adapter import JOINT_NAMES
from xr_lerobot.leader.capture_hold import CaptureHold
from xr_lerobot.follow_driver import FakeDriver
from xr_lerobot.follow_execution import Execution
from xr_lerobot.handheld_capture import HandheldCapture
from test_leader_homing import controller
from test_follow_execution import platform,SPEC,body


@pytest.fixture
def pose_context(controller):
    _,leader,clock=controller
    leader.mapping['id']='mapping'
    leader.state=lambda:{'valid':True,'leader_profile_version':leader.calibration.active['id'],
        'mapping_version':leader.mapping['id'],'arms':{s:{'device_id':a['device_id']} for s,a in leader.arms.items()},
        'joint_names':JOINT_NAMES,'position_rad':[.2]*14,
        'joints':[{'name':n,'raw_rad':.3,'raw_valid':True,'status':0,'feedback_age_s':.01,'velocity_rad_s':0.} for n in JOINT_NAMES]}
    robot=FakeDriver().snapshot()
    return leader.p,leader,robot,clock


def test_pose_persists_separately_and_invalidates_bindings(pose_context):
    p,l,robot,_=pose_context;calibration=copy.deepcopy(l.calibration.active);mapping=copy.deepcopy(l.mapping)
    pose=capture_pose.record(p,l,'wired-h1',robot)
    assert p.db.get('leader','capture-start-pose')==pose
    assert pose['position_rad']==[.2]*14 and pose['raw_motor_rad']=={'left':[.3]*6,'right':[.3]*6}
    assert l.calibration.active==calibration and l.mapping==mapping
    l.arms['left']['device_id'],l.arms['right']['device_id']=l.arms['right']['device_id'],l.arms['left']['device_id']
    assert capture_pose.validate(pose,l,'wired-h1',robot)==pose
    l.arms['right']['connected']=False
    with pytest.raises(ValueError,match='连接左右'):
        capture_pose.validate(pose,l,'wired-h1',robot)
    l.arms['right']['connected']=True
    for field in ('leader_profile_version','mapping_version','target_device_id'):
        changed=copy.deepcopy(pose);changed[field]='changed'
        with pytest.raises(ValueError,match='变化'):capture_pose.validate(changed,l,'wired-h1',robot)
    changed=copy.deepcopy(robot);changed['contract']['calibration_sha256']='new'
    with pytest.raises(ValueError,match='标定'):capture_pose.validate(pose,l,'wired-h1',changed)


def test_pose_record_allows_stationary_frame_skew(pose_context):
    # 2026-10-28 用户批准：保存起点时双臂静止，两侧采样时间差不再拦截；
    # 帧在动(logical_velocity非零)时仍严格要求对齐。
    p,l,robot,_=pose_context;original=l.state
    def skewed(moving=False):
        sample=original()
        sample['valid']=False
        sample['readiness_errors']=['示教两侧采样时间差超过100毫秒']
        sample['controlled_joint_names']=JOINT_NAMES
        sample['calibration_ready']=True
        for j in sample['joints']:
            j['valid']=True
            j['logical_velocity_rad_s']=.2 if moving else 0.
        return sample
    l.state=lambda:skewed()
    capture_pose.record(p,l,'wired-h1',robot)
    assert p.db.get('leader','capture-start-pose') is not None
    l.state=lambda:skewed(moving=True)
    with pytest.raises(ValueError,match='未就绪'):capture_pose.record(p,l,'wired-h1',robot)


def test_pose_record_rejects_stale_and_keeps_measured_angles(pose_context):
    # 2026-10-29 用户要求:不再检测摆稳/速度(受力保持即保存),仅拒陈旧/状态/NaN。
    # 2026-12-09 用户要求取消限位:记录实测角，不做软限位夹紧。
    p,l,robot,_=pose_context;original=l.state
    for change in ({'feedback_age_s':.3},{'status':1},{'raw_rad':float('nan')}):
        sample=original();sample['joints'][0].update(change);l.state=lambda:sample
        with pytest.raises(ValueError):capture_pose.record(p,l,'wired-h1',robot)
        assert p.db.get('leader','capture-start-pose') is None
    sample=original();sample['joints'][0].update(velocity_rad_s=.2)  # 移动中也可保存
    l.state=lambda:sample;pose=capture_pose.record(p,l,'wired-h1',robot)
    assert pose['raw_motor_rad']['left'][0]==sample['joints'][0]['raw_rad']
    sample=original();sample['position_rad'][0]=1.5;l.state=lambda:sample
    pose=capture_pose.record(p,l,'wired-h1',robot)
    assert pose['position_rad'][0]==1.5 and pose['position_rad'][1:]==[.2]*13
    assert 'robot_joint_limits' not in pose


def tick_hold(h,l,clock,count=1):
    for _ in range(count):
        clock[0]+=.02
        for j in l.samples.values():j['received_monotonic']=clock[0]
        for side in ('left','right'):h.tick(side)


def test_local_return_keeps_leases_limits_speed_and_never_writes_j7(controller):
    _,l,t=controller;l.capture_hold=h=CaptureHold(l,lambda:t[0])
    l.arms['left']['device_id']='new-usb-port'
    h.hold();tick_hold(h,l,t,80)
    assert h.public()['state']=='HELD'
    tokens={s:a['token'] for s,a in h.arms.items()}
    before={s:len(a['transport'].calls) for s,a in l.arms.items()}
    pose={'raw_motor_rad':{'left':[.2]*6,'right':[-.2]*6}}
    h.return_to(pose);assert h.public()['state']=='TRANSITION'
    for _ in range(260):
        tick_hold(h,l,t)
        if h.public()['state']=='HELD':break
    assert h.public()['state']=='HELD'
    assert {s:a['token'] for s,a in h.arms.items()}==tokens
    for side,a in l.arms.items():
        calls=a['transport'].calls[before[side]:]
        assert calls and all(c[0]=='position' and c[1]<=6 for c in calls)
        q=[c[2] for c in calls if c[1]==1]
        assert all(abs(b-a)<=math.radians(5)*.02001 for a,b in zip(q,q[1:]))
        assert q[-1]==pytest.approx(pose['raw_motor_rad'][side][0])


def test_local_cancel_freezes_return_and_bad_goals_do_not_change_state(controller):
    _,l,t=controller;h=CaptureHold(l,lambda:t[0]);l.capture_hold=h;h.hold();tick_hold(h,l,t,80)
    original=copy.deepcopy({s:a['target'] for s,a in h.arms.items()})
    with pytest.raises(ValueError):h.return_to({'raw_motor_rad':{'left':[.1]*6,'right':[float('nan')]*6}})
    assert {s:a['target'] for s,a in h.arms.items()}==original
    h.return_to({'raw_motor_rad':{'left':[.3]*6,'right':[.3]*6}});tick_hold(h,l,t,40)
    h.cancel_return();frozen={s:a['target'][:] for s,a in h.arms.items()};tick_hold(h,l,t,50)
    assert h.public()['state']=='HELD' and {s:a['target'] for s,a in h.arms.items()}==frozen


def collector(tmp_path):
    clock=[10.];p=platform(tmp_path);p.ros_transport=SimpleNamespace(ready=True)
    e=Execution(p,clock=lambda:clock[0]);s=e.begin(SPEC|{'handheld_capture':True,'continuous':True,'speed_mode':'source','transport':'local','velocity_mode':'adaptive'},'peer','custom')
    return p,e,s,clock


def test_collector_returns_in_same_session_without_recording_or_zeroing(tmp_path):
    p,e,s,t=collector(tmp_path);sid=s['id'];goal=[.2]*14;goal[6]=-.15
    returned=e.capture_control(sid,{'action':'return','event_id':'return1','pose_id':'pose','position_rad':goal},'peer')
    assert returned['capture_generation']==1 and e.recorder is None
    with pytest.raises(ValueError,match='等待'):e.capture_control(sid,{'action':'resume','event_id':'bad','position_rad':goal},'peer')
    with pytest.raises(ValueError):e.recording(sid,{'action':'start','event_id':'bad-record'},'peer')
    initial=e.get(sid,'peer')['capture_hold']['position_rad']
    old=e.update(sid,body(1,capture_generation=0,velocity_rad_s=[0.]*14),'peer',origin='local')
    assert old['ignored'] and e.get(sid,'peer')['capture_hold']['position_rad']==initial
    commands=[]
    for seq in range(1,300):
        t[0]+=.02
        payload=body(seq,capture_generation=1,velocity_rad_s=[0.]*14)
        ack=e.update(sid,payload,'peer',origin='local');commands.append(ack['position_rad'])
        assert ack['phase']=='aligning' and e.recorder is None
        assert e.update(sid,payload,'peer',origin='local')==ack
        if not e.get(sid,'peer').get('capture_return'):break
    assert 'capture_return' not in e.get(sid,'peer')
    assert commands[-1]==pytest.approx(goal)
    assert all(max(abs(a-b) for a,b in zip(x,y))<=math.radians(5)*.02001 for x,y in zip(commands,commands[1:]))
    assert e.live_id==sid and 'recording' not in e.get(sid,'peer')
    e.close()


def test_collector_return_failure_stops_and_hold_cancels_return(tmp_path,monkeypatch):
    _,e,s,t=collector(tmp_path);sid=s['id']
    e.capture_control(sid,{'action':'return','event_id':'r','pose_id':'pose','position_rad':[.2]*14},'peer')
    t[0]+=.02;e.update(sid,body(1,capture_generation=1,velocity_rad_s=[0.]*14),'peer',origin='local')
    e.capture_control(sid,{'action':'hold','event_id':'cancel'},'peer')
    assert 'capture_return' not in e.get(sid,'peer')
    e.capture_control(sid,{'action':'return','event_id':'r2','pose_id':'pose','position_rad':[.2]*14},'peer')
    monkeypatch.setattr(e.driver,'snapshot',lambda:{'valid':False});e.last_snapshot=None;t[0]+=.02
    with pytest.raises(ValueError,match='反馈'):e.update(sid,body(2,capture_generation=3,velocity_rad_s=[0.]*14),'peer',origin='local')
    assert e.get(sid,'peer')['state']=='FAILED' and e.live_id is None;e.close()


def test_capture_requires_saved_pose_and_rejects_raw_target_api(pose_context):
    p,l,_,_=pose_context;p.leader=l;l.capture_hold=SimpleNamespace(public=lambda:{'state':'RELEASED'},active=False)
    c=HandheldCapture(p,voice=SimpleNamespace(status=lambda:{'available':True}))
    c.config={'target_device_id':'wired-h1'}
    with pytest.raises(ValueError,match='起始姿态'):c.enable({'confirm':True,'supported':True})
    assert not c.enabled
    with pytest.raises(ValueError,match='当前示教反馈'):c.save_pose({'target_device_id':'wired-h1','position_rad':[0.]*14})


def test_pose_button_is_distinct_and_save_requires_setup_follow(tmp_path,monkeypatch):
    p=platform(tmp_path,'trainer');p.leader=SimpleNamespace(capture_hold=SimpleNamespace(active=False,public=lambda:{'state':'RELEASED'}))
    c=HandheldCapture(p,voice=SimpleNamespace(status=lambda:{}))
    config={'task':'apples','target_device_id':'wired-h1','cameras':['left'],'toggle':{'bit':4},'start':{'side':'left','bit':0},'stop':{'side':'right','bit':1},'save':{'side':'left','bit':0}}
    with pytest.raises(ValueError,match='同一按键'):c.configure(config)
    config['save']['bit']=2;c.configure(config)
    with pytest.raises(ValueError,match='跟随调姿'):c.save_pose({})
    c.enabled=True;c.setting_pose=True;c.state='ADJUSTING';c.token='token'
    assert c.save_pose({})['state']=='SAVING_POSE'
    with pytest.raises(ValueError):c.save_pose({})
    with pytest.raises(ValueError):c.enable({'confirm':True,'supported':True})
    c.state='HOLDING';c.enabled=True
    with pytest.raises(ValueError):c.save_pose({})


def test_cancel_cannot_start_local_return_after_stop(tmp_path,monkeypatch):
    p=platform(tmp_path,'trainer');phase={'value':'HELD'};gate=threading.Event();cancel_started=threading.Event();cancelled=threading.Event();errors=[]
    def move(pose):phase['value']='RETURNING'
    def cancel():phase['value']='HELD';cancelled.set()
    p.leader=SimpleNamespace(home=SimpleNamespace(active=False),capture_hold=SimpleNamespace(return_to=move,cancel_return=cancel))
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,interrupt=lambda:None));c.enabled=True;c.token='t';c.state='HOLDING';c.round_pose={};c.config={'target_device_id':'wired-h1'}
    c.target=SimpleNamespace(driver_state=lambda:{})
    monkeypatch.setattr(capture_pose,'validate',lambda *a:None)
    require=c.require
    def checked(token):
        require(token)
        if c.state=='RETURNING' and not gate.is_set():
            gate.set();assert cancel_started.wait(2)
    monkeypatch.setattr(c,'require',checked)
    def control(action,token):
        assert cancelled.wait(2)
        require(token)
    monkeypatch.setattr(c,'control',control)
    def stopping():
        assert gate.wait(2);cancel_started.set();c.fault('cancelled')
    def returning():
        try:c.return_to_start('t')
        except ValueError as exc:errors.append(str(exc))
    stop=threading.Thread(target=stopping);worker=threading.Thread(target=returning);stop.start();worker.start();worker.join(3);stop.join(3)
    assert not worker.is_alive() and not stop.is_alive()
    assert errors and phase['value']=='HELD' and not c.enabled


def test_cancel_during_remote_return_does_not_publish_generation(tmp_path,monkeypatch):
    p=platform(tmp_path,'trainer');p.leader=SimpleNamespace(home=SimpleNamespace(active=False),capture_hold=SimpleNamespace(cancel_return=lambda:None))
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,interrupt=lambda:None));c.enabled=True;c.token='t';c.sid='sid';c.round_pose={'id':'pose','position_rad':[.2]*14}
    def call(*args):
        c.fault('cancelled')
        return {'capture_generation':1,'last_target_rad':[0.]*14}
    monkeypatch.setattr(c,'call',call)
    with pytest.raises(ValueError,match='取消'):c.control('return','t')
    assert c.channel()['generation']==0


def test_pose_route_rejects_supplied_targets_and_unauthenticated_tls(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from xr_lerobot.app import create_app
    p=platform(tmp_path,'trainer');app=create_app(p,False)
    c=TestClient(app,base_url='http://testserver:8092')
    assert c.post('/api/v1/leader/handheld-capture/start-pose',json={'position_rad':[0.]*14}).status_code==409
    tls=TestClient(app,base_url='https://testserver:8094')
    assert tls.post('/api/v1/leader/handheld-capture/start-pose',json={}).status_code==401

    assert c.post('/api/v1/leader/handheld-capture/start-pose',json={'target_device_id':'wired-h1'}).status_code==409
    p.handheld_capture.enabled=True;p.handheld_capture.setting_pose=True;p.handheld_capture.state='ADJUSTING';p.handheld_capture.token='token'
    p.handheld_capture.config={'target_device_id':'wired-h1'}
    response=c.post('/api/v1/leader/handheld-capture/start-pose',json={'target_device_id':'wired-h1'})
    assert response.status_code==200 and response.json()['state']=='SAVING_POSE'
    assert p.handheld_capture.commands.get_nowait()==('save_following','token')


def test_pose_records_and_validates_lift_height(pose_context):
    # 2026-10-27 用户要求：升降高度随采集起点绑定，轮次开始前核对一致
    p,l,robot,_=pose_context
    robot['lift_position_m']=1.20
    pose=capture_pose.record(p,l,'wired-h1',robot)
    assert pose['lift_position_m']==1.20
    assert capture_pose.validate(pose,l,'wired-h1',robot)==pose
    robot['lift_position_m']=1.26
    with pytest.raises(ValueError,match='升降'):capture_pose.validate(pose,l,'wired-h1',robot)
    robot['lift_position_m']=1.24
    assert capture_pose.validate(pose,l,'wired-h1',robot)==pose  # 5cm容差内
    del robot['lift_position_m']
    assert capture_pose.validate(pose,l,'wired-h1',robot)==pose  # 当前不可读不拦截
    pose.pop('lift_position_m')
    assert capture_pose.validate(pose,l,'wired-h1',robot)==pose  # 旧起点无高度不拦截


def test_pose_records_and_validates_head_angles(pose_context):
    # 2026-10-29 用户要求:头部角度是采集初始环境,随起点记录(固定环境,不入
    # 训练数据),启用时自动恢复;轮次开始前核对一致(15°容差)。
    p,l,robot,_=pose_context
    robot['head_pitch_deg']=10.;robot['head_yaw_deg']=-5.
    pose=capture_pose.record(p,l,'wired-h1',robot)
    assert pose['head']=={'pitch_deg':10.,'yaw_deg':-5.}
    assert capture_pose.validate(pose,l,'wired-h1',robot)==pose
    robot['head_pitch_deg']=26.
    with pytest.raises(ValueError,match='俯仰'):capture_pose.validate(pose,l,'wired-h1',robot)
    robot['head_pitch_deg']=10.;robot['head_yaw_deg']=-21.
    with pytest.raises(ValueError,match='偏航'):capture_pose.validate(pose,l,'wired-h1',robot)
    robot['head_pitch_deg']=20.;robot['head_yaw_deg']=-15.
    assert capture_pose.validate(pose,l,'wired-h1',robot)==pose  # 15°容差内
    del robot['head_pitch_deg'];del robot['head_yaw_deg']
    assert capture_pose.validate(pose,l,'wired-h1',robot)==pose  # 当前不可读不拦截
    pose.pop('head')
    assert capture_pose.validate(pose,l,'wired-h1',robot)==pose  # 旧起点无头部不拦截
