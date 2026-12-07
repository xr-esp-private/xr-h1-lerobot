import threading,time
from types import SimpleNamespace
import pytest
from test_follow_execution import platform
from xr_lerobot.action_adapter import JOINT_NAMES
from xr_lerobot.leader.mapping import preview_velocity,VelocityNotReady
from xr_lerobot.leader.capture_hold import CaptureHold
from xr_lerobot.handheld_capture import HandheldCapture


def test_missing_velocity_context_and_frozen_side():
    mapping={'joints':[{'source':n,'target':n} for n in JOINT_NAMES]}
    state={'joints':[{'name':n,'logical_velocity_rad_s':None if n.startswith('right') else .2,'feedback_age_s':.15} for n in JOINT_NAMES]}
    with pytest.raises(VelocityNotReady,match='right_joint_1.*0.15'):preview_velocity(state,mapping)
    assert preview_velocity(state,mapping,held_sides=['right'])==[.2]*7+[0.]*7


def test_partial_hold_unpower_skips_dual_return(tmp_path):
    p=platform(tmp_path,'trainer');released=[]
    class Hold:
        active=True;error=None
        def __init__(self):self.arms={'right':{'phase':'HELD'}}
        def public(self):return {'state':'HELD' if self.arms else 'RELEASED','sides':{s:'HELD' for s in self.arms}}
        def release_slow(self,side):released.append(side);self.arms.pop(side)
    p.leader=SimpleNamespace(capture_hold=Hold(),lock=threading.RLock())
    c=HandheldCapture(p,voice=SimpleNamespace(say=lambda *a:None,status=lambda:{},interrupt=lambda:None))
    c.config={'single_side':True};c.start_pose={'return_trajectory':{'left':[[0]*6]*2,'right':[[0]*6]*2}}
    c._replay_paths=lambda *a:pytest.fail('partial hold must not enter dual return')
    with pytest.raises(ValueError,match='托住'):c.disable({})
    c.disable({'supported':True})
    for _ in range(100):
        if not c.unpower_busy:break
        time.sleep(.01)
    assert not c.unpower_busy and c.unpower_error is None
    assert released==['right']


def test_disconnected_lease_cleanup_does_not_claim_motor_disable():
    calls=[];token=object();transport=SimpleNamespace(end_home=lambda t:calls.append(t))
    leader=SimpleNamespace(lock=threading.RLock(),arms={'right':{'connected':False,'transport':transport}})
    hold=CaptureHold(leader);hold.arms={'right':{'phase':'FAULT','token':token}};hold.error='disconnected'
    assert hold.discard_disconnected()==['right']
    assert not hold.active and calls==[token]


@pytest.mark.parametrize('persistent',[False,True])
@pytest.mark.parametrize('handheld',[False,True])
def test_sender_waits_for_velocity_then_recovers_or_stops(tmp_path,monkeypatch,persistent,handheld):
    from xr_lerobot.follow_sender import run
    import xr_lerobot.follow_sender as sender
    p=platform(tmp_path,'trainer');targets=[];attempts=[0];real=sender.preview_velocity;clock=[0.]
    monkeypatch.setattr(sender,'time',SimpleNamespace(monotonic=lambda:clock[0],sleep=lambda sec:None))
    class Leader:
        lock=threading.RLock();following=None;seq=0
        mapping={'id':'map-v1','joints':[{'source':n,'target':n} for n in JOINT_NAMES]}
        def busy(self):pass
        def state(self):
            self.seq+=1
            return {'joint_names':JOINT_NAMES,'position_rad':[.1]*14,'valid':True,'seq':self.seq,'leader_profile_version':'leader-v1','mapping_version':'map-v1','joints':[{'name':n,'logical_velocity_rad_s':.8,'position_rad':.1,'raw_rad':.2,'raw_valid':True,'feedback_age_s':.01} for n in JOINT_NAMES],'frame_span_s':.01}
    def velocity(*a,**kw):
        attempts[0]+=1;clock[0]+=.04
        if persistent or attempts[0]<=10:raise VelocityNotReady('示教逻辑速度尚未就绪：left_joint_1，反馈年龄=0.15秒')
        return real(*a,**kw)
    monkeypatch.setattr(sender,'preview_velocity',velocity)
    if handheld:
        p.handheld_capture=SimpleNamespace(round_pose=True,error=None,attach=lambda s:None,channel=lambda:{'holding':False,'generation':0,'capture_state':'RECORDING','position_rad':[.1]*14},fault=lambda *a:None)
    class Target:
        def begin(self,b,k):return {'id':'sim','last_target_rad':[.1]*14,'spec':{'held_joint_names':[]},'joint_limits':[{'minimum_rad':-1.,'maximum_rad':1.} for _ in range(14)]}
        def update(self,sid,body):
            targets.append(body)
            if handheld:
                assert body.get('capture_generation')==0
                assert body.get('capture_state')=='RECORDING'
                if body.get('phase')=='aligning':
                    from xr_lerobot.follow_execution import Execution
                    from test_follow_execution import SPEC
                    receiver=platform(tmp_path/('receiver-'+str(len(targets))));receiver.ros_transport=SimpleNamespace(ready=True);e=Execution(receiver,clock=lambda:0.)
                    rs=e.begin(SPEC|{'handheld_capture':True,'transport':'local','velocity_mode':'adaptive','speed_mode':'source'},'peer','hold')
                    ack=e.update(rs['id'],body,'peer',origin='local')
                    assert not ack.get('ignored') and ack.get('phase')=='aligning'
                    assert e.driver.seq==body['seq'] and e.get(rs['id'],'peer')['received_count']==1
                    e.close()
            if body.get('phase')!='aligning':p.stops[j['id']].set()
            return {'seq':body['seq']}
        def stop(self,sid,**kw):return {'state':'STOPPED'}
        def close(self):pass
    p.leader=Leader();spec={'mode':'rehearsal','source':'leader','transport':'ros2','velocity_mode':'adaptive','speed_mode':'source','continuous':True,'start_mode':'absolute','record':False,'duration_s':2,'fps':5,'cameras':['left']}
    if handheld:spec['handheld_capture']=True
    j,_=p.new_job('follow-control',spec)
    if handheld:
        p.handheld_capture.job_id=j['id'];p.leader.home=SimpleNamespace(active=False);p.leader.capture_hold=SimpleNamespace(public=lambda:{'state':'HELD'})
    run(p,j,target_factory=Target)
    job=p.db.get('job',j['id']);assert any(x.get('phase')=='aligning' and x['position_rad']==[.1]*14 and x['velocity_rad_s']==[0.]*14 for x in targets)
    if persistent:
        assert job['state']=='FAILED' and '等待0.5秒未恢复' in job['error']
        assert all(x.get('phase')=='aligning' for x in targets)
    else:assert job['state']=='CANCELLED' and any(x.get('velocity_rad_s')==[.8]*14 for x in targets)
