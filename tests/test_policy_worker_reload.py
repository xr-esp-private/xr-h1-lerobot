"""P0.1: live_policy_worker Torch加载独立进程严格重载验证(ML venv)。

plan wsl-closed-loop-next-plan-20261109 P0：
- 独立子进程以显式XR_POLICY_BACKEND=torch运行，ready必须如实显示engine/device
  (有CUDA时cuda，禁止单纯宣称FP32而静默跑CPU)；
- 同一观测喂两次，输出逐位一致(确定性)；
- 观测来自真实fixture样本(图像/状态为训练同分布)，非随机噪声。
"""
import base64
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _worker_env(backend='torch'):
    env = {k: v for k, v in os.environ.items() if not k.startswith('XR_')}
    env['XR_POLICY_BACKEND'] = backend
    env['PYTHONUNBUFFERED'] = '1'
    return env


def _feed_once(proc, payload):
    proc.stdin.write(payload + '\n')
    proc.stdin.flush()
    line = proc.stdout.readline()
    return json.loads(line)


def test_torch_worker_reload_determinism_and_honest_device(tmp_path):
    fixtures = ROOT / 'var/checks/onboard-npu/20261106-151653/fixtures'
    policy_path = ROOT / 'var/models/1bd1c39105334e85baceca949ebfa994/checkpoint/policy'
    if not fixtures.is_dir() or not (policy_path / 'config.json').is_file():
        pytest.skip('缺少实测观测或本机模型检查点')
    torch = pytest.importorskip('torch')
    samples = [json.loads(l) for l in (fixtures / 'samples.jsonl').read_text().splitlines()]
    s = next(x for x in samples if x.get('active_subset'))
    state = s['state']
    images = {}
    for cam in ('head', 'left'):
        images[cam] = base64.b64encode((fixtures / s['images'][cam]['file']).read_bytes()).decode()
    obs = {'position_rad': state[:14], 'valid': True,
           'gripper_opening': [state[14], state[15]], 'gripper_valid': [True, True],
           'gripper_feedback_age_s': [0.0, 0.0], 'feedback_age_s': 0.0,
           'images': images}
    payload = json.dumps({'observation': obs, 'task': 'reload determinism test', 'obs_id': 'reload-0001'})

    proc = subprocess.Popen(
        [sys.executable, str(ROOT / 'tools/live_policy_worker.py'),
         str(policy_path)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, env=_worker_env(), cwd=str(ROOT))
    try:
        ready = json.loads(proc.stdout.readline())
        assert ready.get('ready') is True and ready.get('engine') == 'torch'
        # 真实设备显示：有CUDA必须cuda，无CUDA如实cpu——禁止单方面宣称
        expected = 'cuda' if torch.cuda.is_available() else 'cpu'
        assert ready.get('device') == expected, ready
        r1 = _feed_once(proc, payload)
        r2 = _feed_once(proc, payload)
        assert 'error' not in r1 and 'error' not in r2, (r1.get('error'), r2.get('error'))
        assert r1['actions_postprocessed'] is True
        assert len(r1['actions']) == 8 and all(len(row) == 16 for row in r1['actions'])
        assert r1['actions'] == r2['actions'], '同输入两次推理输出不一致'
        assert r1.get('obs_id') == 'reload-0001', 'worker未回显obs_id'
        assert len(r1['full_actions']) == 16
        full_request=json.loads(payload);full_request['action_steps']=16
        full=_feed_once(proc,json.dumps(full_request))
        assert 'error' not in full
        assert full['actions']==r1['full_actions']
        assert full['actions'][:8]==r1['actions']
        full_request['action_steps']=0
        assert 'error' in _feed_once(proc,json.dumps(full_request))
    finally:
        proc.stdin.close()
        proc.terminate()
        proc.wait(timeout=10)
