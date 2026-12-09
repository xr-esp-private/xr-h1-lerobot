"""Independent base entry points; fake ROS only, no robot traffic."""
import copy
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from xr_lerobot.app import create_app
from xr_lerobot.core import Platform


@pytest.fixture
def setup(tmp_path,monkeypatch):
    p=Platform(tmp_path,{'ros_teleop_enabled':False,'allow_hardware_execution':True})
    app=create_app(p,discovery=False)
    generation=[7];calls=[]
    class Ros:
        def ensure_base(self,**kw):return generation[0]
        def base_generation(self):return generation[0]
        def wired_status(self):return {'base_ready':True}
        def wired_exchange(self,op,body,**kw):calls.append((op,body));return {'ok':True}
    p.ros_transport=Ros()
    c=p.handheld_capture
    c.leader.arms={'right':{'connected':True}}
    c.leader.handheld={'right':{'seq':1,'received_monotonic':time.monotonic(),'buttons':[False]*5}}
    client=TestClient(app,base_url='http://test:8092')
    yield p,c,client,calls,generation
    p.closing.set();c.base_motion.disarm()


PREFIX='/api/v1/leader/base-control'
MAPPING={'forward':{'side':'right','bit':0,'active_high':True},'linear_speed_m_s':.2}


def test_mapping_and_checkbox_do_not_require_task_camera_pose_or_arm_session(setup):
    p,c,client,calls,generation=setup
    assert not c.enabled and c.sid is None
    assert client.get(PREFIX).json()['enabled'] is False
    response=client.post(PREFIX+'/configure',json=MAPPING)
    assert response.status_code==200,response.text
    assert p.db.get('leader','handheld-capture')['base_motion']['forward']['side']=='right'
    response=client.post(PREFIX+'/enable',json={'enabled':True})
    assert response.status_code==200,response.text
    assert response.json()['enabled'] is True and calls==[]
    assert not c.enabled and c.sid is None
    assert client.post(PREFIX+'/configure',json=MAPPING).status_code==409
    assert client.post(PREFIX+'/enable',json={'enabled':False}).json()['enabled'] is False
    assert calls==[]  # Merely enabling/disabling an idle card never sends velocity.


def test_capture_settings_and_mapping_are_preserved_and_conflicts_rejected(setup):
    p,c,client,calls,generation=setup
    c.config={'task':'keep','cameras':['head'],'start':{'side':'right','bit':0,'active_high':True}}
    before=copy.deepcopy(c.config)
    response=client.post(PREFIX+'/configure',json=MAPPING)
    assert response.status_code==409 and c.config==before
    response=client.post(PREFIX+'/configure',json={'forward':{'side':'right','bit':4}})
    assert response.status_code==200,response.text
    assert all(c.config[k]==v for k,v in before.items())


def test_validation_and_stale_input_refuse_enable_without_any_control_packets(setup):
    p,c,client,calls,generation=setup
    assert client.post(PREFIX+'/enable',json={'enabled':True}).status_code==409
    assert client.post(PREFIX+'/configure',json={**MAPPING,'linear_speed_m_s':.5}).status_code==409
    assert client.post(PREFIX+'/configure',json=MAPPING).status_code==200
    c.leader.handheld['right']['received_monotonic']-=1
    response=client.post(PREFIX+'/enable',json={'enabled':True})
    assert response.status_code==409 and '反馈' in response.json()['detail']
    assert not c.base_motion.enabled and calls==[]


def test_new_controller_loads_mapping_but_does_not_restore_enabled_state(setup):
    from xr_lerobot.handheld_base import HandheldBase
    p,c,client,calls,generation=setup
    client.post(PREFIX+'/configure',json=MAPPING)
    assert client.post(PREFIX+'/enable',json={'enabled':True}).status_code==200
    fresh=HandheldBase(c)
    assert fresh.public()['enabled'] is False and fresh.public()['config']['forward']['bit']==0


