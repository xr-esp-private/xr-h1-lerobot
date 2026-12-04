import copy
import json
import math
import time
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from xr_lerobot.app import create_app
from xr_lerobot.core import Platform, validate_manifest, digest
from xr_lerobot.leader.native import Core
from xr_lerobot.leader.transport import Parser, SerialTransport
from xr_lerobot.leader.calibration import Calibration,NAMES,preview
from xr_lerobot.leader.reader import Leader

@pytest.fixture
def p(tmp_path): return Platform(tmp_path,{"role":"trainer","name":"test","host":"192.168.5.41","port":8092,"min_free_bytes":0})
@pytest.fixture(scope="module")
def core(): return Core()

def payload(joint=1,status=0): return bytes([joint|status<<4,0x80,0,0x7f,0xf7,0xff,30,31])
def packet(joint=1,status=0): return b'\xaa\x11\x08'+(0x10+joint).to_bytes(4,'little')+payload(joint,status)+b'\x55'

def wait_for(fn):
    end=time.monotonic()+3
    while time.monotonic()<end:
        if fn(): return
        time.sleep(.01)
    assert fn()

class FakeTransport:
    instances=[]
    def __init__(self,device,baud,core,confirmed):
        self.device=device;self.confirmed=confirmed;self.frames=[];self.live=True;self.closed=False
        self.instances.append(self)
    def receive(self): return [(0x10+j,payload(j)) for j in range(1,8)] if self.live else []
    def query(self,j): self.frames.append(('query',j))
    def disable(self,j): self.frames.append(('disable',j))
    def close(self): self.closed=True

@pytest.fixture
def leader(p,core):
    m=Leader(p,FakeTransport,lambda:core)
    yield m
    p.closing.set();m.disconnect(closing=True)

def both(m):
    m.connect('left','left-usb');m.connect('right','right-usb');wait_for(lambda:m.state()['raw_ready'])

def full_calibration(c):
    for name in NAMES:
        side=name.split('_')[0]
        for k,v in [('zero',0),('a',-1),('b',1)]: c.capture(name,k,v,side+'-usb')

def test_protocol_fragment_resync_and_bounded_noise():
    parser=Parser();assert parser.feed(b'noise'*20000)==[];assert len(parser.buffer)<16
    assert parser.feed(packet()[:9])==[]
    assert parser.feed(packet()[9:])==[(0x11,payload())]
    wrong=bytearray(packet());wrong[7]=2
    assert parser.feed(wrong+packet(7))==[(0x17,payload(7))]
    assert parser.rejected>0

def test_native_uses_robot_contract(core):
    value=core.decode(1,0x11,payload())
    assert value['status']==0 and value['raw_rad']==pytest.approx(12.5/65535)
    assert core.decode(1,0x12,payload()) is None
    assert core.decode(2,0x12,payload()) is None
    # Core DM4340 velocity scale is 8, not candidate SDK's 10.
    assert value['velocity_rad_s']==pytest.approx(-8/4095)
    c={'motor_reference_rad':.7,'direction':-1,'joint_rad_per_motor_rad':2,'joint_reference_rad':.1}
    assert core.position(.9,c)==pytest.approx(-.3)
    assert math.isnan(core.position(.9,{**c,'joint_rad_per_motor_rad':-1}))

def test_tx_whitelist_and_passive_no_write(core):
    class Serial:
        def __init__(self): self.frames=[]
        def write(self,data): self.frames.append(bytes(data));return len(data)
    t=SerialTransport.__new__(SerialTransport);t.core=core;t.confirmed=False;t.serial=Serial()
    with pytest.raises(ValueError):t.query(1)
    assert not t.serial.frames
    t.confirmed=True
    for j in range(1,8):t.query(j);t.disable(j)
    assert len(t.serial.frames)==14
    for i,f in enumerate(t.serial.frames):
        j=i//2+1
        assert len(f)==30 and f[:5]==b'\x55\xaa\x1e\x03\x01'
        assert int.from_bytes(f[13:17],'little')==(0x7ff if i%2==0 else j)
        assert f[21:29]==(bytes([j,0,0xcc,0,0,0,0,0]) if i%2==0 else b'\xff'*7+b'\xfd')
    with pytest.raises(ValueError):t.disable(8)

