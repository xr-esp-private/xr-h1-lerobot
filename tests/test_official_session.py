import hashlib
import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
from types import SimpleNamespace as NS

import pytest

from xr_lerobot.core import Platform, atomic_json
from xr_lerobot.official_workflow import (create_session, episode_command, request_stop,
    client_heartbeat, supervise, reject_official_owner, recover_session, process_identity, shutdown_sessions)

SOURCE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('official_session_runtime', SOURCE / 'tools/official_session_runtime.py')
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)


def host(tmp_path, role='trainer'):
    p = Platform(tmp_path, {'role': role, 'name': 'test', 'host': '192.168.5.41', 'port': 8092, 'min_free_bytes': 0})
    setup = tmp_path / 'setup.bash'; setup.write_text(':')
    arm = tmp_path / 'arm'; arm.write_text('#!/bin/sh\nexit 1\n'); arm.chmod(0o700)
    p.config['official_runtime'] = {'python': sys.executable, 'ros_setup': str(setup), 'ros_domain_id': 213,
        'rmw_implementation': 'rmw_fastrtps_cpp', 'arm_node_executable': str(arm),
        'arm_node_sha256': hashlib.sha256(arm.read_bytes()).hexdigest()}
    return p


def body():
    return {'confirm_motion': True, 'task': 'pick', 'cameras': [], 'duration_s': 1}


@pytest.mark.parametrize('role', ['trainer', 'collector'])
def test_session_lease_is_local_rejects_second_and_is_idempotent(tmp_path, role):
    p = host(tmp_path, role)
    job, new = create_session(p, body(), 'once')
    assert new and job['spec']['owner_device_id'] == p.device_id
    assert create_session(p, body(), 'once') == (job, False)
    with pytest.raises(ValueError, match='已有官方'): create_session(p, body())
    with pytest.raises(ValueError, match='占用设备'): reject_official_owner(p)
    changed = body(); changed['task'] = 'other'
    with pytest.raises(ValueError, match='不同参数'): create_session(p, changed, 'once')
    assert client_heartbeat(p, job['id'])['lease_seconds'] == 15


def test_session_rejects_old_reader_and_missing_binary_hash(tmp_path):
    p = host(tmp_path)
    p.leader = NS(arms={'left': {}}, following=None, recording=None, home=NS(active=False), capture_hold=NS(active=False))
    with pytest.raises(ValueError, match='断开'): create_session(p, body())
    assert not p.db.all('job')
    p.leader.arms = {}
    p.config['official_runtime'].pop('arm_node_sha256')
    with pytest.raises(ValueError, match='hash_required'): create_session(p, body())


def test_episode_commands_do_not_start_duplicate_or_stop_finished_session(tmp_path):
    p = host(tmp_path)
    job, _ = create_session(p, body())
    with pytest.raises(ValueError, match='尚未就绪'): episode_command(p, job['id'])
    p.update_job(job['id'], state='TELEOP')
    command = episode_command(p, job['id'])
    assert Path(command['dataset_path']).is_relative_to(p.var / 'datasets')
    with pytest.raises(ValueError, match='尚未结束'): episode_command(p, job['id'])
    assert episode_command(p, job['id'], finish=True, episode_id=command['id'])['op'] == 'finish'
    request_stop(p, job['id'])
    with pytest.raises(ValueError, match='正在停止'): episode_command(p, job['id'])


def test_gated_publisher_prevents_late_mode20_after_stop_and_heartbeat_loss(tmp_path):
    clock = [0.]
    control = runtime.Control(tmp_path, lambda: clock[0])
    sent = []
    publisher = runtime.GatedPublisher(NS(publish=sent.append), control)
    publisher.publish(20)
    assert sent == [20]
    atomic_json(tmp_path / 'stop.json', {'reason': 'stop'})
    with pytest.raises(runtime.SessionStopped): publisher.publish(20)
    assert sent == [20]
    (tmp_path / 'stop.json').unlink()
    control = runtime.Control(tmp_path, lambda: clock[0])
    clock[0] = 4
    with pytest.raises(runtime.SessionStopped, match='heartbeat'): control.check()


