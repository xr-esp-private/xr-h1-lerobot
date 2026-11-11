"""T01 后端协议/schema单元测试（平台venv可跑，无torch/onnx/rknn依赖）。

覆盖 plan AC-04/07/08 的纯逻辑部分：
- backend 枚举拒绝伪值；auto 保留旧优先规则且如实回引擎；
- 显式 rknn/onnx_cpu 缺制品、target不符、多义变体均结构化失败——静默回CPU是禁止项；
- backend_variants schema：字段缺失/路径回溯/重复/坏hash/坏精度全拒绝；
- 观测时间质量分级：接收时刻不得升级为采样时刻。
"""
import pytest

from xr_lerobot.policy_backends import (
    BACKENDS, classify_observation_timing, normalize_backend,
    resolve_backend, select_variant, validate_backend_variants,
)

HEX = 'a' * 64


def _variant(**over):
    v = {'name': 'rk3576-fp16-full', 'backend': 'rknn', 'target_platform': 'rk3576',
         'precision': 'fp16', 'source_model_id': 'm1',
         'files': [{'path': 'backend/rknn/policy.rknn', 'size': 10, 'sha256': HEX}]}
    v.update(over)
    return v


class TestNormalizeBackend:
    def test_valid(self):
        for b in BACKENDS:
            assert normalize_backend(b) == b

    @pytest.mark.parametrize('bad', [None, True, False, '', 'Torch', 'cuda', 'npu', 1, ['rknn']])
    def test_invalid(self, bad):
        with pytest.raises(ValueError):
            normalize_backend(bad)


class TestValidateBackendVariants:
    def test_ok(self):
        assert validate_backend_variants([_variant()]) == [_variant()]

    def test_rejects_non_list(self):
        with pytest.raises(ValueError):
            validate_backend_variants({'backend': 'rknn'})

    @pytest.mark.parametrize('over', [
        {'name': ''}, {'backend': 'torch'}, {'backend': 'cuda'}, {'precision': 'int4'},
        {'target_platform': ''}, {'files': []}, {'files': 'x'},
        {'files': [{'path': '/abs/policy.rknn', 'size': 1, 'sha256': HEX}]},
        {'files': [{'path': '../escape.rknn', 'size': 1, 'sha256': HEX}]},
        {'files': [{'path': 'a//b.rknn', 'size': 1, 'sha256': HEX}]},
        {'files': [{'path': 'ok.rknn', 'size': 0, 'sha256': HEX}]},
        {'files': [{'path': 'ok.rknn', 'size': 1, 'sha256': 'xyz'}]},
        {'files': [{'path': 'ok.rknn', 'size': 1, 'sha256': HEX.upper()}]},
        {'files': [{'path': 'ok.rknn', 'size': 1}]},
    ])
    def test_rejects_bad_variants(self, over):
        with pytest.raises(ValueError):
            validate_backend_variants([_variant(**over)])

    def test_rejects_duplicate_name_or_path(self):
        two = [_variant(), _variant(files=[{'path': 'other.rknn', 'size': 1, 'sha256': HEX}])]
        with pytest.raises(ValueError):
            validate_backend_variants(two)  # 同名
        two[1]['name'] = 'v2'
        two[1]['files'][0]['path'] = _variant()['files'][0]['path']
        with pytest.raises(ValueError):
            validate_backend_variants(two)  # 同路径


class TestResolveBackend:
    ENV_CUDA = {'target_platform': None, 'has_cuda': True}
    ENV_CPU = {'target_platform': 'rk3576', 'has_cuda': False}

    def _manifest(self, variants=(), onnx=False):
        files = [{'path': 'checkpoint/policy/model.safetensors'}]
        if onnx:
            files.append({'path': 'checkpoint/policy/policy.onnx'})
        return {'files': files, 'backend_variants': list(variants)}

    def test_auto_cuda_prefers_torch_source(self):
        r = resolve_backend('auto', self._manifest(onnx=True), self.ENV_CUDA)
        assert r == {'engine': 'torch', 'kind': 'source', 'variant': None}

    def test_auto_cpu_uses_onnx_when_listed(self):
        r = resolve_backend('auto', self._manifest(onnx=True), self.ENV_CPU)
        assert r['engine'] == 'onnxruntime' and r['kind'] == 'source'

    def test_auto_cpu_falls_back_torch_without_onnx(self):
        r = resolve_backend('auto', self._manifest(), self.ENV_CPU)
        assert r['engine'] == 'torch'  # 兼容旧行为；上层必须如实上报engine

    def test_explicit_torch(self):
        r = resolve_backend('torch', self._manifest(), self.ENV_CPU)
        assert r == {'engine': 'torch', 'kind': 'source', 'variant': None}

    def test_explicit_rknn_requires_matching_variant(self):
        m = self._manifest(variants=[_variant()])
        r = resolve_backend('rknn', m, {'target_platform': 'rk3576', 'has_cuda': False})
        assert r['engine'] == 'rknn' and r['kind'] == 'variant'
        assert r['variant']['name'] == 'rk3576-fp16-full'

    def test_explicit_rknn_missing_variant_fails_no_fallback(self):
        with pytest.raises(ValueError, match='rknn'):
            resolve_backend('rknn', self._manifest(), self.ENV_CPU)
        with pytest.raises(ValueError):
            # target不符同样拒绝——换芯片必须重新转换验收
            resolve_backend('rknn', self._manifest(variants=[_variant()]),
                            {'target_platform': 'rk3588', 'has_cuda': False})

    def test_explicit_onnx_cpu_variant(self):
        v = _variant(backend='onnx_cpu', name='cpu-split', precision='fp32')
        r = resolve_backend('onnx_cpu', self._manifest(variants=[v]), self.ENV_CPU)
        assert r['engine'] == 'onnxruntime' and r['variant']['name'] == 'cpu-split'

    def test_select_variant_refuses_ambiguity(self):
        two = [_variant(), _variant(name='v2')]
        with pytest.raises(ValueError, match='拒绝猜测'):
            select_variant(two, 'rknn', 'rk3576')

    def test_environment_required(self):
        with pytest.raises(ValueError):
            resolve_backend('auto', self._manifest(), {'has_cuda': True})


class TestObservationTimingQuality:
    def test_missing_stamp_is_receive_only(self):
        assert classify_observation_timing(None, 1.0) == 'receive_only'
        assert classify_observation_timing(0, 1.0) == 'receive_only'

    def test_skew_reset_downgrades(self):
        assert classify_observation_timing(123.0, 1.0, skew_reset=True) == 'receive_only'

    def test_present_stamp_still_relative_estimate(self):
        # 无跨机钟校准证据时不得自称 source_verified
        assert classify_observation_timing(123.0, 1.0) == 'relative_estimate'

    def test_no_recv_is_receive_only(self):
        assert classify_observation_timing(123.0, None) == 'receive_only'
