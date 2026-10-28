import copy
import threading
from types import SimpleNamespace
import pytest
from xr_lerobot.core import Platform
from xr_lerobot.leader.calibration import Calibration,NAMES
from xr_lerobot.leader.mapping import preview,held_names,source_vector
from xr_lerobot.leader.handheld import HANDHELD_LAYOUT
from xr_lerobot.follow_execution import Execution
from xr_lerobot.follow_driver import FakeDriver
from xr_lerobot.follow_sender import run
from xr_lerobot.teleop_link import inspect_input

HELD=['left_joint_7','right_joint_7']
REQUIRED=[n for n in NAMES if n not in HELD]

def mapping():return {'id':'hold-j7','joints':[{'source':n,'target':n,'mode':'hold' if n in HELD else 'mapped'} for n in NAMES]}
def state():return {'seq':1,'joint_names':NAMES,'position_rad':[None if n in HELD else .01 for n in NAMES],
    'valid':True,'leader_profile_version':'leader','mapping_version':'hold-j7'}
def platform(tmp_path,role='trainer',**extra):return Platform(tmp_path,{'role':role,'name':'test','host':'127.0.0.1','port':8092,'min_free_bytes':0,'leader_layout':HANDHELD_LAYOUT,**extra})


def test_optional_j7_preview_never_invents_zero_or_uses_roller():
    s=state();v=preview(s,mapping());assert v['held_joint_names']==HELD and v['requires_follower_positions']
    assert v['position_rad'][6] is None and v['position_rad'][13] is None
    frozen=dict(zip(HELD,[.8,-.7]));a=preview(s,mapping(),frozen)
    s['position_rad'][6]=2.;s['position_rad'][13]=-2.
    assert preview(s,mapping(),frozen)==a
    assert a['position_rad'][6]==.8 and a['position_rad'][13]==-.7
    with pytest.raises(ValueError):preview(s,mapping(),{})
    s['position_rad'][0]=None
    with pytest.raises(ValueError):preview(s,mapping(),frozen)

@pytest.mark.parametrize('change',[{'source':'left_joint_1','target':'left_joint_1','mode':'hold'}, {'source':'left_joint_7','target':'right_joint_7','mode':'hold'}, {'source':'left_joint_7','target':'left_joint_7','mode':'bad'}])
def test_only_same_named_j7_can_be_held(change):
    m=mapping();m['joints'][6]=change
    with pytest.raises(ValueError):held_names(m)


def test_zero_direction_requires_only_twelve_without_destroying_history(tmp_path):
    p=platform(tmp_path);p.db.put('leader','mapping',mapping());c=Calibration(p)
    for n in REQUIRED:
        side=n.split('_')[0];c.capture(n,'zero',.1,side+'-usb')
        c.draft['joints'][n].update(verified_direction=1,direction_evidence={'name':n,'direction':1,'physical_motion_confirmed':True,'source_layout':HANDHELD_LAYOUT,'device_ids':{side:side+'-usb'}})
    profile=c.apply_zero_direction(True,True)
    assert set(profile['joints'])==set(REQUIRED) and c.status()['required_names']==REQUIRED
    m=mapping()
    for row in m['joints']:row['mode']='mapped'
    p.db.put('leader','mapping',m)
    with pytest.raises(ValueError,match='记录零位'):c.apply_zero_direction(True,True)
    assert c.active['id']==profile['id']


def test_receiver_freezes_starting_j7_and_records_masked_trace(tmp_path):
    p=platform(tmp_path,'collector',allow_hardware_execution=True);d=FakeDriver()
    e=Execution(p,factory=lambda:d)
    spec={'mode':'hardware','source':'leader','leader_profile_version':'leader','mapping_version':'hold-j7','action_contract':d.contract,'held_joint_names':HELD,'confirm':True,'record':False}
    s=e.begin(spec,'admin','key');q=s['last_target_rad'][:]
    q[0]+=.01
    trace={'seq':1,'joint_names':NAMES,'position_rad':state()['position_rad'],'raw_motor_rad':[None if n in HELD else .2 for n in NAMES],
        'held_joint_names':HELD,'feedback_age_max_s':.01,'frame_span_s':.02}
    body={'seq':1,'joint_names':NAMES,'position_rad':q,'unit':'rad','leader_profile_version':'leader','mapping_version':'hold-j7','leader_observation':trace}
    ack=e.update(s['id'],body,'admin');assert ack['leader_observation']['held_joint_names']==HELD
    bad=copy.deepcopy(body);bad['seq']=2;bad['position_rad'][6]+=.001
    with pytest.raises(ValueError,match='起始位置'):e.update(s['id'],bad,'admin')
    bad=copy.deepcopy(body);bad['seq']=2;bad['leader_observation']['held_joint_names']=[]
    with pytest.raises(ValueError,match='合同变化'):e.update(s['id'],bad,'admin')
    assert e.get(s['id'],'admin')['received_count']==1;e.close()


