"""T07: 本机策略运行backend/velocity参数校验(平台venv)。

覆盖 plan AC-07 可离线部分：backend枚举、velocity类型/范围(拒bool/NaN/越界/字符串)、
默认兼容(.1745329252/auto)。worker加载失败路径见test_policy_worker_split.py(ML venv)；
真实NPU初始化/精度/性能属板端hardware测试，不以Mock冒充(plan 9.4)。
"""
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tests'))

from test_follow_execution import platform  # noqa: E402
from xr_lerobot.app import create_app  # noqa: E402

MODEL = {'kind': 'model', 'policy': 'act', 'files': [], 'dataset_task': 't',
         'robot_model': 'xr-h1', 'action_contract': None}


def make_collector(tmp_path):
    p = platform(tmp_path / 'collector')
    m = p.var / 'models' / 'm1'
    m.mkdir(parents=True)
    (m / 'manifest.json').write_text(json.dumps(MODEL))
    (m / 'checkpoint').mkdir()
    (m / 'checkpoint' / 'policy').mkdir()
    (m / 'checkpoint' / 'policy' / 'config.json').write_text(json.dumps({'type': 'act', 'n_action_steps': 8}))
    p.launch=lambda job,worker:None
    return p, m


def post(c, body):
    return c.post('/api/v1/follow-jobs', json={**body,**({'target_device_id':'wired-h1'} if body.get('mode')=='hardware' else {})},
                  headers={'X-Idempotency-Key': body.get('_key', 'k1')})


BASE = {'source':'policy','transport':'wired','ttl_ms':1000,'model_id': 'm1', 'mode': 'rehearsal', '_key': 'k'}


class TestLocalPolicyParams:
    def test_backend_enum_rejected(self, tmp_path):
        p, _ = make_collector(tmp_path)
        with TestClient(create_app(p, False), base_url='http://testserver:8092') as c:
            for bad in ('cuda', 'npu', 'rknn', 1, None, '', 'RKNn'):
                r = post(c, {**BASE, 'backend': bad, '_key': f'k{bad!r}'})
                assert r.status_code in (409,422), bad

    def test_velocity_validation(self, tmp_path):
        p, _ = make_collector(tmp_path)
        with TestClient(create_app(p, False), base_url='http://testserver:8092') as c:
            for bad in (True, 'fast', 0.01, 0.2, -0.05, None):
                r = post(c, {**BASE, 'velocity': bad, '_key': f'kv{bad!r}'})
                assert r.status_code in (409,422), bad
            for literal in ('NaN', 'Infinity'):  # 标准JSON不可编码，用原始body覆盖
                r = c.post('/api/v1/follow-jobs', content=f'{{"model_id":"m1","mode":"rehearsal","velocity":{literal}}}',
                           headers={'X-Idempotency-Key': f'kv{literal}', 'Content-Type': 'application/json'})
                assert r.status_code in (409,422), literal

    def test_valid_params_pass_through(self, tmp_path):
        p, _ = make_collector(tmp_path)
        with TestClient(create_app(p, False), base_url='http://testserver:8092') as c:
            r = post(c, {**BASE, 'backend': 'torch', 'velocity': 0.05, 'mode': 'hardware',
                         'observe_only': True, 'cameras': ['head', 'left'], 'async_replan':True,
                         'policy_chunk_points':16, 'work_entry':'nearest', '_key': 'ok1'})
            assert r.status_code == 200
            spec = r.json()['spec']
            assert spec['backend'] == 'torch' and spec['velocity'] == 0.05
            assert spec['async_replan'] is True and spec['policy_chunk_points']==16 and spec['work_entry']=='nearest'

    def test_defaults_backward_compatible(self, tmp_path):
        p, _ = make_collector(tmp_path)
        with TestClient(create_app(p, False), base_url='http://testserver:8092') as c:
            r = post(c, {**BASE, '_key': 'ok2'})
            assert r.status_code == 200
            spec = r.json()['spec']
            assert spec['backend'] == 'auto' and abs(spec['velocity'] - .1745329252) < 1e-9
