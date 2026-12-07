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
    p.ros_transport=SimpleNamespace(ready=True)
    p.follow_execution=e=Execution(p)
    s=e.begin({**SPEC,'transport':'local','velocity_mode':'adaptive','held_joint_names':['left_joint_7','right_joint_7']},'admin','key')
    return p,r,e,s










def test_adaptive_velocities_reorder_and_held_axes(tmp_path):
    p,r,e,s=setup(tmp_path)
    names=list(reversed(JOINT_NAMES));q=[0.]*14;v=[.1 if n=='left_joint_1' else 0. for n in names]
    result=e.update(s['id'],body(joint_names=names,position_rad=q,velocity_rad_s=v),'admin',origin='local')
    assert result['velocity_rad_s']==[.1]+[0.]*13
    for velocities in ([math.nan]*14,[21.]*14,[.01]*14):
        with pytest.raises(ValueError):e.update(s['id'],body(2,velocity_rad_s=velocities),'admin',origin='local')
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
    s=e.begin({**SPEC,'transport':'local','velocity_mode':'adaptive','speed_mode':'source','continuous':True,'held_joint_names':['left_joint_7','right_joint_7']},'admin','source')
    assert math.isinf(e.session_deadline)
    for seq in range(1,702):
        clock[0]+=.1
        q=[0.]*14;q[0]=2. if seq%2 else -.5
        v=[0.]*14;v[0]=.8
        ack=e.update(s['id'],body(seq,position_rad=q,velocity_rad_s=v),'admin',origin='local')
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
    p.leader=Leader();spec={'mode':'hardware' if native else 'rehearsal','source':'leader','transport':'local','velocity_mode':'adaptive','speed_mode':'source','continuous':True,'start_mode':'absolute','record':False,'duration_s':1,'fps':5,'cameras':['left']}
    j,_=p.new_job('follow-control',spec);run(p,j,target_factory=Target)
    assert targets and targets[0]['position_rad']==expected and targets[0]['velocity_rad_s']==[.4 if native else .8]*14
    job=p.db.get('job',j['id']);assert job['state']=='CANCELLED' and job['result']['leader_offsets_rad']==[0.]*14




def test_slow_disk_does_not_delay_non_recording_targets_or_motor_stop(tmp_path,monkeypatch):
    import threading
    p,r,e,old=setup(tmp_path);e.close();e=Execution(p);p.follow_execution=e
    s=e.begin({**SPEC,'transport':'local','velocity_mode':'adaptive','speed_mode':'source'},'admin','fast')
    entered=threading.Event();release=threading.Event()
    def fsync(fd):entered.set();assert release.wait(2)
    monkeypatch.setattr('xr_lerobot.follow_audit.os.fsync',fsync)
    payload=body(position_rad=[0.]*14,velocity_rad_s=[0.]*14)
    e.update(s['id'],payload,'admin',origin='local');assert entered.wait(1)
    started=time.monotonic()
    for seq in range(2,31):e.update(s['id'],{**payload,'seq':seq},'admin',origin='local')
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
    s=e.begin({**SPEC,'transport':'local','velocity_mode':'adaptive','speed_mode':'source'},'admin','full')
    monkeypatch.setattr('xr_lerobot.follow_audit.os.fsync',lambda fd:(_ for _ in ()).throw(OSError('disk full')))
    e.update(s['id'],body(velocity_rad_s=[0.]*14),'admin',origin='local')
    assert e.audit.failed.wait(1);e.poll();assert e.get(s['id'],'admin')['state']=='FAILED' and e.live_id is None








def test_gripper_position_passthrough_validation_and_hash_conflict(tmp_path):
    p,r,e,s=setup(tmp_path)
    q=[.02]*14;q[6]=q[13]=0.
    ack=e.update(s['id'],body(position_rad=q,velocity_rad_s=[0.]*14,gripper_position=[0.,1.]),'admin',origin='local')
    assert ack['gripper_position']==[0.,1.] and e.driver.gripper==[0.,1.]
    assert e.update(s['id'],body(position_rad=q,velocity_rad_s=[0.]*14,gripper_position=[0.,1.]),'admin',origin='local')['seq']==1
    with pytest.raises(ValueError,match='内容冲突'):e.update(s['id'],body(position_rad=q,velocity_rad_s=[0.]*14,gripper_position=[.5,1.]),'admin',origin='local')
    for bad in ([-.5,0.],[1.5,0.],[0.],[0.,'x'],[0.,True]):
        with pytest.raises(ValueError,match='爪子'):e.update(s['id'],body(2,position_rad=q,velocity_rad_s=[0.]*14,gripper_position=bad),'admin',origin='local')
    ack=e.update(s['id'],body(2,position_rad=q,velocity_rad_s=[0.]*14,gripper_position=[-1,0.]),'admin',origin='local')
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
    p.leader=Leader();spec={'mode':'rehearsal','source':'leader','transport':'local','velocity_mode':'adaptive','speed_mode':'source','continuous':True,'start_mode':'absolute','record':False,'duration_s':1,'fps':5,'cameras':['left']}
    j,_=p.new_job('follow-control',spec);run(p,j,target_factory=Target)
    assert targets and targets[0]['gripper_position']==[-1.,0.]