def test_two_adapters_identity_freshness_and_disconnect(leader):
    leader.connect('left','left-usb')
    with pytest.raises(ValueError,match='两个独立'):leader.connect('right','left-usb')
    assert not leader.state()['raw_ready']
    leader.connect('right','right-usb');wait_for(lambda:leader.state()['raw_ready'])
    assert not leader.state()['valid'] # no fake logical joints before calibration
    leader.arms['right']['transport'].live=False
    time.sleep(.23)
    assert not leader.state()['raw_ready']
    leader.disconnect('right')
    assert all(j['feedback_age_s'] is None for j in leader.state()['joints'][7:])
    assert all(kind in ('query','disable') for a in leader.arms.values() for kind,j in a['transport'].frames)


def test_stale_left_input_preserves_calibration_and_reports_side(leader):
    both(leader);full_calibration(leader.calibration);leader.calibration.apply()
    leader.arms['left']['transport'].live=False
    time.sleep(.24)
    state=leader.state()
    assert state['calibration_ready'] and not state['valid']
    assert any('左示教臂' in v and '陈旧' in v for v in state['readiness_errors'])
    assert not any('未应用' in v for v in state['readiness_errors'])
    with pytest.raises(ValueError,match='左示教臂.*陈旧'):preview(state,leader.mapping)

def test_calibration_applies_to_selected_side_after_usb_port_change(leader):
    both(leader)
    with pytest.raises(ValueError,match='一秒'):leader.capture(NAMES[:7],'zero')
    time.sleep(1.1)
    assert leader.capture(NAMES[:7],'zero')['completed']==7
    full_calibration(leader.calibration);first=leader.calibration.apply()
    assert leader.state()['valid']
    leader.calibration.capture(NAMES[0],'b',1.2,'left-usb');second=leader.calibration.apply()
    assert first['id']!=second['id']
    leader.calibration.rollback(first['id']);assert leader.calibration.active['id']==first['id']
    before=leader.state()['position_rad']
    leader.disconnect('left');leader.connect('left','new-usb-port');wait_for(lambda:leader.state()['valid'])
    assert leader.state()['position_rad']==before
    with pytest.raises(ValueError,match='更换'):leader.calibration.capture(NAMES[0],'zero',0,'new-usb-port')

def test_incomplete_and_semantic_direction(p,core):
    c=Calibration(p)
    with pytest.raises(ValueError):c.apply()
    full_calibration(c)
    c.capture(NAMES[0],'a',1,'left-usb');c.capture(NAMES[0],'b',-1,'left-usb')
    profile=c.apply();assert profile['joints'][NAMES[0]]['direction']==-1
    assert core.position(.5,profile['joints'][NAMES[0]])==-.5
    c.capture(NAMES[0],'b',1.01,'left-usb')
    with pytest.raises(ValueError,match='4°'):c.apply()
    assert Calibration(p).active['id']==profile['id']

def test_mapping_reorders_and_rejects_bad_contract(leader):
    state={'joint_names':list(reversed(NAMES)),'position_rad':list(reversed(range(14))),'valid':True,'leader_profile_version':'v1'}
    assert preview(state,leader.mapping)['position_rad']==list(range(14))
    for bad in ({**state,'joint_names':NAMES[:-1]+[NAMES[0]]},{**state,'valid':False},{**state,'position_rad':[math.nan]*14}):
        with pytest.raises(ValueError):preview(bad,leader.mapping)
    bad=copy.deepcopy(leader.mapping);bad['joints'][0]['ratio']=-1
    with pytest.raises(ValueError):preview(state,bad)

