"""Compatibility fix for integer image statistics in the pinned LeRobot revision.

Keep this fix in the project rather than editing the untracked vendor checkout.
Old sealed datasets require statistics repair; applying this fix does not rewrite them.
"""
from functools import wraps


def enable_safe_statistics():
    import numpy as np
    from lerobot.datasets.compute_stats import RunningQuantileStats
    original = RunningQuantileStats.update
    if getattr(original, '_xr_float64_statistics', False):
        return

    @wraps(original)
    def update(self, batch):
        # np.mean promotes uint8, but batch**2 happens BEFORE that promotion.
        # Cast before the multiplication, including incremental updates.
        return original(self, np.asarray(batch, dtype=np.float64))

    update._xr_float64_statistics = True
    RunningQuantileStats.update = update


def validate_image_statistics(stats):
    import numpy as np
    for key, values in stats.items():
        if not key.startswith('observation.images.'):
            continue
        minimum, maximum, std = (np.asarray(values[name]) for name in ('min', 'max', 'std'))
        if not all(np.isfinite(v).all() for v in (minimum, maximum, std)) or (std < 0).any():
            raise ValueError('图像统计包含无效数值：' + key)
        # Uniform channels may legitimately have zero variance. A changing
        # channel with exactly zero std is the integer-overflow failure mode.
        if np.any((maximum - minimum > 1e-5) & (std <= 0)):
            raise ValueError('图像标准差损坏（非纯色图像却为零）：' + key + '；请修复统计或重新导出训练集')
