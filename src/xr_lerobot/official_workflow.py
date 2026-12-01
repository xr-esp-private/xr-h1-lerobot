"""Local official-session supervision. No ROS/ML imports in the web service."""
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time
import uuid

from .core import atomic_json, safe_id, utc
from .official_contract import local_owner, record_spec, runtime_status, ros_command

ACTIVE = ('QUEUED', 'RUNNING', 'CONNECTING', 'TELEOP', 'STOPPING')
KINDS = ('official-session', 'official-policy')


def active_session(p):
    return next((job for job in p.db.all('job') if job['kind'] in KINDS
                 and job['state'] in ACTIVE), None)


def reject_official_owner(p):
    if active_session(p):
        raise ValueError('官方遥操会话正在占用设备，请先停止官方会话')


def require_legacy_idle(p):
    leader = getattr(p, 'leader', None)
    if leader and (leader.arms or leader.following or leader.recording
                   or leader.home.active or leader.capture_hold.active):
        raise ValueError('旧示教连接/保持/跟随仍在占用设备，请先结束并断开')
    engine = getattr(p, 'follow_execution', None)
    if engine and engine.live_id:
        raise ValueError('旧执行会话仍在运行，请先停止')
    if getattr(p, 'park_active', None) or getattr(p, 'preparation_running', None):
        raise ValueError('准备/返回运动尚未结束')
    busy = {'follow-control', 'inference', 'local-policy', 'policy-run'}
    if any(j['kind'] in busy and j['state'] in ACTIVE for j in p.db.all('job')):
        raise ValueError('策略/跟随任务尚未停止')


def session_runtime(p):
    status = runtime_status(p)
    if not status['configured']:
        raise ValueError('official_runtime_unconfigured')
    runtime = p.config['official_runtime']
    executable = runtime.get('arm_node_executable')
    sha = runtime.get('arm_node_sha256')
    if (not isinstance(executable, str) or not Path(executable).is_absolute()
            or not Path(executable).is_file() or not os.access(executable, os.X_OK)):
        raise ValueError('official_arm_executable_missing')
    if not isinstance(sha, str) or not re.fullmatch('[0-9a-f]{64}', sha):
        raise ValueError('official_arm_executable_hash_required')
    return {**status, 'arm_node_executable': executable, 'arm_node_sha256': sha}


def create_session(p, body, key=None):
    spec = record_spec(body)
    with p.lock:
        runtime = session_runtime(p)
        old = next((j for j in p.db.all('job') if key and j['kind'] == 'official-session'
                    and j.get('key') == key), None)
        if old:
            if old['spec']['capture'] != spec:
                raise ValueError('幂等键已用于不同参数')
            return old, False
        if active_session(p):
            raise ValueError('已有官方遥操会话，请先停止')
        require_legacy_idle(p)
        p.free_check()
        job, new = p.new_job('official-session', {'capture': spec, 'runtime': runtime,
                                                **local_owner(p)}, key)
        folder = p.var / 'jobs' / job['id']
        folder.mkdir(exist_ok=False)
        (folder / 'commands').mkdir()
        (folder / 'acks').mkdir()
        atomic_json(folder / 'client-heartbeat.json', {'at': time.time()})
        return job, new


def client_heartbeat(p, sid):
    with p.lock:
        job = p.db.get('job', safe_id(sid))
        if not job or job['kind'] not in KINDS or job['state'] not in ACTIVE:
            raise ValueError('官方会话已结束')
        atomic_json(p.var / 'jobs' / sid / 'client-heartbeat.json', {'at': time.time()})
        return {'session_id': sid, 'lease_seconds': 15}


def request_stop(p, sid):
    with p.lock:
        job = p.db.get('job', safe_id(sid))
        if not job or job['kind'] not in KINDS:
            raise ValueError('官方会话不存在')
        if job['state'] in ACTIVE:
            atomic_json(p.var / 'jobs' / sid / 'stop.json', {'reason': 'requested', 'at': utc()})
            p.stops[sid].set()
        return job


def shutdown_sessions(p):
    """Await official supervisors before the application exits its lifespan."""
    threads = getattr(p, 'official_threads', {})
    for sid in list(threads):
        job = p.db.get('job', sid)
        if job and job['state'] in ACTIVE:
            request_stop(p, sid)
    deadline = time.monotonic() + 52
    for thread in list(threads.values()):
        if thread is not None:
            thread.join(max(0, deadline - time.monotonic()))
    if any(thread is not None and thread.is_alive() for thread in threads.values()):
        raise RuntimeError('official_session_shutdown_incomplete')


