import json
import pytest
from fastapi.testclient import TestClient
from xr_lerobot.app import create_app
from xr_lerobot.core import Platform, atomic_json, digest
from xr_lerobot.training import continuation_source


@pytest.fixture
def setup(tmp_path):
    p=Platform(tmp_path, {'role':'trainer','host':'192.168.5.41','port':8092,'min_free_bytes':0})
    dataset=p.var/'datasets/data';dataset.mkdir()
    atomic_json(dataset/'manifest.json',{'category':'trainable','active_side':'left'})
    model=p.var/'models/previous';policy=model/'checkpoint/policy';policy.mkdir(parents=True)
    (policy/'config.json').write_text('{}')
    (policy/'model.safetensors').write_bytes(b'weights')
    source={'policy':'act','dataset_id':'data','active_side':'left','training':{'steps':2000},
            'dataset_manifest_sha256':digest(dataset/'manifest.json'),
            'files':[{'path':'checkpoint/policy/model.safetensors','sha256':digest(policy/'model.safetensors')}]}
    atomic_json(model/'manifest.json',source)
    return p,dataset,model,source


def test_api_keeps_continuation_provenance_and_rejects_wrong_preset(setup,monkeypatch):
    p,_,_,_=setup
    launched=[];monkeypatch.setattr(p,'launch',lambda job,fn:launched.append(job))
    client=TestClient(create_app(p,discovery=False),base_url='http://testserver:8092')
    spec={'dataset_id':'data','preset':'act','steps':10000,'batch_size':4,'resume_model_id':'previous'}
    bad=client.post('/api/v1/training-jobs',json={**spec,'preset':'smolvla'})
    assert bad.status_code==409 and not launched and not p.db.all('job')
    result=client.post('/api/v1/training-jobs',json=spec)
    assert result.status_code==200 and result.json()['spec']==spec
    assert len(launched)==1


@pytest.mark.parametrize('change,reason', [('dataset_id','同一数据集'),('active_side','活动机械臂'),('dataset_manifest_sha256','版本')])
def test_continuation_rejects_changed_source(setup,change,reason):
    p,dataset,model,source=setup
    source[change]='changed';atomic_json(model/'manifest.json',source)
    with pytest.raises(ValueError,match=reason):
        continuation_source(p,{'dataset_id':'data','preset':'act','resume_model_id':'previous'},json.loads((dataset/'manifest.json').read_text()))


def test_worker_verification_rejects_corrupt_weights_and_path(setup):
    p,dataset,model,_=setup
    spec={'dataset_id':'data','preset':'act','resume_model_id':'previous'}
    manifest=json.loads((dataset/'manifest.json').read_text())
    assert continuation_source(p,spec,manifest,verify=True)[0]==model
    (model/'checkpoint/policy/model.safetensors').write_bytes(b'corrupted')
    with pytest.raises(ValueError,match='哈希'):
        continuation_source(p,spec,manifest,verify=True)
    with pytest.raises(ValueError):continuation_source(p,{**spec,'resume_model_id':'../escape'},manifest)


def test_new_training_remains_supported(setup):
    p,_,_,_=setup
    assert continuation_source(p,{'dataset_id':'data','preset':'act'}, {}) is None


def test_install_accepts_single_arm_camera_subset(tmp_path, monkeypatch):
    """单臂模型manifest缺非活动侧相机时应可安装(2026-11-10现场:板端config声明3相机)."""
    import json as _json
    from xr_lerobot import training as T
    JOINT14 = ['left_joint_%d' % i for i in range(1, 8)] + ['right_joint_%d' % i for i in range(1, 8)]
    GRIP = ['left_gripper_opening', 'right_gripper_opening']
    cam = {'dtype': 'image', 'shape': [480, 640, 3], 'names': ['height', 'width', 'channels']}
    state = {'dtype': 'float32', 'shape': [16], 'names': JOINT14 + GRIP}
    board_obs = {'observation.state': state, 'observation.images.head': cam,
                 'observation.images.left': cam, 'observation.images.right': cam}
    action = dict(state)
    class P:
        var = tmp_path
        class db:
            store = {}
            @classmethod
            def get(cls, collection, key): return cls.store.get(collection, {}).get(key)
            @classmethod
            def put(cls, collection, key, v): cls.store.setdefault(collection, {})[key] = v
        config = {'robot_model': 'xr-aih1', 'calibration_version': 'c' * 64,
                  'observation_schema': board_obs, 'action_schema': action}
    model_obs = {k: v for k, v in board_obs.items() if k != 'observation.images.right'}
    manifest = {'kind': 'model', 'episode_id': 'm1', 'state': 'SEALED', 'category': 'model',
                'files': [], 'robot_model': 'xr-aih1', 'calibration_version': 'c' * 64,
                'observation_schema': model_obs, 'action_schema': action,
                'architecture': 'pytorch-portable', 'active_side': 'left',
                'policy': 'act'}
    folder = tmp_path / 'models' / 'm1'; folder.mkdir(parents=True)
    (folder / 'manifest.json').write_text(_json.dumps(manifest))
    monkeypatch.setattr(T, 'validate_manifest', lambda m: None)
    from xr_lerobot.policy_schema import validate_model
    monkeypatch.setattr('xr_lerobot.policy_schema.validate_model', lambda f, m: 16)
    assert not hasattr(T, 'install_model')
    assert _json.loads((folder / 'manifest.json').read_text())['active_side'] == 'left'