def test_launcher_keeps_children_in_owned_group_and_never_attaches(tmp_path):
    arm = tmp_path / 'arm'; arm.write_text('#!/bin/sh\n'); arm.chmod(0o700)
    digest = hashlib.sha256(arm.read_bytes()).hexdigest()
    started = []
    class Launcher:
        def __init__(self): self._executable = 'arm'; self.existing = False
        def is_running(self): return self.existing
        def start(self):
            module.subprocess.Popen([self._executable], start_new_session=True)
            return True
    def popen(*args, **kw):
        started.append((args, kw))
        return NS(pid=os.getpid())
    module = NS(ArmNodeLauncher=Launcher, subprocess=NS(Popen=popen))
    robot_module = NS()
    control = runtime.Control(tmp_path)
    runtime.install_owned_launcher(robot_module, module, control, str(arm), digest)
    launcher = robot_module.ArmNodeLauncher()
    assert launcher.start()
    assert started[0][1]['start_new_session'] is False
    launcher.existing = True
    with pytest.raises(RuntimeError, match='external'): launcher.start()
    assert len(started) == 1
    arm.write_text('changed')
    launcher.existing = False
    with pytest.raises(ValueError, match='hash_mismatch'): launcher.start()


def stub_worker(p, text):
    tools = p.root / 'tools'; tools.mkdir(exist_ok=True)
    (tools / 'official_worker.py').write_text(text)


def test_supervisor_cancel_before_launch_never_executes(tmp_path, monkeypatch):
    p = host(tmp_path); stub_worker(p, 'raise RuntimeError("must not run")')
    job, _ = create_session(p, body())
    request_stop(p, job['id'])
    monkeypatch.setattr(subprocess, 'Popen', lambda *a, **kw: pytest.fail('cancelled worker launched'))
    supervise(p, job)
    assert p.db.get('job', job['id'])['state'] == 'CANCELLED'


def test_supervisor_reaps_own_child_group_after_worker_exit(tmp_path):
    p = host(tmp_path)
    # A real non-ROS grandchild deliberately survives its parent. The supervisor
    # must clean the owned process group rather than trust the worker's exit.
    stub_worker(p, '''import json,sys,subprocess,time
from pathlib import Path
folder=Path(sys.argv[1]).parent
child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])
(folder/'child.pid').write_text(str(child.pid))
(folder/'result.json').write_text(json.dumps({'ok':True}))
''')
    job, _ = create_session(p, body())
    supervise(p, job)
    assert p.db.get('job', job['id'])['state'] == 'SUCCEEDED'
    child = int((p.var / 'jobs' / job['id'] / 'child.pid').read_text())
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        path = Path('/proc') / str(child) / 'stat'
        if not path.exists() or path.read_text().split(') ')[1].startswith('Z'): break
        time.sleep(.01)
    else: pytest.fail('owned grandchild survived')
    assert not p.processes


def test_supervisor_setup_failure_never_runs_worker(tmp_path):
    p = host(tmp_path)
    Path(p.config['official_runtime']['ros_setup']).write_text('return 7')
    stub_worker(p, 'from pathlib import Path;Path("unexpected").touch()')
    job, _ = create_session(p, body())
    supervise(p, job)
    assert p.db.get('job', job['id'])['state'] == 'FAILED'
    assert not (p.root / 'unexpected').exists()


def test_record_encoding_does_not_block_control_and_stop_cleans_devices(tmp_path):
    (tmp_path / 'commands').mkdir(); (tmp_path / 'acks').mkdir()
    control = runtime.Control(tmp_path)
    events = []
    encoding = threading.Event()
    release_encoding = threading.Event()
    dataset_root = tmp_path / 'dataset'
    class Dataset:
        features = {}
        @classmethod
        def create(cls, **kw):
            assert kw['root'] == str(dataset_root)
            return cls()
        def add_frame(self, frame): events.append('frame')
        def save_episode(self): encoding.set(); release_encoding.wait(2)
        def finalize(self): events.append('finalize')
    class Robot:
        observation_features = {}; name = 'onero_h1'
        client = NS(request_stop=lambda: {'submitted_sides': ['left', 'right'], 'standstill_verified': False})
        def connect(self): events.append('robot-connect')
        def enter_teleop_mode(self): events.append('mode20')
        def send_action(self, a): events.append('send'); return a
        def get_observation(self): return {'position': 1}
        def disconnect(self): events.append('robot-disconnect')
    class Teleop:
        action_features = {}
        def connect(self): events.append('teleop-connect')
        def get_action(self): return {'position': 1}
        def disconnect(self): events.append('teleop-disconnect')
    command = {'id': 'episode', 'op': 'start', 'dataset_path': str(dataset_root), 'data_root': str(tmp_path),
               'spec': {'fps': 1, 'duration_s': 1, 'task': 'test', 'cameras': []}}
    atomic_json(tmp_path / 'commands/000-start.json', command)
    worker = threading.Thread(target=runtime.run_session, args=({}, tmp_path,
        lambda *_: (Robot(), Teleop(), (Dataset, lambda *a, **kw: {}, lambda *a: {})), control))
    worker.start()
    try:
        assert encoding.wait(2)
        before = events.count('send')
        time.sleep(.08)
        assert events.count('send') >= before + 3
        control.stop('requested')
        release_encoding.set()
        worker.join(3)
        assert not worker.is_alive()
        assert events[-2:] == ['teleop-disconnect', 'robot-disconnect']
        result = json.loads((tmp_path / 'result.json').read_text())
        assert result['ok'] and result['stop']['standstill_verified'] is False
        assert json.loads((tmp_path / 'acks/episode.json').read_text())['state'] == 'RECORDED'
    finally:
        release_encoding.set(); control.stop('requested'); worker.join(3)


