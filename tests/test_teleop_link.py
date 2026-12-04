import copy
import json
import pytest
from fastapi.testclient import TestClient
from xr_lerobot.action_adapter import JOINT_NAMES
from xr_lerobot.app import create_app
from xr_lerobot.core import Platform
from xr_lerobot.teleop_link import inspect_input


def body():
    return dict(request_id='check1',joint_names=JOINT_NAMES,unit='rad',coordinate_space='vendor_input',
                raw_rad=[.1]*14,raw_ready=True,target_rad=None)


def snapshot():
    return {'contract':{'joint_names':JOINT_NAMES,'coordinate_space':'logical_joint','unit':'rad','calibration_sha256':'hash'},
            'state':{'contract_version':3,'joints':[dict(side=n.split('_')[0],index=int(n[-1]),valid=True,
                 joint_position_rad=.2,feedback_age_us=10000) for n in JOINT_NAMES]}}


def test_official_raw_is_never_silently_used_as_logical_target():
    r=inspect_input(body(),snapshot(),{'device_id':'h1'},False)
    assert r['feedback_ready'] and not r['target_ready']
    assert not r['stream_ready'] and not r['loaded_calibration_matches']
    assert all(j['target_rad'] is None and j['robot_rad']==.2 and j['source_raw_rad']==.1 for j in r['rows'])
    assert r['execution'] is False and r['motion_sent'] is False
    assert len(r['blockers'])==4


def test_calibrated_targets_remain_diagnostics_even_when_all_software_ready():
    b=body();b.update(target_rad=[.3]*14,target_space='logical_joint',leader_profile_version='master',mapping_version='map')
    s=snapshot();s['state'].update(stream_protocol=1,calibration_sha256='hash')
    r=inspect_input(b,s,{},True)
    assert r['target_ready'] and r['stream_ready'] and r['loaded_calibration_matches']
    assert r['rows'][0]['difference_rad']==pytest.approx(.1)
    assert r['blockers']==[]
    assert r['warnings']==['真实跟随前仍需现场确认同零姿态和逐轴方向']
    assert r['motion_sent'] is False


@pytest.mark.parametrize('patch',[{'raw_rad':[0]*13},{'raw_rad':[float('nan')]*14},{'raw_rad':[True]*14},
    {'unit':'deg'},{'coordinate_space':'logical_joint'},{'joint_names':JOINT_NAMES[::-1]},
    {'target_rad':[0]*14},{'target_rad':[0]*14,'target_space':'logical_joint','leader_profile_version':'p','mapping_version':'m','raw_ready':False}])
def test_invalid_input_rejected(patch):
    b=body();b.update(patch)
    with pytest.raises(ValueError):inspect_input(b,snapshot(),{},False)


@pytest.mark.parametrize('patch',[{'valid':False},{'feedback_age_us':-1},{'feedback_age_us':200001},{'joint_position_rad':None},{'joint_position_rad':float('nan')}])
def test_stale_feedback_not_presented_as_current(patch):
    s=snapshot();s['state']['joints'][0].update(patch)
    r=inspect_input(body(),s,{},False)
    assert not r['feedback_ready'] and r['rows'][0]['robot_rad'] is None


def test_duplicate_robot_joints_rejected():
    s=snapshot();s['state']['joints'][1]=s['state']['joints'][0]
    with pytest.raises(ValueError,match='不完整'):inspect_input(body(),s,{},False)


def platform(tmp_path,role):
    return Platform(tmp_path,{'role':role,'name':'test','host':'192.168.3.32','port':8092,'min_free_bytes':0})


def test_receiver_only_uses_readonly_snapshot(monkeypatch,tmp_path):
    p=platform(tmp_path,'collector');calls=[]
    monkeypatch.setattr('xr_lerobot.teleop_link.read_snapshot',lambda p:(calls.append('snapshot') or snapshot()))
    with TestClient(create_app(p,False),base_url='http://test:8092') as c:
        r=c.post('/api/v1/teleop/inspect',json=body())
        assert r.status_code==200 and r.json()['motion_sent'] is False
        assert calls==['snapshot'] and p.follow_execution.live_id is None
        assert c.get('/api/v1/leader/robot-link?target_device_id=peer').status_code==403


def test_trainer_requires_paired_collector(tmp_path):
    p=platform(tmp_path,'trainer')
    with TestClient(create_app(p,False),base_url='http://test:8092') as c:
        assert c.post('/api/v1/teleop/inspect',json=body()).status_code==403
        r=c.get('/api/v1/leader/robot-link?target_device_id=unpaired');assert r.status_code==409
        p.db.put('peer','trainer',{'role':'trainer'})
        assert c.get('/api/v1/leader/robot-link?target_device_id=trainer').status_code==409


def test_sender_transmits_raw_and_validates_round_trip_without_motion(monkeypatch,tmp_path):
    p=platform(tmp_path,'trainer');p.db.put('peer','robot',{'role':'collector','device_id':'robot'})
    with TestClient(create_app(p,False),base_url='http://test:8092') as c:
        state={'joints':[{'raw_rad':.4} for n in JOINT_NAMES], 'valid':False,'raw_ready':True,
               'leader_profile_version':None,'mapping_version':'map','seq':8,'source_layout':'vendor-handheld-v1'}
        monkeypatch.setattr(p.leader,'state',lambda:state)
        sent=[]
        class Client:
            def __enter__(self):return self
            def __exit__(self,*a):pass
            def post(self,path,json):
                sent.append((path,copy.deepcopy(json)))
                reply=inspect_input(json,snapshot(),{'device_id':'robot'},False)
                class Response:
                    def raise_for_status(self):pass
                    def json(self):return reply
                return Response()
        monkeypatch.setattr(p,'peer_client',lambda peer,timeout:Client())
        r=c.get('/api/v1/leader/robot-link?target_device_id=robot');assert r.status_code==200
        assert r.json()['network_verified'] and r.json()['source_seq']==8
        assert sent[0][0]=='/api/v1/teleop/inspect' and sent[0][1]['target_rad'] is None
        assert sent[0][1]['raw_rad']==[.4]*14
        assert p.db.all('job')==[]