def test_recording_seals_hashes_versions_and_no_fake_actions(leader,p):
    both(leader);full_calibration(leader.calibration);profile=leader.calibration.apply()
    spec={'task':'fixture','duration_s':1}
    job=leader.start_recording(spec,'once');assert leader.start_recording(spec,'once')['id']==job['id']
    with pytest.raises(ValueError):leader.capture(NAMES[:1],'zero')
    with pytest.raises(ValueError):leader.disconnect('left')
    wait_for(lambda:p.db.get('job',job['id'])['state'] in ('SUCCEEDED','FAILED'))
    folder=p.var/'datasets'/job['id'];m=json.loads((folder/'manifest.json').read_text())
    validate_manifest(m);assert m['source_kind']=='leader-only' and m['category']=='observation-only' and m['calibration_version']==profile['id']
    assert m['samples']>5
    for f in m['files']:assert digest(folder/f['path'])==f['sha256']
    for row in (folder/'leader.jsonl').read_text().splitlines():assert json.loads(row)['action'] is None

def test_recording_stops_on_feedback_loss(leader,p):
    both(leader);job=leader.start_recording({'task':'loss','duration_s':2},None)
    time.sleep(.06);leader.arms['left']['transport'].live=False
    wait_for(lambda:p.db.get('job',job['id'])['state']=='FAILED')
    m=json.loads((p.var/'datasets'/job['id']/'manifest.json').read_text());assert m['end_reason']=='feedback_lost'

def test_discard_and_full_disk(leader,p):
    both(leader);job=leader.start_recording({'task':'discard','duration_s':2},None)
    p.update_job(job['id'],discard=True);p.stops[job['id']].set()
    wait_for(lambda:p.db.get('job',job['id'])['state']=='CANCELLED' and not leader.recording)
    assert not (p.var/'datasets'/job['id']).exists()
    p.config['min_free_bytes']=10**20
    with pytest.raises(ValueError,match='磁盘'):leader.start_recording({'task':'full','duration_s':2},None)
    assert not leader.recording

def test_api_role_no_auto_connect_and_restart(p):
    app=create_app(p,discovery=False);client=TestClient(app,base_url='http://testserver:8092')
    assert client.get('/api/v1/leader/state').json()['arms']=={}
    assert client.post('/api/v1/leader/connect',json={'side':'left','device_id':'../ttyS1'}).status_code==409
    assert client.post('/api/v1/leader/calibration/apply',json={'confirm':True}).status_code==409
    assert client.post('/api/v1/leader/sessions',json={'task':'x'}).status_code==409
    assert client.get('/api/v1/identity').json()['capabilities']==['trainer','leader']
    secure=TestClient(app,base_url='https://testserver:8094');assert secure.get('/api/v1/leader/state').status_code==401
    p.config['role']='collector';app=create_app(p,discovery=False);client=TestClient(app,base_url='http://testserver:8092')
    assert app.state.platform.leader is None
    assert client.get('/api/v1/leader/devices').status_code==403
    assert client.post('/api/v1/leader/connect',json={'side':'left','device_id':'x'}).status_code==403


def test_wired_leader_profile_is_read_only_and_home_uses_native_zero(p):
    from xr_lerobot.leader.mapping import NATIVE_ANGLE_SOURCE

    p.config.update(ros_direct_wired=True, leader_layout='vendor-handheld-v1')
    app = create_app(p, discovery=False)
    client = TestClient(app, base_url='http://testserver:8092')
    preview = client.get('/api/v1/leader/home/preview')
    assert preview.status_code == 200
    assert preview.json()['profile_version'] == NATIVE_ANGLE_SOURCE
    state = client.get('/api/v1/leader/state').json()
    assert state['control_raw_ready'] is False and 'alignment_readiness' not in state
    assert all('方向适配' not in error for error in state['readiness_errors'])
    assert any('串口未连接' in error for error in state['readiness_errors'])
    assert client.get('/api/v1/leader/handheld-capture/button-calibration').status_code == 200
    assert client.post('/api/v1/leader/home', json={'profile_version':'old-generic-profile'}).status_code == 409
    for method, suffix in (
        ('GET','alignment'), ('POST','alignment/start'), ('POST','calibration/capture'),
        ('POST','calibration/apply'), ('POST','calibration/reset'), ('POST','calibration/rollback'),
        ('POST','mapping'), ('POST','gripper-mapping'), ('POST','sessions'),
    ):
        assert client.request(method, '/api/v1/leader/'+suffix, json={}).status_code in (404,405)
    assert client.get('/api/v1/leader/sessions').json() == []


