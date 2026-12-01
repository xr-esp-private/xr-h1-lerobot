import importlib.util
import json
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace as NS

from fastapi.testclient import TestClient
import pytest

from test_official_training import setup, fake_worker
from xr_lerobot import training
from xr_lerobot.app import create_app
from xr_lerobot.core import atomic_json
from xr_lerobot.official_policy import create
from xr_lerobot.official_workflow import supervise, recover_session, create_session
from xr_lerobot.official_workflow import request_stop

SOURCE = Path(__file__).resolve().parents[1]


def ready(tmp_path, monkeypatch, real_source=False):
    p, manifest, spec = setup(tmp_path)
    monkeypatch.setattr(training, 'worker', fake_worker)
    job, _ = p.new_job('training', spec)
    training.train(p, job)
    mid = job['id']
    setup_file = tmp_path / 'setup.bash'; setup_file.write_text(':')
    p.config['official_runtime'] = {'python': sys.executable, 'ros_setup': str(setup_file),
        'ros_domain_id': 213, 'rmw_implementation': 'rmw_fastrtps_cpp'}
    if real_source:
        path = p.var / 'models' / mid / 'manifest.json'
        value = json.loads(path.read_text())
        value.update(policy='act', robot_model='onero_h1', source_kind='official-ros')
        atomic_json(path, value)
        p.config['allow_hardware_execution'] = True
    return p, mid


def test_observe_policy_is_local_exclusive_and_idempotent(tmp_path, monkeypatch):
    p, mid = ready(tmp_path, monkeypatch)
    job, new = create(p, {'model_id': mid, 'mode': 'observe'}, 'once')
    assert new and job['spec']['policy']['execute'] is False
    assert job['spec']['owner_device_id'] == p.device_id
    assert create(p, {'model_id': mid, 'mode': 'observe'}, 'once') == (job, False)
    with pytest.raises(ValueError, match='已有官方'):
        create(p, {'model_id': mid})
    with pytest.raises(ValueError, match='不同官方策略'):
        create(p, {'model_id': mid, 'duration_s': 2}, 'once')


def test_execute_policy_requires_confirmation_installation_and_real_source(tmp_path, monkeypatch):
    p, mid = ready(tmp_path, monkeypatch, real_source=True)
    with pytest.raises(ValueError, match='未启用或未确认'):
        create(p, {'model_id': mid, 'mode': 'execute'})
    with pytest.raises(ValueError, match='先安装'):
        create(p, {'model_id': mid, 'mode': 'execute', 'confirm_motion': True})
    training.install_model(p, {'model_id': mid})
    job, new = create(p, {'model_id': mid, 'mode': 'execute', 'confirm_motion': True})
    assert new and job['spec']['policy']['execute']


def test_synthetic_native_model_cannot_execute(tmp_path, monkeypatch):
    p, mid = ready(tmp_path, monkeypatch)
    p.config['allow_hardware_execution'] = True
    with pytest.raises(ValueError, match='样例或来源'):
        create(p, {'model_id': mid, 'mode': 'execute', 'confirm_motion': True})


def load_runtime(monkeypatch):
    monkeypatch.syspath_prepend(str(SOURCE / 'tools'))
    spec = importlib.util.spec_from_file_location('tested_policy_worker', SOURCE / 'tools/official_policy_worker.py')
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def test_observe_only_does_not_enter_mode_send_action_or_publish_stop(tmp_path, monkeypatch):
    runtime = load_runtime(monkeypatch)
    events = []
    robot = NS(connect=lambda: events.append('connect'), get_observation=lambda: {},
        enter_teleop_mode=lambda: pytest.fail('observe entered mode'),
        send_action=lambda _: pytest.fail('observe sent action'),
        client=NS(request_stop=lambda: pytest.fail('observe published stop')),
        disconnect=lambda: events.append('disconnect'))
    request = {'spec': {'fps': 30}, 'policy': {'execute': False, 'duration_s': .01}}
    result = runtime.run_policy(request, tmp_path, make=lambda *_: (robot, lambda _: {'left_joint_1.pos': .1}))
    assert result['ok'] and result['execution'] is False and result['motion_sent'] is False
    assert events == ['connect', 'disconnect']