def test_readonly_hold_j7_uses_robot_position_without_command_or_roller():
    b=body();b.update(held_joint_names=['left_joint_7','right_joint_7'],target_rad=[.1]*14,
        target_space='logical_joint',leader_profile_version='profile',mapping_version='hold-map')
    b['raw_rad'][6]=None;b['raw_rad'][13]=None;b['target_rad'][6]=None;b['target_rad'][13]=None
    s=snapshot()
    r=inspect_input(b,s,{},False)
    assert r['target_ready'] and not r['motion_sent']
    for i in (6,13):
        assert r['rows'][i]['held'] and r['rows'][i]['target_rad']==r['rows'][i]['robot_rad']
        assert r['rows'][i]['difference_rad']==0


def test_stale_input_does_not_claim_saved_calibration_was_lost():
    b=body();b.update(raw_ready=False,calibration_ready=True,leader_profile_version='saved',
        source_blockers=['左示教臂 J1–J7：反馈陈旧'])
    r=inspect_input(b,snapshot(),{},True)
    assert '左示教臂 J1–J7：反馈陈旧' in r['blockers']
    assert not any('未应用' in v or '未完成' in v for v in r['blockers'])


def test_missing_input_returns_local_reason_without_network_or_motion(monkeypatch,tmp_path):
    p=platform(tmp_path,'trainer');p.db.put('peer','robot',{'role':'collector','device_id':'robot',
        'incoming_token':'private-in','outgoing_token':'private-out','cert':'private-cert'})
    with TestClient(create_app(p,False),base_url='http://test:8092') as c:
        state={'joints':[{'raw_rad':None} for _ in JOINT_NAMES],'valid':False,'raw_ready':False,
            'control_raw_ready':False,'calibration_ready':True,'seq':1,'source_layout':'vendor-handheld-v1',
            'readiness_errors':['左示教臂 J1–J7：未收到完整反馈']}
        monkeypatch.setattr(p.leader,'state',lambda:state)
        monkeypatch.setattr(p,'peer_client',lambda *a,**k:pytest.fail('must not contact robot without complete source'))
        r=c.get('/api/v1/leader/robot-link?target_device_id=robot')
        assert r.status_code==200 and r.json()['calibration_ready'] is True
        assert r.json()['blockers']==state['readiness_errors'] and r.json()['motion_sent'] is False
        assert not {'incoming_token','outgoing_token','cert'}&r.json()['device'].keys()


def test_readonly_ros_probe_with_no_teach_arm_data(monkeypatch, tmp_path):
    from types import SimpleNamespace

    p = platform(tmp_path, 'trainer')
    p.db.put('peer', 'robot', {'role': 'collector', 'device_id': 'robot'})
    with TestClient(create_app(p, False), base_url='http://test:8092') as client:
        calls = []
        monkeypatch.setattr(p.leader, 'state', lambda: {
            'raw_ready': False, 'seq': 3, 'source_layout': 'vendor-handheld-v1',
        })
        monkeypatch.setattr(p, 'ros_transport', SimpleNamespace(
            ready=True, error=None, ensure_peer=lambda did, timeout: calls.append((did, timeout)),
            close=lambda: None))
        monkeypatch.setattr(p, 'peer_client', lambda *a, **k: pytest.fail('no robot HTTP motion calls'))
        result = client.get('/api/v1/leader/robot-link?target_device_id=robot').json()
    assert calls == [('robot', 3)]
    assert result['ros_ready'] and result['ros_error'] is None and result['motion_sent'] is False


def test_wired_diagnostic_reads_native_feedback_without_paired_service(monkeypatch, tmp_path):
    from types import SimpleNamespace

    p = platform(tmp_path, 'trainer')
    p.config['ros_direct_wired'] = True
    monkeypatch.setattr('xr_lerobot.discovery.Discovery', lambda *a: pytest.fail('wired mode must not start LAN discovery'))
    with TestClient(create_app(p), base_url='http://test:8092') as client:
        monkeypatch.setattr(p.leader, 'state', lambda: {
            'raw_ready': False, 'seq': 3, 'source_layout': 'vendor-handheld-v1',
        })
        monkeypatch.setattr(p, 'ros_transport', SimpleNamespace(
            ready=True, close=lambda: None,
            wired_snapshot=lambda: {'position_rad': [0.] * 14, 'feedback_age_s': .01},
            wired_status=lambda: {'commands_ready': False, 'health_ready': True,
                                  'competing_publishers': ['/xr_body_gateway']},
            wired_aux_snapshot=lambda: {},
            ensure_peer=lambda *a, **k: pytest.fail('must not use legacy DDS probe')))
        monkeypatch.setattr(p, 'peer_client', lambda *a, **k: pytest.fail('must not use robot HTTP'))
        catalog = client.get('/api/v1/leader/wired-h1').json()
        assert catalog['feedback_ready'] and catalog['health_ready'] and not catalog['commands_ready']
        assert catalog['competing_publishers'] == ['/xr_body_gateway']
        assert client.get('/api/v1/leader/robot-link').status_code == 404
        assert not p.db.all('job')