def episode_command(p, sid, finish=False, episode_id=None, key=None):
    with p.lock:
        job = p.db.get('job', safe_id(sid))
        if not job or job['kind'] != 'official-session' or job['state'] != 'TELEOP':
            raise ValueError('官方遥操尚未就绪')
        folder = p.var / 'jobs' / sid
        if (folder / 'stop.json').exists():
            raise ValueError('官方会话正在停止')
        commands = sorted((folder / 'commands').glob('*.json'))
        for path in commands:
            prior = json.loads(path.read_text())
            if key and prior.get('key') == key:
                if prior['op'] != ('finish' if finish else 'start') or prior.get('episode_id') != episode_id:
                    raise ValueError('幂等键已用于不同片段操作')
                return prior
        pending = []
        for path in commands:
            command = json.loads(path.read_text())
            if command['op'] != 'start':
                continue
            ack = folder / 'acks' / (command['id'] + '.json')
            value = json.loads(ack.read_text()) if ack.is_file() else {}
            if value.get('state') not in ('RECORDED', 'FAILED'):
                pending.append(command)
        if not finish and pending:
            raise ValueError('当前片段尚未结束保存')
        if finish and not pending:
            raise ValueError('没有正在录制的片段')
        if finish and (not episode_id or episode_id != pending[0]['id']):
            raise ValueError('结束请求与当前录制片段不匹配')
        eid = uuid.uuid4().hex
        root = Path(job['spec']['data_root']) / eid
        command = {'id': eid, 'op': 'finish' if finish else 'start', 'created_at': utc(),
                   'episode_id': episode_id, 'key': key,
                   'spec': job['spec']['capture'], 'data_root': job['spec']['data_root'],
                   'dataset_path': str(root / 'working')}
        if not finish:
            root.mkdir(exist_ok=False)
            atomic_json(root / 'session.json', {'session_id': sid, 'episode_id': eid, **job['spec']})
        atomic_json(folder / 'commands' / (f'{len(commands):08d}-' + eid + '.json'), command)
        return command


def kill_group(proc, sig):
    # Only process groups created with start_new_session by this supervisor.
    identity = getattr(proc, '_xr_identity', None)
    if identity is not None:
        try:
            if process_identity(proc.pid) != identity:
                return
        except FileNotFoundError:
            # A leader PID is not reusable while its original group still has
            # members; the surviving group is precisely what must be cleaned.
            pass
    try: os.killpg(proc.pid, sig)
    except ProcessLookupError: pass


def emergency_stop(p, job, folder):
    runtime = job['spec']['runtime']
    worker = p.root / 'tools/official_stop.py'
    output = folder / 'emergency-stop.json'
    if not worker.is_file():
        return {'error': 'official_stop_worker_missing', 'standstill_verified': False}
    argv = ros_command(runtime, [runtime['python'], str(worker), str(output)], 'xr-official-stop')
    env = dict(os.environ, ROS_DOMAIN_ID=str(runtime['ros_domain_id']),
               RMW_IMPLEMENTATION=runtime['rmw_implementation'])
    with (folder / 'stop.log').open('a') as log:
        proc = subprocess.Popen(argv, cwd=p.root, env=env, stdout=log,
                                stderr=subprocess.STDOUT, start_new_session=True)
        proc._xr_identity = process_identity(proc.pid)
        try:
            proc.wait(8)
            return json.loads(output.read_text()) if output.is_file() else {'error': 'official_stop_result_missing', 'standstill_verified': False}
        except subprocess.TimeoutExpired:
            return {'error': 'official_stop_timeout', 'standstill_verified': False}
        finally:
            kill_group(proc, signal.SIGKILL)
            proc.wait(3)


