"""T05: live_policy_worker split后端加载失败路径(ML venv: 需numpy/PIL，无NPU)。

制品缺失/哈希不匹配/未知变体/显式后端缺制品/未知环境值均SystemExit，绝不静默回退
(plan AC-07可离线部分)。真实NPU初始化/推理属板端hardware测试，不以Mock冒充(plan 9.4)。
"""
import hashlib
import json
import sys
from pathlib import Path

import pytest

pytest.importorskip('numpy')

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

import live_policy_worker as w  # noqa: E402


def make_backend_dir(tmp_path, variant='split', good_hash=True):
    d = tmp_path / 'policy'
    (d / 'backend_split').mkdir(parents=True)
    (d / 'backend_split' / 'backbone.rknn').write_bytes(b'x')
    (d / 'backend_split' / 'split_transformer.onnx').write_bytes(b'y')
    sha = {'backbone': hashlib.sha256(b'x').hexdigest() if good_hash else 'a' * 64,
           'transformer': hashlib.sha256(b'y').hexdigest() if good_hash else 'b' * 64}
    (d / 'backend_split' / 'backend.json').write_text(json.dumps(
        {'variant': variant, 'target_platform': 'rk3576', 'image_hw': [480, 640], 'sha256': sha}))
    return d


class TestSplitLoadFailures:
    def test_missing_backend_dir_fails(self, tmp_path):
        d = tmp_path / 'policy'
        d.mkdir()
        with pytest.raises(SystemExit, match='backend.json'):
            w.load_split(d)

    def test_hash_mismatch_fails(self, tmp_path):
        d = make_backend_dir(tmp_path, good_hash=False)
        with pytest.raises(SystemExit, match='哈希不匹配'):
            w.load_split(d)

    def test_unknown_variant_rejected(self, tmp_path):
        d = make_backend_dir(tmp_path, variant='full')
        with pytest.raises(SystemExit, match='split变体'):
            w.load_split(d)

    def test_missing_artifact_file(self, tmp_path):
        d = make_backend_dir(tmp_path)
        (d / 'backend_split' / 'backbone.rknn').unlink()
        with pytest.raises(SystemExit, match='文件缺失'):
            w.load_split(d)


class TestServeBackendSelection:
    def test_unknown_backend_env_rejected(self, tmp_path, monkeypatch):
        d = tmp_path / 'policy'
        d.mkdir()
        monkeypatch.setenv('XR_POLICY_BACKEND', 'cuda')
        with pytest.raises(SystemExit, match='未知'):
            w.serve(d)

    def test_explicit_onnx_cpu_missing_artifact(self, tmp_path, monkeypatch):
        d = tmp_path / 'policy'
        d.mkdir()
        (d / 'config.json').write_text(json.dumps({'type': 'act'}))
        monkeypatch.setenv('XR_POLICY_BACKEND', 'onnx_cpu')
        with pytest.raises(SystemExit, match='policy.onnx'):
            w.serve(d)  # 显式选择缺制品: SystemExit而非回退