def test_unconfirmed_silent_adapter_sends_nothing(p,core):
    class Silent(FakeTransport):
        def receive(self): return []
    m=Leader(p,Silent,lambda:core)
    try:
        m.connect('left','unknown-usb');time.sleep(.05)
        assert not m.arms['left']['transport'].frames
        assert not m.state()['arms']['left']['confirmed']
        with pytest.raises(ValueError):m.release()
    finally:m.disconnect()

def test_service_shutdown_flush_and_profile_restart(leader,p):
    both(leader);full_calibration(leader.calibration);profile=leader.calibration.apply()
    job=leader.start_recording({'task':'shutdown','duration_s':2},None)
    wait_for(lambda:(p.var/'datasets'/job['id']/'leader.jsonl').exists());time.sleep(.06)
    p.closing.set();leader.disconnect(closing=True)
    assert p.db.get('job',job['id'])['state']=='SUCCEEDED'
    assert json.loads((p.var/'datasets'/job['id']/'manifest.json').read_text())['end_reason']=='service_stop'
    restarted=Leader(Platform(p.root,p.config))
    assert restarted.calibration.active['id']==profile['id'] and restarted.state()['arms']=={}

def test_api_record_replay_and_active_dataset_blocker(p,core,monkeypatch):
    import xr_lerobot.leader_api as api
    from xr_lerobot.dataset_management import blockers
    monkeypatch.setattr(api,'Leader',lambda platform:Leader(platform,FakeTransport,lambda:core))
    app=create_app(p,discovery=False);client=TestClient(app,base_url='http://testserver:8092')
    for side in ('left','right'):
        assert client.post('/api/v1/leader/connect',json={'side':side,'device_id':side+'-usb'}).status_code==200
    m=p.leader
    try:
        wait_for(lambda:m.state()['raw_ready'])
        full_calibration(m.calibration)
        assert client.post('/api/v1/leader/calibration/apply',json={'confirm':True}).status_code==200
        body={'task':'API fixture','duration_s':2};header={'X-Idempotency-Key':'record-once'}
        job=client.post('/api/v1/leader/sessions',json=body,headers=header).json()
        assert client.post('/api/v1/leader/sessions',json=body,headers=header).json()['id']==job['id']
        assert blockers(p,job['id'])
        assert client.post('/api/v1/leader/calibration/apply',json={'confirm':True}).status_code==409
        time.sleep(.06)
        assert client.post('/api/v1/leader/sessions/'+job['id']+'/stop',json={}).status_code==200
        wait_for(lambda:not m.recording)
        response=client.get('/api/v1/leader/sessions/'+job['id']+'/replay')
        assert response.status_code==200 and response.json()['frames']
        assert not blockers(p,job['id'])
        assert response.json()['frames'][0]['valid']
    finally:m.disconnect()


