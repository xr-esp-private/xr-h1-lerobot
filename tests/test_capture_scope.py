import time
import threading
from types import SimpleNamespace
import pytest
from xr_lerobot.action_adapter import JOINT_NAMES
from xr_lerobot.capture_scope import active_side, apply_scope, capture_positions
from xr_lerobot.handheld_capture import HandheldCapture


def test_inactive_arm_and_claw_are_fixed_even_when_policy_requests_motion():
    spec={'active_side':'left','work_pose':{'position_rad':[.2]*14,'gripper_opening':[.8,.9]}}
    q,g,v=apply_scope(spec,[1.]*14,[0.,0.],[3.]*14)
    assert q[:7]==[1.]*7 and q[7:]==[.2]*7
    assert g==[0.,.9] and v[7:]==[0.]*7
    q,g,v=apply_scope(spec,[2.]*14)
    assert g==[-1.,.9] and v is None
    q,g,v=apply_scope({**spec,'scope_ready':False},[1.]*14)
    assert q==[1.]*14 and g is None
    with pytest.raises(ValueError):apply_scope({'active_side':'right'},[0.]*14)
    with pytest.raises(ValueError):active_side('other')


class LiveSamples(dict):
    """假示教臂按真机行为持续出帧：读取时刷新反馈时间戳。

    到位判定要求“整机静止 0.4s”，轮询窗口超过示教反馈 0.2s 新鲜期，静态假数据
    会被判成反馈中断。真机是 100Hz 串口帧，这里用读取时打时间戳来等价模拟。
    """
    def __getitem__(self,key):
        row=super().__getitem__(key)
        if isinstance(row,dict):row['received_monotonic']=time.monotonic()
        return row
    def get(self,key,default=None):
        row=super().get(key,default)
        if isinstance(row,dict):row['received_monotonic']=time.monotonic()
        return row


def coordinator(tmp_path,monkeypatch):
    current={'q':[.2]*14}
    mapping={'id':'map','joints':[{'source':name,'target':name} for name in JOINT_NAMES]}
    leader=SimpleNamespace(lock=threading.RLock(),mapping=mapping,samples={})
    leader.state=lambda:{'position_rad':current['q'][:],'joint_names':JOINT_NAMES,
                         'valid':True,'leader_profile_version':'profile'}
    leader.samples=LiveSamples({f'{side}_joint_{i}':{'raw_rad':.2,'received_monotonic':time.monotonic()} for side in ('left','right') for i in range(1,7)})
    db=SimpleNamespace(get=lambda *a:None,put=lambda *a:None)
    p=SimpleNamespace(leader=leader,db=db,root=tmp_path,var=tmp_path,closing=threading.Event(),config={'role':'trainer'})
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{},interrupt=lambda:None))
    c.enabled=True;c.token='t';c.state='HOLDING';c.config={'single_side':True,'active_side':'both','target_device_id':'wired-h1'}
    c.round_pose={'position_rad':[.2]*14,'raw_motor_rad':{'left':[.2]*6,'right':[.2]*6},'return_trajectory':{'left':[[0.]*6,[.2]*6],'right':[[0.]*6,[.2]*6]}}
    c.target=SimpleNamespace(driver_state=lambda:{'valid':True,'position_rad':[.2]*14},get=lambda sid:{'state':'ACTIVE','last_ack':{'phase':'aligning','capture_generation':c.channel()['generation']}})
    c.sid='session';c._channel={'holding':True,'generation':1,'position_rad':[.2]*14}
    monkeypatch.setattr('xr_lerobot.handheld_capture.capture_pose.validate',lambda *a,**kw:None)
    def control(action,token=None,**kwargs):
        c._channel.update(holding=action!='resume',generation=c._channel['generation']+1)
        return {'spec':{'held_joint_names':['left_joint_7','right_joint_7']}}
    c.control=control
    leader.capture_hold=SimpleNamespace(public=lambda:{'state':'HELD'},return_to_waypoints=lambda *a,**k:None)
    return c,current


def test_single_arm_home_path_keeps_full_active_trajectory_and_constant_other_side(tmp_path,monkeypatch):
    c,current=coordinator(tmp_path,monkeypatch)
    c.config['active_side']='left'
    path=[[0.]*6,[.1]*6,[.2]*6]
    c._traj={'left':path,'right':[]}
    assert c._seal_trajectory(c.round_pose)
    traj=c.round_pose['return_trajectory']
    assert traj['left']==path and traj['right']==[[.2]*6]*3
    assert not traj['mirrored']
    c.start_pose=c.round_pose;c.enabled=False
    calls=[]
    c.target.call=lambda path,body,**kw:(calls.append((path,body)) or {'accepted':True})
    c._mapped_trajectory_sides=lambda *a:{side:{'times':[0.,1.],'positions':[[.2]*7,[0.]*7]} for side in ('left','right')}
    assert c.robot_park({})['mode']=='trajectory'
    assert calls[0][0]=='robot-return-safe'


