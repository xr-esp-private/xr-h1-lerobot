"""策略推理后端协议与制品元数据校验。

平台侧纯定义/校验模块：禁止导入 torch/onnx/onnxruntime/rknn（.venv-agent 保持轻量）。
按 docs/agent-tasks/onboard-rk3576-npu/plan.md 5.1/5.5/5.6：
- backend 枚举 auto/torch/onnx_cpu/rknn；auto 保留旧优先规则，rknn 必须显式选择；
- 显式请求的后端缺制品/target不符/依赖不兼容时结构化失败，禁止静默回退 CPU；
- backend_variants 制品元数据 schema（派生模型包扩展，源 checkpoint 保留）；
- 观测时间质量三分级：source_verified / relative_estimate / receive_only，
  接收至提交不得冒充采样至提交。
"""
from .artifacts import safe_file

BACKENDS = ('auto', 'torch', 'onnx_cpu', 'rknn')
VARIANT_SCHEMA = 'onboard-npu-backend-variants/1'
TIMESTAMP_QUALITY = ('source_verified', 'relative_estimate', 'receive_only')
# 每后端允许的制品文件类型（变体files至少含一个主制品）
_VARIANT_REQUIRED_KEYS = ('name', 'backend', 'target_platform', 'precision', 'files', 'source_model_id')
_ENGINE_BY_BACKEND = {'torch': 'torch', 'onnx_cpu': 'onnxruntime', 'rknn': 'rknn'}


def normalize_backend(value):
    """校验并归一化后端选择；拒绝伪值（bool/None/未知/大小写变体不猜测）。"""
    if not isinstance(value, str) or isinstance(value, bool) or value not in BACKENDS:
        raise ValueError(f'后端必须是 {"、".join(BACKENDS)} 之一: {value!r}')
    return value


def validate_backend_variants(variants):
    """校验模型包 manifest.backend_variants 字段；返回归一化后的变体列表。

    每变体：name/backend/target_platform/precision/files/source_model_id 必填；
    files 路径经 safe_file 语义校验（拒绝绝对路径、..、重复），sha256 为64位hex；
    backend 限 rknn/onnx_cpu（torch 走源 checkpoint，不作为变体登记）。
    """
    if not isinstance(variants, list):
        raise ValueError('backend_variants 必须是列表')
    seen_names, seen_paths = set(), set()
    for variant in variants:
        if not isinstance(variant, dict) or any(k not in variant for k in _VARIANT_REQUIRED_KEYS):
            raise ValueError('后端变体字段缺失: ' + ','.join(_VARIANT_REQUIRED_KEYS))
        if not isinstance(variant['name'], str) or not variant['name'] or variant['name'] in seen_names:
            raise ValueError('变体名称为空或重复')
        seen_names.add(variant['name'])
        if variant['backend'] not in ('rknn', 'onnx_cpu'):
            raise ValueError('变体后端仅支持 rknn/onnx_cpu')
        if variant['precision'] not in ('fp16', 'fp32', 'int8-partial', 'int8'):
            raise ValueError('变体精度取值错误')
        if not isinstance(variant['target_platform'], str) or not variant['target_platform']:
            raise ValueError('变体缺少目标平台')
        files = variant['files']
        if not isinstance(files, list) or not files:
            raise ValueError('变体制品文件为空')
        for item in files:
            if not isinstance(item, dict) or not all(k in item for k in ('path', 'size', 'sha256')):
                raise ValueError('变体制品需含 path/size/sha256')
            safe_file('/tmp', item['path'])  # 语义校验，拒绝绝对/回溯/空段
            if item['path'] in seen_paths:
                raise ValueError('变体制品路径重复: ' + item['path'])
            seen_paths.add(item['path'])
            if not isinstance(item['size'], int) or item['size'] <= 0:
                raise ValueError('变体制品大小非法')
            sha = item['sha256']
            if not isinstance(sha, str) or len(sha) != 64 or any(c not in '0123456789abcdef' for c in sha):
                raise ValueError('变体制品哈希非法')
    return variants


def select_variant(variants, backend, target_platform):
    """按显式后端与目标平台选择唯一变体；不存在或多义即失败，不猜测布局。"""
    matches = [v for v in variants if v['backend'] == backend and v['target_platform'] == target_platform]
    if not matches:
        raise ValueError(f'模型包没有 {backend}@{target_platform} 的已验收后端制品')
    if len(matches) > 1:
        raise ValueError(f'{backend}@{target_platform} 存在多个变体，拒绝猜测: ' +
                         ','.join(v['name'] for v in matches))
    return matches[0]


def resolve_backend(requested, model_manifest, environment):
    """把请求的后端解析为可执行计划或结构化失败。

    返回 {'engine': 'torch'|'onnxruntime'|'rknn', 'kind': 'source'|'variant', 'variant': {...}|None}。
    - auto：保留旧优先——有 CUDA 用 torch 源 checkpoint；纯 CPU 且包内有 policy.onnx
      用 onnx_cpu；都不满足时 torch 兜底（兼容旧行为，允许回退但必须如实上报 engine）。
    - torch：源 checkpoint 路径（架构仍为 pytorch-portable）。
    - onnx_cpu/rknn：必须命中 backend_variants 中的已验收制品，环境 target 不符/缺文件
      即 BackendUnavailable，调用方必须让任务 FAILED，禁止静默换 CPU。
    environment 至少含 {'target_platform': str|None, 'has_cuda': bool}。
    """
    requested = normalize_backend(requested)
    if not isinstance(environment, dict) or 'target_platform' not in environment or 'has_cuda' not in environment:
        raise ValueError('环境探测结果不完整')
    variants = model_manifest.get('backend_variants') or []
    if variants:
        validate_backend_variants(variants)
    if requested == 'auto':
        if environment['has_cuda']:
            return {'engine': 'torch', 'kind': 'source', 'variant': None}
        onnx_files = [f['path'] for f in model_manifest.get('files', [])
                      if f['path'].endswith('policy.onnx')]
        if onnx_files:
            return {'engine': 'onnxruntime', 'kind': 'source', 'variant': None}
        return {'engine': 'torch', 'kind': 'source', 'variant': None}
    if requested == 'torch':
        return {'engine': 'torch', 'kind': 'source', 'variant': None}
    variant = select_variant(variants, requested, environment['target_platform'])
    return {'engine': _ENGINE_BY_BACKEND[requested], 'kind': 'variant', 'variant': variant}


def classify_observation_timing(header_stamp, monotonic_recv, skew_reset=False):
    """观测时间质量分级（plan 5.5）：不得把接收时刻冒充采样时刻。

    source_verified：发布端 header stamp 与本机单调钟已校准且未发生重置/倒退；
    relative_estimate：用运行最小往返差估计的相对传输增量（现状 camera_worker 做法）；
    receive_only：只有接收单调时刻可用（stamp 缺失/重置后未恢复）。
    """
    if skew_reset:
        return 'receive_only'
    if header_stamp is None or float(header_stamp) <= 0:
        return 'receive_only'
    if monotonic_recv is None:
        return 'receive_only'
    # header_stamp>0 且未标记重置时，当前实现仍是相对估计（无跨机钟校准证据）
    return 'relative_estimate'