def test_capture_config_commit_and_base_enable_are_serialized(setup,monkeypatch):
    import threading
    from xr_lerobot import handheld_capture
    p,c,client,calls,generation=setup
    c.config={'base_motion':MAPPING}
    entered=threading.Event();release=threading.Event();ensure_called=threading.Event();errors=[]
    original=handheld_capture.motion_config
    def paused(value):
        entered.set();assert release.wait(2);return original(value)
    monkeypatch.setattr(handheld_capture,'motion_config',paused)
    def ensure(**kw):ensure_called.set();return 7
    p.ros_transport.ensure_base=ensure
    body={'task':'keep','cameras':['head'],'target_device_id':'wired-h1',
          **{name:{'side':'left','bit':i} for i,name in enumerate(['start','stop','save','toggle'])},
          'base_motion':{'forward':{'side':'right','bit':4}}}
    def run(fn):
        try:fn()
        except Exception as exc:errors.append(exc)
    config_thread=threading.Thread(target=lambda:run(lambda:c.configure(body)))
    enable_thread=threading.Thread(target=lambda:run(lambda:c.base_motion.set_enabled({'enabled':True})))
    config_thread.start();assert entered.wait(1);enable_thread.start()
    try:
        assert not ensure_called.wait(.05)
    finally:
        c.leader.handheld['right']['received_monotonic']=time.monotonic()
        release.set();config_thread.join(2);enable_thread.join(2)
    assert not config_thread.is_alive() and not enable_thread.is_alive() and not errors
    assert ensure_called.is_set() and c.base_motion.enabled
    assert c.config['base_motion']['forward']['bit']==4


def test_base_readiness_does_not_require_arm_feedback_or_arm_command_ownership(tmp_path):
    from xr_lerobot.ros_transport import RosTransport
    p=SimpleNamespace(root=tmp_path,config={})
    ros=RosTransport(p)
    ros.current=SimpleNamespace(generation=7,ready=True,failed=False,process=SimpleNamespace(poll=lambda:None))
    ros.wired_graph={'base_ready':True,'commands_ready':False,'health_ready':False}
    assert ros.ensure_base(timeout=0)==7 and ros.base_generation()==7
    ros.wired_graph['base_ready']=False
    ros.wired_graph['base_competing_publishers']=['/joystick']
    with pytest.raises(ValueError,match='发布通道'):ros.ensure_base(timeout=0)


def test_capture_checkbox_defaults_off_and_stops_previous_test_authorization(setup):
    p,c,client,calls,generation=setup
    c.config={'task':'fixture','target_device_id':'wired-h1','base_motion':MAPPING}
    c.voice=SimpleNamespace(status=lambda:{'available':True})
    assert c.base_motion.set_enabled({'enabled':True})['enabled']
    response=c.enable({'confirm':True,'supported':True,'setup_pose':True})
    assert response['enabled'] and response['motion_buttons_enabled'] is False
    assert not c.base_motion.enabled and calls==[]


def test_capture_can_explicitly_authorize_then_revoke_motion_without_test_checkbox(setup):
    p,c,client,calls,generation=setup
    client.post(PREFIX+'/configure',json=MAPPING)
    c.enabled=True;c.token='capture-token';c.state='RECORDING'
    response=client.post('/api/v1/leader/handheld-capture/motion-buttons',json={'enabled':True})
    assert response.status_code==200,response.text
    assert response.json()['motion_buttons_enabled'] and c.base_motion.mode=='capture'
    assert calls==[]  # Checking permission does not itself publish speed.
    assert client.post(PREFIX+'/enable',json={'enabled':True}).status_code==409
    response=client.post('/api/v1/leader/handheld-capture/motion-buttons',json={'enabled':False})
    assert response.status_code==200 and not response.json()['motion_buttons_enabled']
    assert not c.base_motion.enabled