def test_three_rounds_refresh_parked_targets_to_work_pose(tmp_path,monkeypatch):
    c,current=coordinator(tmp_path,monkeypatch)
    for end in (1.,-1.,.7):
        c._side_parked={'left':[end]*7,'right':[end]*7}
        c.replay_return('t',c.round_pose['return_trajectory'],forward=True)
        assert c.work_pose_ready
        assert c._side_parked=={'left':[.2]*7,'right':[.2]*7}
        channel=c.channel();channel['holding']=False
        assert capture_positions([.2]*14,[0.]*14,channel)==[.2]*14


def test_nearest_endpoint_still_connects_current_pose_to_goal(tmp_path,monkeypatch):
    c,current=coordinator(tmp_path,monkeypatch)
    for row in c.leader.samples.values():row['raw_rad']=2.5
    paths,_=c._replay_paths({'left':[[0.]*6,[1.]*6,[2.]*6]},'work')
    assert paths['left']==[[2.5]*6,[2.]*6]


def test_held_alone_does_not_mean_at_work_pose(tmp_path,monkeypatch):
    c,current=coordinator(tmp_path,monkeypatch)
    assert c._work_pose_reached()
    c.leader.samples['left_joint_1']['raw_rad']=.8
    assert c.hold_settled() and not c._work_pose_reached()
    c.leader.samples['left_joint_1']['raw_rad']=.2
    c.target.driver_state=lambda:{'valid':True,'position_rad':[.8]*14}
    assert not c._work_pose_reached()


def test_collector_enforces_model_scope_on_every_update(tmp_path):
    from xr_lerobot.core import Platform
    from xr_lerobot.follow_execution import Execution
    p=Platform(tmp_path,{'role':'collector','name':'test','host':'192.168.5.47','port':8092,'min_free_bytes':0})
    engine=Execution(p)
    spec={'mode':'rehearsal','source':'policy','task':'single-arm','leader_profile_version':'v','mapping_version':'m','record':False,'active_side':'left','work_pose':{'position_rad':[.02]*14,'gripper_opening':[.8,.9]}}
    session=engine.begin(spec,'admin','single-arm')
    original=engine.driver.update
    def protocol_checked(sid,seq,q,velocities=None,gripper=None):
        assert gripper is None or velocities is not None
        return original(sid,seq,q,velocities,gripper)
    engine.driver.update=protocol_checked
    try:
        for seq in (1,2,3):
            payload={'seq':seq,'joint_names':JOINT_NAMES,'position_rad':[.1*seq]*14,'unit':'rad','leader_profile_version':'v','mapping_version':'m'}
            if seq>1:payload['gripper_position']=[.1,.1]
            ack=engine.update(session['id'],payload,'admin')
            assert ack['position_rad'][7:]==[.02]*7
            assert ack['gripper_position']==([-1.,.9] if seq==1 else [.1,.9])
            assert engine.driver.target[7:]==[.02]*7
    finally:engine.close()


def test_stationary_legacy_trajectory_can_only_hold_at_the_actual_work_pose(tmp_path,monkeypatch):
    c,_=coordinator(tmp_path,monkeypatch)
    traj={side:[[.2]*6]*57 for side in ('left','right')}
    monkeypatch.setattr(c,'_work_pose_reached',lambda:False)
    with pytest.raises(ValueError,match='只记录了静止作业姿态'):
        c.replay_return('t',traj,forward=True)
    monkeypatch.setattr(c,'_work_pose_reached',lambda:True)
    c.replay_return('t',traj,forward=True)
    assert c.work_pose_ready and c.channel()['holding']


def test_parked_side_preserves_held_j7_for_native_capture(tmp_path,monkeypatch):
    c,_=coordinator(tmp_path,monkeypatch)
    c.leader.mapping['joints'][6]['mode']='hold'
    c._channel['position_rad'][6]=.31
    c._native_source=True
    c.leader.state=lambda:{
        'joint_names':JOINT_NAMES,'control_raw_ready':True,'leader_profile_version':'profile',
        'joints':[{'name':n,'raw_rad':.12,'raw_valid':n!='left_joint_7'} for n in JOINT_NAMES]}
    c._refresh_parked()
    assert c.resume_goal()==[.2]*14  # direct replay resumes the last published parked target