def test_connect_failure_still_disconnects_created_devices(tmp_path):
    control = runtime.Control(tmp_path)
    calls = []
    class Robot:
        client = None
        def connect(self): raise RuntimeError('no feedback')
        def disconnect(self): calls.append('robot')
    teleop = NS(disconnect=lambda: calls.append('teleop'))
    result = runtime.run_session({}, tmp_path, lambda *_: (Robot(), teleop, None), control)
    assert not result['ok'] and result['error'] == 'no feedback'
    assert calls == ['teleop', 'robot']


@pytest.mark.parametrize('parent_already_exited', [False, True])
def test_restart_recovers_owned_child_even_if_parent_exits_first(tmp_path, monkeypatch, parent_already_exited):
    p = host(tmp_path)
    job, _ = create_session(p, body())
    folder = p.var / 'jobs' / job['id']
    script = folder / 'official_worker.py'
    script.write_text('''import subprocess,sys,os,json,time
from pathlib import Path
folder=Path(sys.argv[1]).parent
child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])
stat=Path('/proc',str(child.pid),'stat').read_text().split(') ',1)[1].split()
identity={'pid':child.pid,'start_ticks':stat[19],'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip(),'group':os.getpgrp()}
(folder/'owned-processes.jsonl').write_text(json.dumps(identity)+'\\n')
if sys.argv[2]=='exit':sys.exit(0)
time.sleep(60)
''')
    proc = subprocess.Popen([sys.executable, str(script), str(folder / 'request.json'),
                             'exit' if parent_already_exited else 'wait'], start_new_session=True)
    identity = process_identity(proc.pid)
    p.update_job(job['id'], state='CONNECTING', process_identity=identity)
    monkeypatch.setattr('xr_lerobot.official_workflow.emergency_stop', lambda *a: {'standstill_verified': False})
    child = None
    try:
        deadline = time.monotonic() + 2
        while not (folder / 'owned-processes.jsonl').is_file() and time.monotonic() < deadline: time.sleep(.01)
        child = json.loads((folder / 'owned-processes.jsonl').read_text())['pid']
        if parent_already_exited: proc.wait(2)
        recover_session(p, p.db.get('job', job['id']))
        proc.wait(2)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            path = Path('/proc') / str(child) / 'stat'
            if not path.exists() or path.read_text().split(') ')[1].startswith('Z'): break
            time.sleep(.01)
        else: pytest.fail('recovery left owned leader running')
        assert p.db.get('job', job['id'])['state'] == 'INTERRUPTED'
    finally:
        try: os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError: pass
        proc.wait(2)


def test_shutdown_waits_for_official_supervisor(tmp_path):
    p = host(tmp_path)
    job, _ = create_session(p, body())
    cleaned = threading.Event()
    def worker():
        p.stops[job['id']].wait(2)
        time.sleep(.05)
        cleaned.set()
        p.update_job(job['id'], state='SUCCEEDED')
    thread = threading.Thread(target=worker); thread.start()
    p.official_threads = {job['id']: thread}
    shutdown_sessions(p)
    assert cleaned.is_set() and not thread.is_alive()


