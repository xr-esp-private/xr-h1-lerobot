import copy
import threading
from types import SimpleNamespace
import pytest
from xr_lerobot.core import Platform
from xr_lerobot.leader.calibration import Calibration,NAMES
from xr_lerobot.leader.alignment import Alignment

@pytest.fixture
def observer(tmp_path):
    p=Platform(tmp_path,{'role':'trainer','name':'test','host':'192.168.5.41','port':8092,'min_free_bytes':0})
    snapshot={'joints':[{'name':n,'raw_rad':0.,'raw_valid':True,'capture_ready':True} for n in NAMES],
        'arms':{s:{'device_id':s+'-usb'} for s in ('left','right')},'raw_ready':True,'session_id':'first'}
    clock=[0.]
    leader=SimpleNamespace(lock=threading.RLock(),calibration=Calibration(p),state=lambda:copy.deepcopy(snapshot),busy=lambda:None)
    return Alignment(leader,lambda:clock[0]),snapshot,clock

@pytest.mark.parametrize('delta,direction',[(.2,1),(-.2,-1)])
def test_auto_direction_requires_human_semantic_confirmation(observer,delta,direction):
    a,s,t=observer
    with pytest.raises(ValueError):a.start(NAMES[0],False)
    a.start(NAMES[0],True)
    assert a.check()['state']=='OBSERVING'
    s['joints'][0]['raw_rad']=delta
    s['joints'][0]['capture_ready']=False
    assert a.check()['state']=='OBSERVING'
    s['joints'][0]['capture_ready']=True
    r=a.check();assert r['state']=='PASSED' and r['direction']==direction
    assert r['scale_verified'] is False and r['zero_pose_verified'] is False
    with pytest.raises(ValueError):a.save(False)
    assert a.save(True)['state']=='SAVED'
    row=a.leader.calibration.draft['joints'][NAMES[0]]
    assert row['verified_direction']==direction
    assert not any(k in row for k in ['a','b','zero'])
    assert row['direction_evidence']['physical_motion_confirmed']

def test_other_axes_moving_do_not_block_or_override_target_direction(observer):
    a,s,t=observer
    for j in s['joints'][1:7]:j['capture_ready']=False;j['raw_valid']=False
    a.start(NAMES[0],True)
    s['joints'][0]['raw_rad']=-.2
    for j in s['joints'][1:7]:j['raw_rad']=3.
    r=a.check();assert r['state']=='PASSED' and r['direction']==-1
    assert r['observed_names']==[NAMES[0]]


def test_only_other_axes_moving_does_not_invent_target_direction(observer):
    a,s,t=observer;a.start(NAMES[0],True)
    s['joints'][1]['raw_rad']=.2
    r=a.check();assert r['state']=='OBSERVING' and r['direction'] is None
    with pytest.raises(ValueError):a.save(True)

@pytest.mark.parametrize('change', ['timeout','stale','reconnect','too_large'])
def test_invalid_readings_and_expiry_fail_closed(observer,change):
    a,s,t=observer;a.start(NAMES[0],True)
    if change=='timeout':t[0]=91
    elif change=='stale':s['raw_ready']=False;s['joints'][0]['raw_valid']=False
    elif change=='reconnect':s['session_id']='second'
    else:s['joints'][0]['raw_rad']=1.
    assert a.check()['state'] in ('EXPIRED','FAILED')
    with pytest.raises(ValueError):a.save(True)

def test_cancel_and_unstable_baseline(observer):
    a,s,t=observer;s['joints'][0]['capture_ready']=False
    with pytest.raises(ValueError):a.start(NAMES[0],True)
    s['joints'][0]['capture_ready']=True;a.start(NAMES[0],True)
    assert a.cancel()['state']=='CANCELLED'
    assert a.check()['state']=='CANCELLED'