def test_sender_sends_only_frozen_j7_even_without_adc_or_calibration(tmp_path):
    p=platform(tmp_path);s=state();s.update(frame_span_s=None,control_frame_span_s=.01)
    s['joints']=[{'name':n,'position_rad':s['position_rad'][i],'raw_rad':None if n in HELD else .1,'raw_valid':n not in HELD,'feedback_age_s':None if n in HELD else .01} for i,n in enumerate(NAMES)]
    leader=SimpleNamespace(lock=threading.RLock(),mapping=mapping(),following=None,busy=lambda:None,state=lambda:s)
    p.leader=leader
    calls=[];frozen=[0.]*14;frozen[6]=.6;frozen[13]=-.4
    class Target:
        def begin(self,body,key):return {'id':'session','last_target_rad':frozen[:],'spec':body}
        def update(self,sid,body):calls.append(copy.deepcopy(body));return {'seq':body['seq']}
        def stop(self,sid):return {'state':'STOPPED'}
        def close(self):pass
    spec={'source':'leader','mode':'rehearsal','duration_s':.08,'record':False}
    job,_=p.new_job('follow-control',spec);run(p,job,target_factory=Target)
    assert p.db.get('job',job['id'])['state']=='SUCCEEDED'
    assert calls and all(v['position_rad'][6]==.6 and v['position_rad'][13]==-.4 for v in calls)
    assert calls[0]['leader_observation']['position_rad'][6] is None
    assert leader.following is None

@pytest.mark.parametrize('held',[['left_joint_1'],['left_joint_7','left_joint_7'],[{}],'left_joint_7'])
def test_invalid_hold_contract_rejected(held):
    with pytest.raises(ValueError):source_vector([0.]*14,held)


def test_hardware_follow_without_recording_does_not_request_camera(tmp_path):
    p=platform(tmp_path);s=state();s.update(frame_span_s=.01,control_frame_span_s=.01)
    s['joints']=[{'name':n,'position_rad':s['position_rad'][i],'raw_rad':None if n in HELD else .1,'raw_valid':n not in HELD,'feedback_age_s':None if n in HELD else .01} for i,n in enumerate(NAMES)]
    p.leader=SimpleNamespace(lock=threading.RLock(),mapping=mapping(),following=None,busy=lambda:None,state=lambda:s)
    calls=[]
    class Target:
        def driver_state(self):calls.append('state');return {'contract':{'fixture':True}}
        def observation(self,*a):pytest.fail('no camera allowed for leader follow without recording')
        def begin(self,body,key):
            assert body['record'] is False and body['source']=='leader';calls.append('begin')
            q=[0.]*14;q[6]=.6;q[13]=-.4
            return {'id':'session','last_target_rad':q,'spec':body}
        def update(self,sid,body):calls.append('update');assert body['position_rad'][6]==.6;return {'seq':body['seq']}
        def stop(self,sid):calls.append('stop');return {'state':'STOPPED'}
        def close(self):pass
    job,_=p.new_job('follow-control',{'source':'leader','mode':'hardware','duration_s':.05,'record':False,'cameras':['left']})
    run(p,job,target_factory=Target)
    assert p.db.get('job',job['id'])['state']=='SUCCEEDED'
    assert calls[0]=='state' and 'update' in calls and calls[-1]=='stop'
    assert not list((p.var/'datasets').iterdir())


def test_cancel_during_readonly_check_cannot_begin_hardware_session(tmp_path):
    p=platform(tmp_path);s=state()
    p.leader=SimpleNamespace(lock=threading.RLock(),mapping=mapping(),following=None,busy=lambda:None,state=lambda:s)
    job,_=p.new_job('follow-control',{'source':'leader','mode':'hardware','duration_s':1,'record':False,'cameras':['left']})
    class Target:
        def driver_state(self):p.stops[job['id']].set();return {'contract':{}}
        def begin(self,*a):pytest.fail('cancelled before begin')
        def close(self):pass
    run(p,job,target_factory=Target)
    assert p.db.get('job',job['id'])['state']=='CANCELLED' and p.leader.following is None


def test_relative_start_preserves_robot_pose_and_tracks_only_teacher_delta(tmp_path):
    p=platform(tmp_path);calls=[];reads=[0]
    def source():
        reads[0]+=1;s=state();s['seq']=reads[0]
        if reads[0]>1:s['position_rad'][0]+=.02
        return s
    p.leader=SimpleNamespace(lock=threading.RLock(),mapping=mapping(),following=None,busy=lambda:None,state=source)
    initial=[.5]*14;initial[6]=.6;initial[13]=-.4
    class Target:
        def begin(self,body,key):return {'id':'session','last_target_rad':initial[:],'spec':body}
        def update(self,sid,body):calls.append(copy.deepcopy(body));return {'seq':body['seq']}
        def stop(self,sid):return {'state':'STOPPED'}
        def state(self,*a):pytest.fail('relative start must not run absolute alignment loop')
        def close(self):pass
    job,_=p.new_job('follow-control',{'source':'leader','mode':'rehearsal','duration_s':.12,'record':False,'start_mode':'relative'})
    run(p,job,target_factory=Target)
    j=p.db.get('job',job['id']);assert j['state']=='SUCCEEDED'
    assert calls and all(v.get('phase','following')=='following' for v in calls)
    for v in calls:
        assert v['position_rad'][0]==pytest.approx(.52)
        assert v['position_rad'][1:]==pytest.approx(initial[1:])
    assert j['result']['start_mode']=='relative' and j['result']['leader_offsets_rad'][0]==pytest.approx(.49)