def test_duplicate_usb_serials_use_physical_ports_for_both(tmp_path,monkeypatch):
    from types import SimpleNamespace
    import xr_lerobot.leader.transport as transport
    from serial.tools import list_ports
    root=tmp_path/'serial';(root/'by-id').mkdir(parents=True);(root/'by-path').mkdir()
    nodes=[tmp_path/('ttyACM'+str(i)) for i in range(2)]
    for i,node in enumerate(nodes):node.touch();(root/'by-path'/('usb-port-'+str(i))).symlink_to(node)
    (root/'by-id'/'duplicate').symlink_to(nodes[0])
    ports=[SimpleNamespace(device=str(n),vid=1,pid=2,serial_number='same') for n in nodes]
    monkeypatch.setattr(list_ports,'comports',lambda:ports)
    real_path=Path
    monkeypatch.setattr(transport,'Path',lambda p:root if str(p)=='/dev/serial' else real_path(p))
    first=transport.devices()
    assert {d['id'] for d in first}=={'by-path/usb-port-0','by-path/usb-port-1'}
    (root/'by-id'/'duplicate').unlink();(root/'by-id'/'duplicate').symlink_to(nodes[1])
    assert transport.devices()==first


def test_record_directory_failure_releases_session(leader,p,monkeypatch):
    both(leader)
    original=Path.mkdir
    def fail_dataset(path,*args,**kwargs):
        if path.parent==p.var/'datasets': raise OSError('simulated ENOSPC creating episode')
        return original(path,*args,**kwargs)
    monkeypatch.setattr(Path,'mkdir',fail_dataset)
    job=leader.start_recording({'task':'mkdir-failure','duration_s':1},None)
    wait_for(lambda:p.db.get('job',job['id'])['state']=='FAILED' and not leader.recording)
    assert 'ENOSPC' in p.db.get('job',job['id'])['error']
    assert not (p.var/'datasets'/job['id']/'manifest.json').exists()


@pytest.mark.parametrize('confirmed',[False,True])
def test_explicit_passive_mode_never_transmits_after_valid_feedback(leader,confirmed):
    leader.connect('left','left-usb',protocol_confirmed=confirmed,passive_only=True)
    wait_for(lambda:leader.state()['arms']['left']['confirmed'])
    time.sleep(.08)
    assert leader.state()['arms']['left']['connected']
    assert leader.state()['arms']['left']['passive_only']
    assert leader.arms['left']['transport'].frames==[]
    with pytest.raises(ValueError,match='仅接收'):leader.release('left')
    assert leader.arms['left']['transport'].frames==[]


def test_explicit_passive_api_never_transmits_even_when_protocol_confirmed(p,core,monkeypatch):
    import xr_lerobot.leader_api as api
    monkeypatch.setattr(api,'Leader',lambda platform:Leader(platform,FakeTransport,lambda:core))
    client=TestClient(create_app(p,discovery=False),base_url='http://testserver:8092')
    try:
        r=client.post('/api/v1/leader/connect',json={'side':'left','device_id':'left-usb','protocol_confirmed':True,'passive_only':True})
        assert r.status_code==200 and r.json()['arms']['left']['passive_only']
        wait_for(lambda:p.leader.state()['arms']['left']['confirmed'])
        time.sleep(.08)
        assert p.leader.arms['left']['transport'].frames==[]
        assert client.post('/api/v1/leader/release',json={'side':'left','confirm':True}).status_code==409
    finally:p.leader.disconnect()


def test_default_web_connection_queries_without_automatic_disable(p,core,monkeypatch):
    import xr_lerobot.leader_api as api
    monkeypatch.setattr(api,'Leader',lambda platform:Leader(platform,FakeTransport,lambda:core))
    client=TestClient(create_app(p,discovery=False),base_url='http://testserver:8092')
    try:
        response=client.post('/api/v1/leader/connect',json={'side':'left','device_id':'left-usb'})
        assert response.status_code==200
        assert response.json()['arms']['left']['query_only']
        wait_for(lambda:len(p.leader.arms['left']['transport'].frames)>=14)
        assert all(kind=='query' for kind,j in p.leader.arms['left']['transport'].frames)
        assert p.leader.state()['arms']['left']['confirmed']
    finally:p.leader.disconnect()


