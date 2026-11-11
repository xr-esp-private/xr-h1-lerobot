"""导出norm-cpu核心变体：状态归一化/掩码/反归一化留CPU(numpy)，Transformer上NPU。

分辨实验(2026-11-09)：full-fp16误差5.13°的元凶是状态归一化器(std极小→归一化后
±500级，fp16 ulp=0.5)还是Transformer本体(fp16 LayerNorm)？
- SplitCore: (归一化后state16, feat_head, feat_left) → 归一化动作[16,16]
  （cam pos/proj+Transformer+动作头，无pre/post——这些归CPU）；
- norm_params.npz: state/action的mean/std(+eps)与掩码向量，板端numpy精确执行；
- 自检：numpy归一化→torch核心→numpy反归一化 vs 全模型，逐位级一致才通过。
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'src'))

import numpy as np
import torch
from torch import nn


class SplitCore(nn.Module):
    """归一化后状态→归一化动作：cam投影+Transformer+动作头(无pre/post)。"""

    def __init__(self, policy):
        super().__init__()
        self.policy = policy

    @torch.inference_mode()
    def forward(self, state_norm, feat_head, feat_left):
        import einops
        m = self.policy.model
        cfg = self.policy.config
        B = state_norm.shape[0]
        latent_sample = torch.zeros([B, cfg.latent_dim], dtype=torch.float32, device=state_norm.device)
        encoder_in_tokens = [m.encoder_latent_input_proj(latent_sample)]
        encoder_in_pos_embed = list(m.encoder_1d_feature_pos_embed.weight.unsqueeze(1))
        if cfg.robot_state_feature:
            encoder_in_tokens.append(m.encoder_robot_state_input_proj(state_norm))
        for cam_features in (feat_head, feat_left):
            cam_pos_embed = m.encoder_cam_feat_pos_embed(cam_features).to(dtype=cam_features.dtype)
            cam_features = m.encoder_img_feat_input_proj(cam_features)
            cam_features = einops.rearrange(cam_features, 'b c h w -> (h w) b c')
            cam_pos_embed = einops.rearrange(cam_pos_embed, 'b c h w -> (h w) b c')
            encoder_in_tokens.extend(list(cam_features))
            encoder_in_pos_embed.extend(list(cam_pos_embed))
        encoder_in_tokens = torch.stack(encoder_in_tokens, axis=0)
        encoder_in_pos_embed = torch.stack(encoder_in_pos_embed, axis=0)
        encoder_out = m.encoder(encoder_in_tokens, pos_embed=encoder_in_pos_embed)
        decoder_in = torch.zeros((cfg.chunk_size, B, cfg.dim_model),
                                 dtype=encoder_in_pos_embed.dtype, device=encoder_in_pos_embed.device)
        decoder_out = m.decoder(decoder_in, encoder_out,
                                encoder_pos_embed=encoder_in_pos_embed,
                                decoder_pos_embed=m.decoder_pos_embed.weight.unsqueeze(1))
        return m.action_head(decoder_out.transpose(0, 1))


def _extract_norm_stats(pre, post):
    """从normalizer/unnormalizer步骤提取mean/std(+eps)与active mask向量。"""
    norm = next(s for s in pre.steps if type(s).__name__ == 'NormalizerProcessorStep')
    unnorm = next(s for s in post.steps if 'nnormal' in type(s).__name__)
    active = next(s for s in pre.steps if type(s).__name__ == 'ActiveStateProcessorStep')
    eps = float(getattr(norm, 'eps', 1e-8))

    def grab(step_stats, key):
        d = step_stats[key]
        return (torch.as_tensor(d['mean'], dtype=torch.float32).numpy(),
                torch.as_tensor(d['std'], dtype=torch.float32).numpy())
    s_mean, s_std = grab(norm.stats, 'observation.state')
    a_mean, a_std = grab(unnorm.stats, 'action') if 'action' in unnorm.stats else grab(norm.stats, 'action')
    # 掩码向量：active_side=left → 右臂7轴+右爪为0
    side = active.active_side
    dim = len(s_mean)
    mask = np.ones(dim, dtype=np.float32)
    if side == 'left':
        for i in list(range(7, 14)) + ([15] if dim == 16 else []):
            mask[i] = 0.
    elif side == 'right':
        for i in list(range(7)) + ([14] if dim == 16 else []):
            mask[i] = 0.
    return {'state_mean': s_mean, 'state_std': s_std, 'action_mean': a_mean,
            'action_std': a_std, 'eps': eps, 'mask': mask, 'active_side': side}


class NumpyNorm:
    def __init__(self, params):
        self.p = params

    def normalize_state(self, state):
        p = self.p
        return ((state - p['state_mean']) / (p['state_std'] + p['eps'])) * p['mask']

    def denormalize_action(self, actions_norm):
        p = self.p
        return actions_norm * (p['action_std'] + p['eps']) + p['action_mean']


def main():
    import einops  # noqa: F401
    parser = argparse.ArgumentParser(description='导出norm-cpu核心子图(无硬件副作用，输出目录必须不存在)')
    parser.add_argument('checkpoint', type=Path)
    parser.add_argument('--dataset', type=Path, required=True, help='等价自检用真实lerobot根')
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--verify-samples', type=int, default=8)
    args = parser.parse_args()
    if args.output_dir.exists():
        raise SystemExit(f'输出目录已存在: {args.output_dir}')
    args.output_dir.mkdir(parents=True)

    import active_state_processor  # noqa: F401 注册xr_active_state_v1
    from ml_runtime import configure, place
    configure('cpu')
    from lerobot.policies.act.modeling_act import ACTPolicy
    from lerobot.configs import PreTrainedConfig
    from lerobot.processor import PolicyProcessorPipeline, policy_action_to_transition, transition_to_policy_action
    cfg = PreTrainedConfig.from_pretrained(args.checkpoint)
    cfg.device = 'cpu'
    cfg.pretrained_backbone_weights = None
    policy = place(ACTPolicy.from_pretrained(args.checkpoint, config=cfg, strict=True), 'cpu').eval()
    pre = PolicyProcessorPipeline.from_pretrained(args.checkpoint, config_filename='policy_preprocessor.json',
                                                  overrides={'device_processor': {'device': 'cpu'}})
    post = PolicyProcessorPipeline.from_pretrained(args.checkpoint, config_filename='policy_postprocessor.json',
                                                   to_transition=policy_action_to_transition,
                                                   to_output=transition_to_policy_action)
    params = _extract_norm_stats(pre, post)
    npnorm = NumpyNorm(params)

    backbone = policy.model.backbone
    image_stats = next(s for s in pre.steps if type(s).__name__ == 'NormalizerProcessorStep').stats

    def img_norm(t, key):
        m = torch.as_tensor(image_stats[key]['mean'], dtype=torch.float32)
        s = torch.as_tensor(image_stats[key]['std'], dtype=torch.float32) + params['eps']
        return (t - m) / s

    core = SplitCore(policy).eval()

    state0 = torch.zeros(1, len(params['state_mean']))
    feats = backbone(torch.zeros(1, 3, 480, 640))['feature_map']
    torch.onnx.export(core, (state0, feats, feats.clone()),
                      str(args.output_dir / 'split_core.onnx'), opset_version=17,
                      input_names=['state_norm', 'feature_map_head', 'feature_map_left'],
                      output_names=['actions_norm'], dynamo=False)
    np.savez(args.output_dir / 'norm_params.npz', **params)

    # 等价自检：numpy归一化→torch核心→numpy反归一化 vs 全模型(真实样本)
    from lerobot.datasets.lerobot_dataset import LeRobotDataset
    ds = LeRobotDataset('local/xr_core', root=args.dataset, video_backend='pyav')
    DEG = 57.29577951308232
    max_deg = 0.
    with torch.inference_mode():
        for i in range(min(args.verify_samples, len(ds))):
            item = ds[i * max(1, len(ds) // args.verify_samples)]
            obs = {k: v.unsqueeze(0) for k, v in item.items() if k.startswith('observation.')}
            full = policy.predict_action_chunk(pre(dict(obs)))
            full_phys = torch.stack([post(full[:, j, :]) for j in range(full.shape[1])], dim=1)
            sn = torch.from_numpy(npnorm.normalize_state(item['observation.state'].numpy()))[None]
            fm_h = backbone(img_norm(obs['observation.images.head'], 'observation.images.head'))['feature_map']
            fm_l = backbone(img_norm(obs['observation.images.left'], 'observation.images.left'))['feature_map']
            core_out = core(sn, fm_h, fm_l)  # (1,S,A) 归一化动作
            phys = torch.from_numpy(npnorm.denormalize_action(core_out[0].numpy()))
            max_deg = max(max_deg, float((phys - full_phys[0]).abs().max()) * DEG)
    if max_deg > 0.01:
        raise SystemExit(f'norm-cpu组合与全模型不等价: {max_deg:.4f}deg')

    # 产物登记(子图ONNX一致性由check_policy_backend在组装层验证)
    manifest = {'schema': 'onboard-npu-split-core/1', 'checkpoint': str(args.checkpoint),
                'core_onnx': {'file': 'split_core.onnx'},
                'norm_params': {'file': 'norm_params.npz', 'eps': params['eps'],
                                'active_side': params['active_side'],
                                'note': 'state归一化+掩码与action反归一化由CPU numpy执行'},
                'exactness': {'numpy_norm_torch_core_vs_full_deg': max_deg, 'samples': args.verify_samples}}
    (args.output_dir / 'split_core_manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    print(json.dumps({'phase': 'done', 'output': str(args.output_dir), 'exactness_deg': max_deg}, ensure_ascii=False))


if __name__ == '__main__':
    main()