def test_capture_opt_in_is_per_round_and_not_persisted(setup):
    p,c,client,calls,generation=setup
    c.config={'task':'fixture','target_device_id':'wired-h1','base_motion':MAPPING}
    c.voice=SimpleNamespace(status=lambda:{'available':True})
    c.enable({'confirm':True,'supported':True,'setup_pose':True,'motion_buttons_enabled':True})
    assert c.motion_buttons_enabled and c.base_motion.mode=='capture'
    assert not (p.db.get('leader','handheld-capture') or {}).get('motion_buttons_enabled')
    c.enabled=False;c.state='DISABLED'
    c.enable({'confirm':True,'supported':True,'setup_pose':True})
    assert not c.motion_buttons_enabled and not c.base_motion.enabled


def test_old_failed_capture_permission_request_cannot_revoke_newer_authorization(setup):
    import threading
    p,c,client,calls,generation=setup
    c.config={'base_motion':MAPPING};c.enabled=True;c.state='RECORDING';c.token='round'
    entered=threading.Event();release=threading.Event();errors=[];count=[0]
    def ensure(**kw):
        count[0]+=1
        if count[0]==1:entered.set();assert release.wait(2)
        return 7
    p.ros_transport.ensure_base=ensure
    def first():
        try:c.set_motion_buttons({'enabled':True})
        except ValueError as exc:errors.append(str(exc))
    thread=threading.Thread(target=first);thread.start();assert entered.wait(1)
    try:
        c.set_motion_buttons({'enabled':False})
        c.leader.handheld['right']['received_monotonic']=time.monotonic()
        c.set_motion_buttons({'enabled':True})
    finally:release.set();thread.join(2)
    assert not thread.is_alive() and errors
    assert c.motion_buttons_enabled and c.base_motion.enabled and c.base_motion.mode=='capture'


def test_fresh_install_has_verified_factory_button_directions_without_writing_user_file(setup):
    from xr_lerobot.handheld_buttons import DEFAULT_BUTTON_CALIBRATION
    p,c,client,calls,generation=setup
    response=client.get('/api/v1/leader/handheld-capture/button-calibration')
    assert response.status_code==200
    assert response.json()=={'calibration':DEFAULT_BUTTON_CALIBRATION,'source':'default'}
    assert response.json()['calibration']['right']=={'up':3,'down':1,'left':4,'right':2,'center':0}
    assert not (p.var/'handheld-button-calibration.json').exists()


def test_existing_user_button_calibration_overrides_factory_defaults(setup):
    from xr_lerobot.handheld_capture import HandheldCapture
    p,c,client,calls,generation=setup
    custom={side:{'up':0,'down':1,'left':2,'right':3,'center':4} for side in ['left','right']}
    response=client.post('/api/v1/leader/handheld-capture/button-calibration',json=custom)
    assert response.status_code==200,response.text
    assert response.json()=={'calibration':custom,'source':'saved'}
    path=p.var/'handheld-button-calibration.json';saved=path.read_bytes()
    restored=HandheldCapture(p)
    assert restored.button_calibration==custom and restored.button_calibration_source=='saved'
    assert path.read_bytes()==saved


def test_invalid_saved_calibration_is_not_silently_overwritten_by_defaults(setup):
    from xr_lerobot.handheld_capture import HandheldCapture
    p,c,client,calls,generation=setup
    path=p.var/'handheld-button-calibration.json';path.write_text('{broken')
    restored=HandheldCapture(p)
    assert restored.button_calibration is None and restored.button_calibration_source=='invalid'
    assert path.read_text()=='{broken'


def test_malformed_saved_button_values_do_not_break_service_initialization(setup):
    import json
    from xr_lerobot.handheld_capture import HandheldCapture
    from xr_lerobot.handheld_buttons import DEFAULT_BUTTON_CALIBRATION
    p,c,client,calls,generation=setup
    path=p.var/'handheld-button-calibration.json'
    for value in [[],{}]:
        malformed=copy.deepcopy(DEFAULT_BUTTON_CALIBRATION);malformed['left']['up']=value
        raw=json.dumps(malformed);path.write_text(raw)
        restored=HandheldCapture(p)
        assert restored.button_calibration is None and restored.button_calibration_source=='invalid'
        assert path.read_text()==raw