def test_capture_readiness_requires_stable_live_feedback(leader):
    both(leader)
    assert not leader.state()['joints'][0]['capture_ready']
    time.sleep(1.05)
    assert leader.state()['joints'][0]['capture_ready']
    leader.arms['left']['transport'].live=False
    time.sleep(.23)
    assert not leader.state()['joints'][0]['capture_ready']
    with pytest.raises(ValueError):leader.capture([NAMES[0]],'zero')


def test_calibration_workbench_candidates_match_semantic_direction(p,core):
    c=Calibration(p)
    assert c.status()['joint_semantics']['4']['zero_label']=='伸直零位'
    assert c.status()['joint_semantics']['1']['endpoint_b']['label']=='前抬'
    name=NAMES[0]
    c.capture(name,'zero',.4,'left-usb')
    c.capture(name,'a',1.4,'left-usb')
    assert c.candidate(name)['completed']==2 and c.candidate(name)['direction'] is None
    c.capture(name,'b',-.1,'left-usb')
    assert c.candidate(name)['ready'] and c.candidate(name)['direction']==-1
    assert c.candidate(name)['span_rad']==pytest.approx(1.5)
    full_calibration(c)
    for point,value in [('zero',.4),('a',1.4),('b',-.1)]:c.capture(name,point,value,'left-usb')
    profile=c.apply()['joints'][name]
    assert core.position(1.4,profile)==pytest.approx(-1)
    assert core.position(-.1,profile)==pytest.approx(.5)
    c.capture(name,'zero',2,'left-usb')
    assert not c.candidate(name)['ready']
    with pytest.raises(ValueError):c.apply()


def test_zero_direction_profile_has_no_invented_teacher_endpoints(leader):
    both(leader)
    devices={side:side+'-usb' for side in ('left','right')}
    for name in NAMES:
        leader.calibration.capture(name,'zero',0.,name.split('_')[0]+'-usb')
        row=leader.calibration.draft['joints'][name]
        row.update(verified_direction=1,direction_evidence={'name':name,'direction':1,'physical_motion_confirmed':True,'device_ids':devices})
    profile=leader.calibration.apply_zero_direction(True,True)
    assert leader.state()['valid']
    assert all('minimum_rad' not in c and 'maximum_rad' not in c for c in profile['joints'].values())
    leader.calibration.active=copy.deepcopy(profile)
    leader.calibration.active.pop('method')
    assert not leader.state()['valid']


def test_velocity_feedback_uses_active_calibration_and_short_filter(leader):
    both(leader);full_calibration(leader.calibration);leader.calibration.apply()
    with leader.lock:
        # Stop background writers while verifying velocity history deterministically.
        for arm in leader.arms.values():arm['transport'].live=False
        n=NAMES[0];c=leader.calibration.active['joints'][n];c['direction']=-1;c['joint_rad_per_motor_rad']=2
        now=time.monotonic();leader.history[n].clear()
        for at,v in ((now-.2,100.),(now-.08,.1),(now-.02,.3)):leader.history[n].append((at,0.,v))
        state=leader.state();assert state['joints'][0]['logical_velocity_rad_s']==pytest.approx(-.4)
        leader.history[n].clear();leader.history[n].append((now,0.,.002))
        assert leader.state()['joints'][0]['logical_velocity_rad_s']==0.
        # A valid 150ms-old measurement outlives the 120ms smoothing window.
        # Retain its measured velocity instead of producing a fatal None gap.
        now=time.monotonic();leader.history[n].clear()
        leader.history[n].append((now-.15,0.,.1))
        leader.samples[n].update(received_monotonic=now-.15,velocity_rad_s=.1)
        assert leader.state()['joints'][0]['logical_velocity_rad_s']==pytest.approx(-.2)
    time.sleep(.23)
    assert leader.state()['joints'][0]['logical_velocity_rad_s'] is None