def test_zero_direction_profile_requires_all_checks_and_operator_scale(observer):
    a,s,t=observer;c=a.leader.calibration
    with pytest.raises(ValueError):c.apply_zero_direction(True,True)
    for index,name in enumerate(NAMES):
        for j in s['joints']:j['raw_rad']=0.
        c.capture(name,'zero',0.,name.split('_')[0]+'-usb')
        a.start(name,True);s['joints'][index]['raw_rad']=.2 if index%2==0 else -.2
        assert a.check()['state']=='PASSED';a.save(True)
    with pytest.raises(ValueError):c.apply_zero_direction(True,False)
    with pytest.raises(ValueError):c.apply_zero_direction(False,True)
    profile=c.apply_zero_direction(True,True)
    assert profile['method']=='zero-direction/v1' and len(profile['joints'])==14
    assert profile['physical_h1_correspondence']=='pending_real_validation'
    for i,name in enumerate(NAMES):
        assert profile['joints'][name]['direction']==(1 if i%2==0 else -1)
        assert 'minimum_rad' not in profile['joints'][name]
        assert 'endpoints_motor_rad' not in profile['joints'][name]
    c.draft['devices']['left']='replacement'
    with pytest.raises(ValueError):c.apply_zero_direction(True,True)


def test_other_arm_does_not_block_single_arm_detection(observer):
    a,s,t=observer
    for row in s['joints'][7:]:row['raw_valid']=False;row['capture_ready']=False
    a.start(NAMES[0],True);s['joints'][0]['raw_rad']=.2
    assert a.check()['state']=='PASSED'


def test_missing_axis_is_reported_not_filled_with_zero(observer):
    a,s,t=observer;s['joints'][6]['raw_valid']=False;s['joints'][6]['capture_ready']=False
    r=a.start(NAMES[0],True)
    assert r['missing_names']==[NAMES[6]] and NAMES[6] not in r['observed_names']
    s['joints'][0]['raw_rad']=.2
    assert a.check()['state']=='PASSED'
    a.cancel()
    with pytest.raises(ValueError):a.start(NAMES[6],True)


def test_target_direction_stability_is_separate_from_zero_capture(observer):
    a,s,t=observer
    s['joints'][0].update(capture_ready=False,direction_capture_ready=True)
    a.start(NAMES[0],True);s['joints'][0]['raw_rad']=.2
    assert a.check()['state']=='PASSED'


def test_returning_before_success_cannot_change_latched_direction(observer):
    a,s,t=observer;a.start(NAMES[0],True)
    s['joints'][0].update(raw_rad=-.2,capture_ready=False)
    r=a.check();assert r['state']=='OBSERVING' and r['first_motion_direction']==-1
    s['joints'][0].update(raw_rad=.15,capture_ready=True)
    r=a.check();assert r['state']=='FAILED' and r['phase']=='RETURNED'
    with pytest.raises(ValueError):a.save(True)


def test_raise_then_lower_between_browser_polls_is_seen_in_history(observer):
    a,s,t=observer
    a.leader.history={NAMES[0]:[(0.,0.,0.)]}
    s['joints'][0]['received_monotonic']=0.
    a.start(NAMES[0],True)
    a.leader.history[NAMES[0]].extend([(.05,-.1,0),(.1,-.2,0),(.15,-.1,0),(.2,0.,0)])
    s['joints'][0]['raw_rad']=0.
    r=a.check();assert r['state']=='FAILED' and r['first_motion_direction']==-1
    assert r['phase']=='RETURNED'


def test_history_sampling_gap_fails_instead_of_guessing_direction(observer):
    a,s,t=observer;a.leader.history={NAMES[0]:[(0.,0.,0.)]}
    a.start(NAMES[0],True);a.leader.history[NAMES[0]].append((1.,.2,0.))
    assert a.check()['state']=='FAILED'


def test_movement_after_success_does_not_rewrite_direction(observer):
    a,s,t=observer;a.start(NAMES[0],True)
    s['joints'][0]['raw_rad']=-.2;assert a.check()['direction']==-1
    s['joints'][0]['raw_rad']=.2;assert a.check()['direction']==-1
    assert a.save(True)['direction']==-1