def test_stop_during_inference_prevents_late_action(tmp_path, monkeypatch):
    runtime = load_runtime(monkeypatch)
    control = runtime.Control(tmp_path)
    events = []
    def predict(_): control.stop('requested'); return {'left_joint_1.pos': .1}
    robot = NS(connect=lambda: events.append('connect'), get_observation=lambda: {},
        enter_teleop_mode=lambda: events.append('mode20'), send_action=lambda _: pytest.fail('late action'),
        client=NS(request_stop=lambda: events.append('stop') or {'submitted_sides': ['left','right'], 'standstill_verified': False}),
        disconnect=lambda: events.append('disconnect'))
    result = runtime.run_policy({'spec': {'fps': 30}, 'policy': {'execute': True, 'duration_s': 1}},
                                tmp_path, make=lambda *_: (robot, predict), control=control)
    assert result['ok'] and events == ['connect', 'mode20', 'stop', 'disconnect']


def test_observe_supervisor_and_recovery_never_run_emergency_motion_stop(tmp_path, monkeypatch):
    p, mid = ready(tmp_path, monkeypatch)
    job, _ = create(p, {'model_id': mid, 'mode': 'observe'})
    tools = p.root / 'tools'; tools.mkdir()
    (tools / 'official_policy_worker.py').write_text('import json,sys;from pathlib import Path;f=Path(sys.argv[1]).parent;(f/"result.json").write_text(json.dumps({"ok":True,"execution":False}))')
    monkeypatch.setattr('xr_lerobot.official_workflow.emergency_stop', lambda *a: pytest.fail('observe emergency published stop'))
    supervise(p, job)
    assert p.db.get('job', job['id'])['state'] == 'SUCCEEDED'
    p.update_job(job['id'], state='RUNNING')
    recover_session(p, p.db.get('job', job['id']))
    assert p.db.get('job', job['id'])['state'] == 'INTERRUPTED'


def test_policy_api_admin_gate_and_status_do_not_confuse_teleop_panel(tmp_path, monkeypatch):
    p, mid = ready(tmp_path, monkeypatch)
    started = []
    monkeypatch.setattr(p, 'launch', lambda job, fn: started.append(job))
    client = TestClient(create_app(p, discovery=False), base_url='http://testserver:8092')
    response = client.post('/api/v1/official/policy-jobs', json={'model_id': mid})
    assert response.status_code == 200 and len(started) == 1
    sid = response.json()['id']
    state = client.get('/api/v1/official/status').json()
    assert state['session'] is None and state['policy_job']['id'] == sid
    assert client.post(f'/api/v1/official/sessions/{sid}/heartbeat').status_code == 200
    assert client.post(f'/api/v1/official/sessions/{sid}/episodes').status_code == 409
    peer = TestClient(client.app, base_url='https://testserver:8094')
    assert peer.post('/api/v1/official/policy-jobs', json={'model_id': mid}).status_code == 401
    assert client.post(f'/api/v1/official/sessions/{sid}/stop').status_code == 200


def test_supervisor_submits_stop_while_policy_worker_is_still_blocked(tmp_path, monkeypatch):
    p, mid = ready(tmp_path, monkeypatch, real_source=True)
    training.install_model(p, {'model_id': mid})
    job, _ = create(p, {'model_id': mid, 'mode': 'execute', 'confirm_motion': True})
    folder = p.var / 'jobs' / job['id']
    tools = p.root / 'tools'; tools.mkdir()
    (tools / 'official_policy_worker.py').write_text('''import json,sys,time,signal
from pathlib import Path
folder=Path(sys.argv[1]).parent
signal.signal(signal.SIGTERM,lambda *a:None)
(folder/'blocked').touch()
while not (folder/'release').exists():time.sleep(.01)
(folder/'result.json').write_text(json.dumps({'ok':True,'stop':{'submitted_sides':['left','right']}}))
''')
    submitted = threading.Event()
    monkeypatch.setattr('xr_lerobot.official_workflow.emergency_stop',
        lambda *a: submitted.set() or {'submitted_sides': ['left', 'right'], 'standstill_verified': False})
    supervisor = threading.Thread(target=supervise, args=(p, job)); supervisor.start()
    try:
        deadline = time.monotonic() + 2
        while not (folder / 'blocked').exists() and time.monotonic() < deadline: time.sleep(.01)
        assert (folder / 'blocked').exists()
        request_stop(p, job['id'])
        assert submitted.wait(1.5)
        assert p.processes[job['id']].poll() is None
        (folder / 'release').touch()
        supervisor.join(3)
        assert not supervisor.is_alive()
    finally:
        (folder / 'release').touch(); p.stops[job['id']].set(); supervisor.join(3)
