"""Admission for official native policy runs on this ROS host."""
import json
import time

from .core import atomic_json, safe_id
from .artifacts import digest
from .official_contract import ENGINE, CAMERAS, local_owner, runtime_status
from .official_training import ml_runtime, verify_files, validate_model
from .official_workflow import active_session, require_legacy_idle, ACTIVE


def create(p, body, key=None):
    allowed = {'model_id', 'mode', 'task', 'duration_s', 'confirm_motion'}
    if not isinstance(body, dict) or set(body) - allowed:
        raise ValueError('official_policy_unknown_field')
    mode = body.get('mode', 'observe')
    if mode not in ('observe', 'execute'):
        raise ValueError('official_policy_mode_invalid')
    execute = mode == 'execute'
    duration = body.get('duration_s', 60)
    if type(duration) is not int or not 1 <= duration <= 3600:
        raise ValueError('official_policy_duration_invalid')
    model_id = safe_id(body.get('model_id'))
    root = p.var / 'models' / model_id
    manifest = json.loads((root / 'manifest.json').read_text())
    if manifest.get('engine') != ENGINE:
        raise ValueError('official_policy_model_engine_mismatch')
    verify_files(root, manifest); validate_model(root, manifest)
    runtime = runtime_status(p)
    if not runtime['configured']:
        raise ValueError('official_ros_runtime_unconfigured')
    task = body.get('task') or manifest.get('dataset_task') or '官方策略运行'
    if not isinstance(task, str) or not 1 <= len(task.strip()) <= 500:
        raise ValueError('official_policy_task_invalid')
    cameras = [key.removeprefix('observation.images.') for key in manifest['observation_schema']
               if key.startswith('observation.images.')]
    if not cameras or any(name not in CAMERAS for name in cameras):
        raise ValueError('official_policy_camera_schema_invalid')
    policy = {'model_id': model_id, 'model_root': str(root), 'execute': execute,
              'task': task.strip(), 'duration_s': duration, 'device': ml_runtime(p)['device'],
              'model_manifest_sha256': digest(root / 'manifest.json')}
    capture = {'task': task.strip(), 'fps': manifest['policy_fps'], 'cameras': cameras}
    if not 1 <= capture['fps'] <= 60:
        raise ValueError('official_policy_fps_outside_limits')
    with p.lock:
        if not (root / 'manifest.json').is_file() or digest(root / 'manifest.json') != policy['model_manifest_sha256']:
            raise ValueError('official_policy_model_changed')
        old = next((j for j in p.db.all('job') if key and j['kind'] == 'official-policy' and j.get('key') == key), None)
        if old:
            if old['spec']['policy'] != policy:
                raise ValueError('幂等键已用于不同官方策略参数')
            return old, False
        if execute:
            if body.get('confirm_motion') is not True or p.config.get('allow_hardware_execution') is not True:
                raise ValueError('官方实机策略运行未启用或未确认')
            if (manifest.get('source_kind') != 'official-ros' or manifest.get('policy') == 'act-smoke'
                    or str(manifest.get('robot_model', '')).startswith('synthetic')):
                raise ValueError('样例或来源未核验模型不能实机执行')
            installed = p.db.get('installation', 'current')
            if not installed or installed.get('model_id') != model_id or installed.get('engine') != ENGINE:
                raise ValueError('请先安装所选官方模型')
        if active_session(p):
            raise ValueError('已有官方会话，请先停止')
        require_legacy_idle(p)
        if any(j['kind'] == 'training' and j['state'] in ACTIVE for j in p.db.all('job')):
            raise ValueError('训练正在占用计算资源，请先结束')
        job, new = p.new_job('official-policy', {'capture': capture, 'policy': policy, 'runtime': runtime,
                                              **local_owner(p)}, key)
        folder = p.var / 'jobs' / job['id']; folder.mkdir(exist_ok=False)
        (folder / 'commands').mkdir(); (folder / 'acks').mkdir()
        atomic_json(folder / 'client-heartbeat.json', {'at': time.time()})
        return job, new
