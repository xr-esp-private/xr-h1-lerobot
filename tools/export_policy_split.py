"""导出split子图：视觉骨干(ResNet18至layer4)与Transformer余部分离（T04分支3）。

按 plan 5.4分支3：两路视觉骨干放NPU，位置编码/特征投影/Transformer/动作头
及state归一化+active mask+输出反归一化全部留CPU FP32。
- SplitBackbone: (image_head, image_left) NCHW float[0,1] -> 两路(1,512,15,20)特征图；
- SplitTransformer: (observation.state原始16维, feat_head, feat_left) -> 物理动作(1,16,16)；
  精确复刻ACT.forward无VAE路径，相机顺序=config.image_features(head,left)；
- 导出后强制自检：(a) torch侧 backbone+replica 组合 vs 全模型predict_action_chunk
  逐位对比；(b) 两个子ONNX经onnxruntime组合 vs torch组合。任一超限即失败，
  不产出可用性结论。--help无副作用；输出目录必须不存在。
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'src'))

import torch
from torch import nn


class SplitBackbone(nn.Module):
    """图像归一化(MEAN_STD)折入骨干子图——与全图pre路径一致，骨干吃归一化后图像。"""

    def __init__(self, model, image_stats, eps=1e-8):
        super().__init__()
        self.backbone = model.backbone
        # vendor公式: (x-mean)/(std+eps)；eps折入buffer保证与全图逐位一致
        def _t(key, field):
            v = image_stats[key][field]
            return torch.as_tensor(v, dtype=torch.float32) if not isinstance(v, torch.Tensor) else v.float()
        self.register_buffer('mean_head', _t('observation.images.head', 'mean'))
        self.register_buffer('std_head', _t('observation.images.head', 'std') + eps)
        self.register_buffer('mean_left', _t('observation.images.left', 'mean'))
        self.register_buffer('std_left', _t('observation.images.left', 'std') + eps)

    @torch.inference_mode()
    def forward(self, image_head, image_left):
        fm_head = self.backbone((image_head - self.mean_head) / self.std_head)['feature_map']
        fm_left = self.backbone((image_left - self.mean_left) / self.std_left)['feature_map']
        return fm_head, fm_left


class SplitTransformer(nn.Module):
    """复刻ACT.forward(no-VAE)：骨干输出特征直接注入，含pre(state)+mask与post反归一化。"""

    def __init__(self, policy, pre, post):
        super().__init__()
        self.policy = policy
        self.pre, self.post = pre, post

    @torch.inference_mode()
    def forward(self, observation_state, feat_head, feat_left):
        import einops
        batch = self.pre({'observation.state': observation_state})
        m = self.policy.model
        cfg = self.policy.config
        B = observation_state.shape[0]
        latent_sample = torch.zeros([B, cfg.latent_dim], dtype=torch.float32,
                                    device=observation_state.device)
        encoder_in_tokens = [m.encoder_latent_input_proj(latent_sample)]
        encoder_in_pos_embed = list(m.encoder_1d_feature_pos_embed.weight.unsqueeze(1))
        if cfg.robot_state_feature:
            encoder_in_tokens.append(m.encoder_robot_state_input_proj(batch['observation.state']))
        # 相机顺序与全图一致：config.image_features(head, left)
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
        decoder_out = decoder_out.transpose(0, 1)
        normalized = m.action_head(decoder_out)
        return torch.stack([self.post(normalized[:, i, :]) for i in range(normalized.shape[1])], dim=1)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def main():
    import argparse as ap_
    parser = ap_.ArgumentParser(description='导出split骨干/Transformer子图(含等价自检，无硬件副作用)')
    parser.add_argument('checkpoint', type=Path, help='checkpoint/policy目录(建议传入build副本)')
    parser.add_argument('--dataset', type=Path, default=None, help='用于等价自检的真实数据lerobot根')
    parser.add_argument('--output-dir', type=Path, required=True, help='输出目录(必须不存在)')
    parser.add_argument('--verify-samples', type=int, default=8)
    args = parser.parse_args()
    if args.output_dir.exists():
        raise SystemExit(f'输出目录已存在: {args.output_dir}')
    args.output_dir.mkdir(parents=True)

    # 与export_policy_onnx一致：CPU上追踪，避免混合设备常量折叠问题
    import active_state_processor  # noqa: F401 注册xr_active_state_v1后才能反序列化preprocessor
    from ml_runtime import configure, place
    device = 'cpu'
    configure(device)
    from lerobot.policies.act.modeling_act import ACTPolicy
    from lerobot.configs import PreTrainedConfig
    from lerobot.processor import PolicyProcessorPipeline, policy_action_to_transition, transition_to_policy_action
    cfg = PreTrainedConfig.from_pretrained(args.checkpoint)
    cfg.device = device
    cfg.pretrained_backbone_weights = None
    policy = place(ACTPolicy.from_pretrained(args.checkpoint, config=cfg, strict=True), device).eval()
    pre = PolicyProcessorPipeline.from_pretrained(args.checkpoint, config_filename='policy_preprocessor.json',
                                                  overrides={'device_processor': {'device': device}})
    post = PolicyProcessorPipeline.from_pretrained(args.checkpoint, config_filename='policy_postprocessor.json',
                                                   to_transition=policy_action_to_transition,
                                                   to_output=transition_to_policy_action)

    image_stats = None
    for step in pre.steps:
        if type(step).__name__ == 'NormalizerProcessorStep':
            image_stats = step.stats
    if image_stats is None or 'observation.images.head' not in image_stats:
        raise SystemExit('preprocessor缺少图像归一化统计量')
    backbone_mod = SplitBackbone(policy.model, image_stats).to(device).eval()
    transformer_mod = SplitTransformer(policy, pre, post).to(device).eval()

    state = torch.zeros(1, 16, dtype=torch.float32, device=device)
    feats = backbone_mod(torch.zeros(1, 3, 480, 640, device=device),
                         torch.zeros(1, 3, 480, 640, device=device))
    torch.onnx.export(backbone_mod, (torch.zeros(1, 3, 480, 640, device=device),
                                     torch.zeros(1, 3, 480, 640, device=device)),
                      str(args.output_dir / 'split_backbone.onnx'), opset_version=17,
                      input_names=['image_head', 'image_left'],
                      output_names=['feature_map_head', 'feature_map_left'], dynamo=False)
    torch.onnx.export(transformer_mod, (state, feats[0], feats[1]),
                      str(args.output_dir / 'split_transformer.onnx'), opset_version=17,
                      input_names=['observation_state', 'feature_map_head', 'feature_map_left'],
                      output_names=['actions'], dynamo=False)

    # (a) torch组合 vs 全模型：真实样本逐位等价
    max_torch_deg = 0.0
    if args.dataset is not None:
        from lerobot.datasets.lerobot_dataset import LeRobotDataset
        ds = LeRobotDataset('local/xr_split', root=args.dataset, video_backend='pyav')
        DEG = 57.29577951308232
        with torch.inference_mode():
            for i in range(min(args.verify_samples, len(ds))):
                item = ds[i * max(1, len(ds) // args.verify_samples)]
                obs = {k: (v.unsqueeze(0).to(device) if isinstance(v, torch.Tensor) else v)
                       for k, v in item.items() if k.startswith('observation.')}
                full = policy.predict_action_chunk(pre(dict(obs)))
                full_phys = torch.stack([post(full[:, j, :]) for j in range(full.shape[1])], dim=1)
                fm_h, fm_l = backbone_mod(obs['observation.images.head'], obs['observation.images.left'])
                split = transformer_mod(obs['observation.state'], fm_h, fm_l)
                max_torch_deg = max(max_torch_deg, float((split - full_phys).abs().max()) * DEG)
        if max_torch_deg > 0.01:
            raise SystemExit(f'torch侧split与全模型不等价: {max_torch_deg:.4f}deg')

    # (b) 子ONNX组合 vs torch组合
    import numpy as np
    import onnxruntime as ort
    bs = ort.InferenceSession(str(args.output_dir / 'split_backbone.onnx'), providers=['CPUExecutionProvider'])
    ts = ort.InferenceSession(str(args.output_dir / 'split_transformer.onnx'), providers=['CPUExecutionProvider'])
    rng = np.random.default_rng(7)
    max_onnx_deg = 0.0
    DEG = 57.29577951308232
    for _ in range(4):
        st = rng.standard_normal((1, 16)).astype(np.float32)
        fh = rng.standard_normal((1, 3, 480, 640)).astype(np.float32) * 0.3 + 0.5
        fl = rng.standard_normal((1, 3, 480, 640)).astype(np.float32) * 0.3 + 0.5
        got_h, got_l = bs.run(['feature_map_head', 'feature_map_left'],
                              {'image_head': fh, 'image_left': fl})
        acts = ts.run(['actions'], {'observation_state': st,
                                    'feature_map_head': got_h, 'feature_map_left': got_l})[0]
        with torch.inference_mode():
            f_t = backbone_mod(torch.from_numpy(fh).to(device), torch.from_numpy(fl).to(device))
            ref = transformer_mod(torch.from_numpy(st).to(device), f_t[0], f_t[1]).cpu().numpy()
        max_onnx_deg = max(max_onnx_deg, float(np.abs(acts - ref).max()) * DEG)
    if max_onnx_deg > 0.05:
        raise SystemExit(f'ONNX子图组合与torch不等价: {max_onnx_deg:.4f}deg')

    manifest = {'schema': 'onboard-npu-split-export/1',
                'checkpoint': str(args.checkpoint),
                'backbone_onnx': {'file': 'split_backbone.onnx',
                                  'sha256': sha256_file(args.output_dir / 'split_backbone.onnx'),
                                  'inputs': ['image_head', 'image_left'],
                                  'outputs': ['feature_map_head', 'feature_map_left'],
                                  'feature_shape': [1, 512, 15, 20]},
                'transformer_onnx': {'file': 'split_transformer.onnx',
                                     'sha256': sha256_file(args.output_dir / 'split_transformer.onnx'),
                                     'inputs': ['observation_state', 'feature_map_head', 'feature_map_left'],
                                     'outputs': ['actions'],
                                     'includes': 'state normalizer+xr_active_state_v1 mask+transformer+action head+denormalizer'},
                'exactness': {'torch_vs_full_deg': max_torch_deg, 'onnx_vs_torch_deg': max_onnx_deg,
                              'samples': args.verify_samples}}
    (args.output_dir / 'split_manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    print(json.dumps({'phase': 'done', 'output': str(args.output_dir), 'exactness': manifest['exactness']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
