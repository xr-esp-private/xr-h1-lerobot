"""Native official ML orchestration; the web process never imports Torch/ROS."""
import json
import os
from pathlib import Path
import shutil
import time

from .artifacts import digest, safe_file, safe_id, validate_manifest
from .core import atomic_json, utc
from .official_contract import ENGINE, action_contract, validate_info


def ml_runtime(p):
    config = p.config.get('official_ml') or {}
    python = config.get('python') or (p.config.get('official_runtime') or {}).get('python')
    if not isinstance(python, str) or not Path(python).is_absolute() or not Path(python).is_file() or not os.access(python, os.X_OK):
        raise ValueError('official_ml_python_missing')
    device = config.get('device', 'auto')
    if device not in ('auto', 'cpu', 'cuda'):
        raise ValueError('official_ml_device_invalid')
    return {'python': python, 'device': device}


def capabilities(p):
    try:
        runtime = ml_runtime(p)
        return {'configured': True, 'device': runtime['device'], 'presets': ['act', 'act-smoke'],
                'environment_verified': False, 'engine': ENGINE}
    except ValueError as exc:
        return {'configured': False, 'presets': [], 'error': str(exc), 'engine': ENGINE}


def admission(p, spec, manifest):
    runtime = ml_runtime(p)
    if manifest.get('engine') != ENGINE or manifest.get('action_contract') != action_contract():
        raise ValueError('official_training_action_contract_mismatch')
    if spec['preset'] not in ('act', 'act-smoke'):
        raise ValueError('当前官方训练环境入口支持ACT；其他策略需对应的官方运行环境')
    if spec.get('resume_model_id'):
        raise ValueError('官方续训需要原生训练状态，不能使用旧版权重续训入口')
    dataset = p.var / 'datasets' / safe_id(spec['dataset_id'])
    info = json.loads((dataset / 'lerobot/meta/info.json').read_text())
    validate_info(info)
    if not any(key.startswith('observation.images.') for key in info['features']):
        raise ValueError('官方ACT训练需要至少一路相机数据')
    return runtime, info


def verify_files(folder, manifest):
    validate_manifest(manifest)
    for row in manifest['files']:
        path = safe_file(folder, row['path'])
        if path.is_symlink() or path.stat().st_size != row['size'] or digest(path) != row['sha256']:
            raise ValueError('official_artifact_hash_mismatch')


def validate_model(folder, manifest):
    if manifest.get('engine') != ENGINE or manifest.get('action_contract') != action_contract():
        raise ValueError('official_model_action_contract_mismatch')
    validate_info({'features': {**manifest.get('observation_schema', {}), 'action': manifest.get('action_schema')},
                   'total_frames': 1, 'total_episodes': 1, 'fps': manifest.get('policy_fps')})
    checkpoint = safe_file(folder, 'checkpoint/pretrained_model')
    config = json.loads((checkpoint / 'config.json').read_text())
    if (config.get('type') != 'act' or config.get('input_features', {}).get('observation.state', {}).get('shape') != [16]
            or config.get('output_features', {}).get('action', {}).get('shape') != [16]):
        raise ValueError('official_model_checkpoint_schema_mismatch')
    for name in ('model.safetensors', 'policy_preprocessor.json', 'policy_postprocessor.json', 'train_config.json'):
        if not (checkpoint / name).is_file():
            raise ValueError('official_model_checkpoint_file_missing: ' + name)
    return checkpoint


