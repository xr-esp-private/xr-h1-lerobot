import json
from pathlib import Path
import sys

from fastapi.testclient import TestClient
import pytest

from xr_lerobot.app import create_app
from xr_lerobot.core import Platform, atomic_json
from xr_lerobot.official_contract import ENGINE, FEATURE_NAMES, action_contract
from xr_lerobot import official_training as native
from xr_lerobot import training

REVISION = '7e241bd630a3719a56157a497ce5d08f244784f1'


@pytest.fixture(autouse=True)
def official_interpreter(monkeypatch):
    monkeypatch.setattr(native, 'official_python', lambda: Path(sys.executable))


def setup(tmp_path):
    p = Platform(tmp_path, {'role': 'trainer', 'name': 'native test', 'host': '127.0.0.1', 'port': 8092, 'min_free_bytes': 0})
    p.config['official_ml'] = {'python': sys.executable, 'device': 'cpu'}
    folder = p.var / 'datasets/native-fixture'
    (folder / 'lerobot/meta').mkdir(parents=True)
    info = {'features': {name: {'dtype': 'float32', 'shape': [16], 'names': list(FEATURE_NAMES)}
                         for name in ('action', 'observation.state')}, 'fps': 10, 'total_frames': 32, 'total_episodes': 2}
    info['features']['observation.images.head'] = {'dtype': 'video', 'shape': [64, 64, 3]}
    atomic_json(folder / 'lerobot/meta/info.json', info)
    manifest = training.seal(folder, 'native-fixture', {'kind': 'dataset', 'engine': ENGINE,
                              'action_contract': action_contract(), 'task': 'fixture'})
    spec = {'dataset_id': 'native-fixture', 'preset': 'act-smoke', 'steps': 2, 'batch_size': 1}
    return p, manifest, spec


def fake_worker(p, job, argv):
    request = json.loads(Path(argv[-1]).read_text())
    assert argv[0] == sys.executable
    assert argv[1].endswith('/tools/official_ml_worker.py')
    if argv[2] == 'train':
        checkpoint = Path(request['output']) / 'checkpoints/000002'
        pretrained = checkpoint / 'pretrained_model'; pretrained.mkdir(parents=True)
        atomic_json(pretrained / 'config.json', {'type': 'act', 'input_features': {'observation.state': {'shape': [16]}},
                                                'output_features': {'action': {'shape': [16]}}})
        for name in ('policy_preprocessor.json', 'policy_postprocessor.json', 'train_config.json'):
            atomic_json(pretrained / name, {'fixture_only': True})
        (pretrained / 'model.safetensors').write_bytes(b'mocked policy checkpoint')
        (checkpoint / 'training_state').mkdir()
        atomic_json(checkpoint / 'training_state/training_step.json', {'step': 2})
        result = {'ok': True, 'strict_reload': True, 'device': 'cpu', 'steps': 2,
                  'checkpoint': str(checkpoint), 'action_contract': action_contract(),
                  'environment': {'lerobot': '0.6.1', 'lerobot_revision': REVISION}}
    else:
        assert argv[2] == 'infer' and 'pretrained_model' in request['checkpoint']
        result = {'ok': True, 'execution': False, 'actions_postprocessed': True, 'raw_action': [.1] * 16,
                  'action_contract': action_contract()}
    atomic_json(request['result_path'], result)
    return True


def test_native_training_inference_and_install_do_not_use_legacy_format(tmp_path, monkeypatch):
    p, manifest, spec = setup(tmp_path)
    monkeypatch.setattr(training, 'worker', fake_worker)
    job, _ = p.new_job('training', spec)
    training.train(p, job)
    result = p.db.get('job', job['id'])
    assert result['state'] == 'SUCCEEDED'
    model = p.var / 'models' / result['model_id']
    saved = json.loads((model / 'manifest.json').read_text())
    assert saved['engine'] == ENGINE and saved['lerobot_revision'] == REVISION
    assert (model / 'checkpoint/training_state/training_step.json').is_file()
    assert not (model / 'checkpoint/normalization.json').exists()
    assert not (model / 'checkpoint/policy').exists()
    inference, _ = p.new_job('inference', {'model_id': job['id'], 'task': 'fixture'})
    training.infer(p, inference)
    assert p.db.get('job', inference['id'])['result']['execution'] is False
    installed = training.install_model(p, {'model_id': job['id']})
    assert installed['engine'] == ENGINE and installed['execution_authorized'] is False
    assert not installed['hardware_binding_verified']
    (model / 'checkpoint/pretrained_model/model.safetensors').write_bytes(b'corrupt')
    with pytest.raises(ValueError, match='hash_mismatch'): training.install_model(p, {'model_id': job['id']})


def test_native_api_admission_is_role_and_engine_aware(tmp_path, monkeypatch):
    p, manifest, spec = setup(tmp_path)
    launched = []
    monkeypatch.setattr(p, 'launch', lambda job, fn: launched.append((job, fn)))
    client = TestClient(create_app(p, discovery=False), base_url='http://testserver:8092')
    response = client.post('/api/v1/training-jobs', json=spec)
    assert response.status_code == 200 and len(launched) == 1
    assert client.get('/api/v1/capabilities').json()['official_ml']['configured'] is True
    changed = {**spec, 'preset': 'smolvla'}
    assert client.post('/api/v1/training-jobs', json=changed).status_code == 409
    assert len(launched) == 1
    p.config['role'] = 'collector'
    assert client.post('/api/v1/training-jobs', json=spec).status_code == 403


def test_native_admission_rejects_wrong_layout_resume_and_missing_environment(tmp_path, monkeypatch):
    p, manifest, spec = setup(tmp_path)
    with pytest.raises(ValueError, match='原生训练状态'):
        native.admission(p, spec | {'resume_model_id': 'old-model'}, manifest)
    with pytest.raises(ValueError, match='contract_mismatch'):
        native.admission(p, spec, manifest | {'action_contract': {'shape': [16]}})
    monkeypatch.setattr(native, 'official_python', lambda: Path('/missing/h1-lerobot/bin/python'))
    with pytest.raises(ValueError, match='python_missing'): native.admission(p, spec, manifest)


def test_cancelled_native_worker_never_publishes_model(tmp_path, monkeypatch):
    p, manifest, spec = setup(tmp_path)
    monkeypatch.setattr(training, 'worker', lambda *a: False)
    job, _ = p.new_job('training', spec)
    training.train(p, job)
    assert not (p.var / 'models' / job['id']).exists()