def test_handheld_j7_zero_anchored_to_formula_midpoint(leader):
    """滚轮J7零位固定为厂商公式中点(0),不采用人工记录值(防记到端点)。"""
    both(leader)
    leader.p.config['leader_layout']='vendor-handheld-v1'
    devices={side:side+'-usb' for side in ('left','right')}
    for name in NAMES:
        leader.calibration.capture(name,'zero',-2.0 if name.endswith('_7') else .123,name.split('_')[0]+'-usb')
        row=leader.calibration.draft['joints'][name]
        row.update(verified_direction=-1 if name.startswith('left') else 1,
            direction_evidence={'name':name,'direction':-1 if name.startswith('left') else 1,'physical_motion_confirmed':True,'device_ids':devices,'source_layout':'vendor-handheld-v1'})
    profile=leader.calibration.apply_zero_direction(True,True)
    for n,v in profile['joints'].items():
        assert v['motor_reference_rad']==(0. if n.endswith('_7') else pytest.approx(.123))


def test_official_usb_aliases_keep_device_ids_and_choose_correct_sides(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from serial.tools import list_ports
    from xr_lerobot.leader import transport

    serial_root = tmp_path / 'serial'
    (serial_root / 'by-path').mkdir(parents=True)
    nodes = [tmp_path / 'ttyACM1', tmp_path / 'ttyACM0']
    aliases = {}
    for side, suffix, node in zip(('left', 'right'), ('L', 'R'), nodes):
        node.touch()
        (serial_root / 'by-path' / side).symlink_to(node)
        alias = tmp_path / ('ttyMasterCAN' + suffix)
        alias.symlink_to(node)
        aliases[side] = str(alias)
    monkeypatch.setattr(transport, '_MASTER_ALIASES', aliases)
    monkeypatch.setattr(transport, 'Path', lambda p: serial_root if p == '/dev/serial' else Path(p))
    monkeypatch.setattr(list_ports, 'comports', lambda: [
        SimpleNamespace(device=str(node), vid=1, pid=2, serial_number='same') for node in nodes
    ])

    inventory = transport.devices()
    defaults = transport.connection_defaults(inventory, {'left': {'device_id': 'old', 'baudrate': 921600}},
                                              handheld=True)
    for side in aliases:
        device = next(d for d in inventory if d['preferred_side'] == side)
        assert device['path'] == aliases[side]
        assert defaults[side]['device_id'] == device['id'] == 'by-path/' + side


def test_official_process_blocks_before_serial_open(tmp_path, monkeypatch):
    from xr_lerobot.leader import transport
    import serial

    proc = tmp_path / 'proc'
    (proc / '123').mkdir(parents=True)
    (proc / '123/comm').write_text('arm_record_node\n')
    monkeypatch.setattr(transport, 'Path', lambda p: proc if p == '/proc' else Path(p))
    monkeypatch.setattr(transport, 'devices', lambda: [{'id': 'test', 'path': '/unused'}])
    monkeypatch.setattr(serial, 'Serial', lambda **kw: pytest.fail('must reject before opening serial'))
    with pytest.raises(ValueError, match='官方 arm_record_node'):
        transport.SerialTransport('test', 921600, None)


def test_serial_exclusive_prevents_other_program_opening_same_tty(monkeypatch):
    import errno
    import os
    import pty
    from xr_lerobot.leader import transport

    master, slave = pty.openpty()
    port = os.ttyname(slave)
    os.close(slave)
    monkeypatch.setattr(transport, 'devices', lambda: [{'id': 'test', 'path': port}])
    monkeypatch.setattr(transport, '_reject_official_node', lambda: None)
    try:
        connection = transport.SerialTransport('test', 921600, None)
        try:
            with pytest.raises(OSError) as exc:
                os.open(port, os.O_RDWR | os.O_NOCTTY)
            assert exc.value.errno == errno.EBUSY
        finally:
            connection.close()
        os.close(os.open(port, os.O_RDWR | os.O_NOCTTY))
    finally:
        os.close(master)