def train(p, job):
    from .training import worker, seal
    spec = job['spec']
    dataset = p.var / 'datasets' / safe_id(spec['dataset_id'])
    manifest = json.loads((dataset / 'manifest.json').read_text())
    runtime, info = admission(p, spec, manifest)
    verify_files(dataset, manifest)
    p.free_check(1024**3)
    folder = p.var / 'jobs' / job['id']; folder.mkdir(exist_ok=True)
    request = {'job_id': job['id'], 'spec': spec, 'dataset_root': str(dataset / 'lerobot'),
               'repo_id': 'xr/' + manifest['episode_id'], 'device': runtime['device'],
               'output': str(folder / 'native-training'), 'result_path': str(folder / 'native-result.json')}
    atomic_json(folder / 'native-request.json', request)
    argv = [runtime['python'], str(p.root / 'tools/official_ml_worker.py'), 'train', str(folder / 'native-request.json')]
    if not worker(p, job, argv):
        return
    result = json.loads((folder / 'native-result.json').read_text())
    if not result.get('ok') or result.get('strict_reload') is not True or result.get('action_contract') != action_contract():
        raise ValueError('official_training_checkpoint_unverified')
    checkpoint = Path(result['checkpoint']).resolve()
    if not checkpoint.is_relative_to((folder / 'native-training/checkpoints').resolve()):
        raise ValueError('official_training_checkpoint_path_invalid')
    if any(path.is_symlink() for path in checkpoint.rglob('*')):
        raise ValueError('official_training_checkpoint_symlink')
    # Preserve the complete native optimizer/RNG and processors for later
    # native continuation. No fabricated legacy normalization.json is added.
    model = p.var / 'models' / job['id']; model.mkdir(exist_ok=False)
    shutil.copytree(checkpoint, model / 'checkpoint')
    atomic_json(model / 'native-result.json', result)
    metadata = {'kind': 'model', 'engine': ENGINE, 'policy': spec['preset'], 'policy_fps': info['fps'],
                'device_id': p.device_id, 'dataset_id': spec['dataset_id'], 'dataset_task': manifest.get('task'),
                'dataset_manifest_sha256': digest(dataset / 'manifest.json'),
                'action_contract': action_contract(), 'action_schema': info['features']['action'],
                'observation_schema': {k: v for k, v in info['features'].items() if k.startswith('observation.')},
                'training': {**spec, 'device': result['device'], 'total_steps': spec['steps']},
                'runtime_environment': result['environment'], 'architecture': 'pytorch-portable',
                'lerobot_revision': result['environment']['lerobot_revision'],
                'installation': 'STAGED', 'execution_authorized': False,
                'robot_model': manifest.get('robot_model', 'onero_h1'),
                'source_kind': manifest.get('source_kind', 'unverified'),
                'provenance': manifest.get('provenance', 'official native training; physical task not validated')}
    validate_model(model, metadata)
    seal(model, job['id'], metadata)
    p.update_job(job['id'], state='SUCCEEDED', progress=100, model_id=job['id'], result=result, error=None)


def infer(p, job):
    from .training import worker
    spec = job['spec']
    model = p.var / 'models' / safe_id(spec['model_id'])
    manifest = json.loads((model / 'manifest.json').read_text())
    verify_files(model, manifest)
    checkpoint = validate_model(model, manifest)
    runtime = ml_runtime(p)
    dataset = p.var / 'datasets' / safe_id(manifest['dataset_id'])
    data_manifest = json.loads((dataset / 'manifest.json').read_text())
    if digest(dataset / 'manifest.json') != manifest['dataset_manifest_sha256']:
        raise ValueError('official_inference_source_dataset_changed')
    verify_files(dataset, data_manifest)
    folder = p.var / 'jobs' / job['id']; folder.mkdir(exist_ok=True)
    output = folder / 'inference.json'
    atomic_json(folder / 'native-request.json', {'checkpoint': str(checkpoint), 'dataset_root': str(dataset / 'lerobot'),
        'repo_id': 'xr/' + manifest['dataset_id'], 'device': runtime['device'], 'task': spec['task'], 'result_path': str(output)})
    if worker(p, job, [runtime['python'], str(p.root / 'tools/official_ml_worker.py'), 'infer', str(folder / 'native-request.json')]):
        result = json.loads(output.read_text())
        if not result.get('ok') or result.get('execution') is not False or result.get('action_contract') != action_contract():
            raise ValueError('official_inference_result_invalid')
        p.update_job(job['id'], state='SUCCEEDED', result=result, progress=100)


def install(p, model_id):
    folder = p.var / 'models' / safe_id(model_id)
    manifest = json.loads((folder / 'manifest.json').read_text())
    if manifest.get('kind') != 'model':
        raise ValueError('不是官方模型包')
    verify_files(folder, manifest)
    validate_model(folder, manifest)
    ml_runtime(p)
    with p.lock:
        prior = p.db.get('installation', 'current')
        value = {'model_id': model_id, 'engine': ENGINE, 'state': 'INSTALLED', 'at': utc(),
                 'previous_model_id': prior.get('model_id') if prior else None,
                 'execution_authorized': False, 'hardware_binding_verified': False,
                 'action_contract': action_contract()}
        p.db.put('installation', 'current', value)
        p.db.put('installation-history', str(time.time_ns()), value)
        return value