def process_identity(pid):
    """Identity for local recovery; never trust a persisted PID alone."""
    folder = Path('/proc') / str(pid)
    stat = (folder / 'stat').read_text().split(') ', 1)[1].split()
    return {'pid': pid, 'start_ticks': stat[19],
            'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip()}


def supervise(p, job):
    folder = p.var / 'jobs' / job['id']
    runtime = job['spec']['runtime']
    policy = job['kind'] == 'official-policy'
    needs_stop = not policy or job['spec']['policy']['execute']
    worker = p.root / ('tools/official_policy_worker.py' if policy else 'tools/official_worker.py')
    if not worker.is_file():
        raise ValueError('official_session_worker_missing')
    request = {'session_id': job['id'], 'spec': job['spec']['capture'],
               'runtime': runtime, 'control_root': str(folder)}
    if policy:
        request['policy'] = job['spec']['policy']
    atomic_json(folder / 'request.json', request)
    atomic_json(folder / 'heartbeat.json', {'tick': time.monotonic_ns()})
    argv = ros_command(runtime, [runtime['python'], str(worker), str(folder / 'request.json')], 'xr-official-session')
    env = dict(os.environ, ROS_DOMAIN_ID=str(runtime['ros_domain_id']),
               RMW_IMPLEMENTATION=runtime['rmw_implementation'], PYTHONUNBUFFERED='1')
    proc = None
    forced = False
    stop_started = None
    stop_checked = False
    supervisor_stop = None
    try:
        with (folder / 'output.log').open('w') as log:
            # Cancellation before execution must never start the official node.
            if p.stops[job['id']].is_set() or p.closing.is_set():
                p.update_job(job['id'], state='CANCELLED', error='启动前已停止')
                return
            proc = subprocess.Popen(argv, cwd=p.root, env=env, stdout=log,
                                    stderr=subprocess.STDOUT, start_new_session=True)
            proc._xr_identity = process_identity(proc.pid)
            p.processes[job['id']] = proc
            p.update_job(job['id'], state='CONNECTING', pid=proc.pid, process_identity=proc._xr_identity)
            while proc.poll() is None:
                from .official_dataset import sync_episodes
                sync_episodes(p, job)
                client = json.loads((folder / 'client-heartbeat.json').read_text())
                stopping = (p.stops[job['id']].is_set() or p.closing.is_set()
                            or time.time() - client['at'] > 15)
                if stopping and stop_started is None:
                    atomic_json(folder / 'stop.json', {'reason': 'requested', 'at': utc()})
                    proc.send_signal(signal.SIGTERM)
                    stop_started = time.monotonic()
                    p.update_job(job['id'], state='STOPPING')
                    if needs_stop:
                        # Inference/video encoding can block the worker thread.
                        # Submit stop independently now, not after the 40s reap
                        # deadline. This helper never enters a mode or starts CAN.
                        supervisor_stop = emergency_stop(p, job, folder)
                atomic_json(folder / 'heartbeat.json', {'tick': time.monotonic_ns()})
                status_file = folder / 'status.json'
                if stop_started is None and status_file.is_file():
                    state = json.loads(status_file.read_text()).get('state')
                    mapped = 'RUNNING' if state == 'POLICY' else state
                    if mapped in ('TELEOP', 'RUNNING') and p.db.get('job', job['id'])['state'] != mapped:
                        p.update_job(job['id'], state=mapped)
                if stop_started is not None and time.monotonic() - stop_started > 40:
                    forced = True
                    kill_group(proc, signal.SIGKILL)
                    break
                time.sleep(.1)
            proc.wait(3)
        from .official_dataset import sync_episodes
        sync_episodes(p, job)
        result_path = folder / 'result.json'
        result = json.loads(result_path.read_text()) if result_path.is_file() else {'ok': False, 'error': 'official_session_result_missing'}
        if supervisor_stop is not None:
            result['supervisor_stop'] = supervisor_stop
        kill_group(proc, signal.SIGKILL)
        if needs_stop and (forced or proc.returncode != 0 or result.get('stop', {}).get('submitted_sides') != ['left', 'right']):
            # A dying worker cannot guarantee its own ROS stop path ran.
            result['emergency_stop'] = emergency_stop(p, job, folder)
        stop_checked = True
        p.update_job(job['id'], state='SUCCEEDED' if proc.returncode == 0 and result.get('ok') and not forced else 'FAILED',
                     result=result, error='official_session_forced_cleanup' if forced else result.get('error'), progress=100)
    finally:
        if proc is not None:
            # Even a normal Python exit must not leave a launcher child behind.
            kill_group(proc, signal.SIGTERM)
            if proc.poll() is None:
                try: proc.wait(3)
                except subprocess.TimeoutExpired:
                    kill_group(proc, signal.SIGKILL)
                    proc.wait(3)
            kill_group(proc, signal.SIGKILL)
            if needs_stop and not stop_checked:
                emergency_stop(p, job, folder)
        p.processes.pop(job['id'], None)


def recover_session(p, job):
    """Stop a previous owned session, never automatically re-enter teleop."""
    folder = p.var / 'jobs' / safe_id(job['id'])
    folder.mkdir(exist_ok=True)
    atomic_json(folder / 'stop.json', {'reason': 'service_restart', 'at': utc()})
    identity = job.get('process_identity')
    if identity:
        try:
            pid = identity['pid']
            if process_identity(pid) == identity and os.getpgid(pid) == pid:
                cmdline = (Path('/proc') / str(pid) / 'cmdline').read_bytes().split(b'\0')
                if str(folder / 'request.json').encode() in cmdline and any(v.endswith((b'official_worker.py', b'official_policy_worker.py')) for v in cmdline):
                    os.kill(pid, signal.SIGTERM)
                    deadline = time.monotonic() + 3
                    while time.monotonic() < deadline:
                        try:
                            if process_identity(pid) != identity: break
                        except FileNotFoundError: break
                        time.sleep(.05)
                    else:
                        if process_identity(pid) == identity:
                            os.killpg(pid, signal.SIGKILL)
        except (FileNotFoundError, ProcessLookupError):
            pass
    owned = folder / 'owned-processes.jsonl'
    if identity and owned.is_file():
        for line in owned.read_text().splitlines():
            try:
                child = json.loads(line)
                expected = {key: child[key] for key in ('pid', 'start_ticks', 'boot_id')}
                if (child['group'] == identity['pid'] and process_identity(child['pid']) == expected
                        and os.getpgid(child['pid']) == child['group']):
                    os.killpg(child['group'], signal.SIGKILL)
            except (FileNotFoundError, ProcessLookupError, ValueError, KeyError):
                continue
    needs_stop = job['kind'] != 'official-policy' or job['spec']['policy']['execute']
    result = emergency_stop(p, job, folder) if identity and needs_stop else {'submitted_sides': [], 'standstill_verified': False, 'reason': 'no_owned_motion'}
    p.update_job(job['id'], state='INTERRUPTED', result={'emergency_stop': result},
                 error='服务重启，官方会话已中断；不会自动重新进入遥操')