def test_api_session_requires_consent_and_admin_and_keeps_local_owner(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from xr_lerobot.app import create_app
    p = host(tmp_path)
    started = []
    monkeypatch.setattr(p, 'launch', lambda job, fn: started.append(job))
    # Avoid lifespan recovery of the deliberately unexecuted test job.
    client = TestClient(create_app(p, discovery=False), base_url='http://testserver:8092')
    assert client.post('/api/v1/official/sessions', json={'task': 'x'}).status_code == 409
    response = client.post('/api/v1/official/sessions', json=body(), headers={'X-Idempotency-Key': 'once'})
    assert response.status_code == 200
    sid = response.json()['id']
    assert response.json()['spec']['owner_device_id'] == p.device_id
    assert client.post('/api/v1/official/sessions', json=body(), headers={'X-Idempotency-Key': 'once'}).json()['id'] == sid
    assert len(started) == 1
    assert client.post(f'/api/v1/official/sessions/{sid}/heartbeat').status_code == 200
    assert client.post(f'/api/v1/official/sessions/{sid}/episodes').status_code == 409
    p.update_job(sid, state='TELEOP')
    assert client.post(f'/api/v1/official/sessions/{sid}/episodes').status_code == 200
    assert client.post(f'/api/v1/official/sessions/{sid}/stop').status_code == 200
    peer = TestClient(client.app, base_url='https://testserver:8094')
    assert peer.post(f'/api/v1/official/sessions/{sid}/stop').status_code == 401


def test_factory_explicitly_enables_official_actions_independent_of_environment(tmp_path, monkeypatch):
    import types
    monkeypatch.syspath_prepend(str(SOURCE / 'tools'))
    worker_spec = importlib.util.spec_from_file_location('tested_official_worker', SOURCE / 'tools/official_worker.py')
    worker = importlib.util.module_from_spec(worker_spec); worker_spec.loader.exec_module(worker)
    monkeypatch.setattr(worker, 'probe', lambda: {'environment_verified': True})
    monkeypatch.setattr(worker, 'install_owned_launcher', lambda *a: None)
    monkeypatch.setattr(worker, 'install_publish_gates', lambda *a: None)
    modules = {name: types.ModuleType(name) for name in ('onero_h1_lerobot', 'onero_h1_lerobot.arm_node',
        'onero_h1_lerobot.robot', 'onero_h1_lerobot.config', 'onero_h1_lerobot.teleoperator',
        'onero_h1_lerobot.cli', 'onero_h1_lerobot.cli.record_episode')}
    modules['onero_h1_lerobot.config'].OneroH1Config = lambda **kw: NS(**kw)
    class Robot:
        def __init__(self, config): self.config = config
    modules['onero_h1_lerobot.robot'].OneroH1Robot = Robot
    modules['onero_h1_lerobot.teleoperator'].OneroH1RosJointTeleopConfig = lambda **kw: NS(**kw)
    modules['onero_h1_lerobot.teleoperator'].OneroH1RosJointTeleop = lambda config: NS(config=config)
    modules['onero_h1_lerobot.cli.record_episode']._import_lerobot_dataset_tools = lambda: (None, None, None)
    for name, module in modules.items(): monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setenv('ONERO_H1_SEND_ACTION', 'false')
    robot, teleop, _ = worker.factory({'session_id': 'test', 'control_root': str(tmp_path),
        'spec': body() | {'teleop_type': 'homogeneous'},
        'runtime': {'arm_node_executable': '/pinned/arm', 'arm_node_sha256': 'a' * 64}}, runtime.Control(tmp_path))
    assert robot.config.send_action is True and robot.config.send_gripper_action is True
    assert robot.config.require_ready_observations and not robot.config.fill_missing_images
    assert not robot.config.use_head and not robot.config.use_lift
    assert teleop.config.require_fresh_action


def test_delayed_finish_cannot_end_the_next_episode_and_retries_are_idempotent(tmp_path):
    p = host(tmp_path)
    job, _ = create_session(p, body())
    p.update_job(job['id'], state='TELEOP')
    first = episode_command(p, job['id'], key='start-A')
    assert episode_command(p, job['id'], key='start-A') == first
    finish = episode_command(p, job['id'], finish=True, episode_id=first['id'], key='finish-A')
    atomic_json(p.var / 'jobs' / job['id'] / 'acks' / (first['id'] + '.json'), {'state': 'RECORDED'})
    second = episode_command(p, job['id'], key='start-B')
    assert second['id'] != first['id']
    assert episode_command(p, job['id'], finish=True, episode_id=first['id'], key='finish-A') == finish
    with pytest.raises(ValueError, match='不匹配'):
        episode_command(p, job['id'], finish=True, episode_id=first['id'], key='new-late-finish-A')


def test_reader_connect_keeps_reader_then_platform_lock_order(tmp_path):
    from xr_lerobot.leader.reader import Leader
    p = host(tmp_path)
    order = []
    class Lock:
        def __init__(self, name): self.name = name
        def __enter__(self): order.append(self.name)
        def __exit__(self, *args): pass
    class Expected(Exception): pass
    def transport(*args): raise Expected()
    leader = Leader(p, transport_factory=transport, core_factory=lambda: NS())
    leader.lock = Lock('reader')
    p.lock = Lock('platform')
    with pytest.raises(Expected): leader.connect('left', 'fake-device')
    assert order[:2] == ['reader', 'platform']
