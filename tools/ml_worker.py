"""Runs exclusively in the ML venv; platform and ROS never import torch."""
import json
import sys
import os
import tempfile
import time
from ml_runtime import select_device,configure,synchronize,memory,place
from pathlib import Path

import numpy as np
import torch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from xr_lerobot.policy_schema import dimension


def sample(root):
    from lerobot.datasets.lerobot_dataset import LeRobotDataset
    dataset = LeRobotDataset.create(repo_id="local/xr_smoke", root=root, fps=5, robot_type="synthetic-smoke", use_videos=False,
        features={"observation.state": {"dtype": "float32", "shape": (14,), "names": [f"synthetic_{i}" for i in range(14)]},
            "observation.images.left": {"dtype": "image", "shape": (64, 64, 3), "names": ["height", "width", "channels"]},
            "action": {"dtype": "float32", "shape": (14,), "names": [f"synthetic_{i}" for i in range(14)]}})
    for ep in range(3):
        for index in range(16):
            state = np.sin(np.arange(14, dtype=np.float32) * .1 + (index + ep) * .05).astype(np.float32)
            image = np.zeros((64, 64, 3), dtype=np.uint8)
            image[:, (index * 3) % 50:(index * 3) % 50 + 10, ep] = 200
            dataset.add_frame({"observation.state": state, "observation.images.left": image, "action": state * .8, "task": "synthetic reach"})
        dataset.save_episode()
    dataset.finalize()
    print(json.dumps({"samples": 48, "provenance": "synthetic acceptance only"}), flush=True)


def train(root, output, preset, steps, batch_size):
    print(json.dumps({"phase": "loading", "message": "正在准备训练环境与数据", "preset": preset}, ensure_ascii=False), flush=True)
    if preset == "smolvla":
        from smolvla_worker import train as train_smolvla
        train_smolvla(root, output, steps, batch_size)
        return
    device=select_device();configure(device)
    from lerobot.datasets.lerobot_dataset import LeRobotDataset
    from lerobot.configs import FeatureType, NormalizationMode, PolicyFeature
    from lerobot.policies.act.configuration_act import ACTConfig
    from lerobot.policies.act.modeling_act import ACTPolicy
    from lerobot.policies.act.processor_act import make_act_pre_post_processors
    from torch.utils.data import DataLoader
    from safetensors.torch import save_file
    torch.manual_seed(42)
    # 2026-11-02 用户定稿:对齐标准LeRobot工作流——训练写TensorBoard事件文件,
    # tensorboard --logdir var/jobs 即可看曲线/多轮对比;未装tensorboard时静默跳过
    tb=None
    try:
        from torch.utils.tensorboard import SummaryWriter
        tb=SummaryWriter(log_dir=str(Path(output)/'tb'))
    except Exception:
        tb=None
    all_data=LeRobotDataset("local/xr_smoke",root=root,video_backend="pyav")
    episodes=list(range(all_data.meta.total_episodes))
    if len(episodes)<2:raise ValueError("至少需要两集，按episode分离评估")
    delta={"action":[i/all_data.fps for i in range(4)]}
    ds = LeRobotDataset("local/xr_smoke", root=root, episodes=episodes[:-1], delta_timestamps=delta, video_backend="pyav")
    evaluation = LeRobotDataset("local/xr_smoke", root=root, episodes=episodes[-1:], delta_timestamps=delta, video_backend="pyav")
    stats = ds.meta.stats
    action_dim=dimension(ds.features['action'])
    if tuple(ds.features['observation.state']['shape'])!=(action_dim,):raise ValueError('状态/动作维度不一致')
    if action_dim==16 and ds.features['observation.state'].get('names')!=ds.features['action'].get('names'):raise ValueError('状态/动作名称不一致')
    cfg = ACTConfig(device=device, chunk_size=4, n_action_steps=4, dim_model=32 if preset == "act-smoke" else 128, n_heads=4,
        dim_feedforward=128, n_encoder_layers=1, n_decoder_layers=1, use_vae=False, pretrained_backbone_weights=None,
        input_features={k:PolicyFeature(type=FeatureType.STATE if k=="observation.state" else FeatureType.VISUAL,
            shape=tuple(v["shape"]) if k=="observation.state" else (v["shape"][2],v["shape"][0],v["shape"][1]))
            for k,v in ds.features.items() if k=="observation.state" or k.startswith("observation.images.")},
        output_features={"action": PolicyFeature(type=FeatureType.ACTION, shape=(action_dim,))},
        normalization_mapping={"VISUAL": NormalizationMode.IDENTITY, "STATE": NormalizationMode.IDENTITY, "ACTION": NormalizationMode.IDENTITY}, push_to_hub=False)
    if tuple(ds.features["action"]["shape"])!=(action_dim,):raise ValueError('ACT动作schema错误')
    policy = place(ACTPolicy(cfg),device).train()
    probe=policy.model.action_head.weight
    before=probe.detach().float().cpu().clone()
    opt = torch.optim.AdamW(policy.parameters(), lr=1e-4)
    # 2026-11-02 用户定稿:数据加载开4进程并行解码——此前num_workers=0串行解码
    # 三路1600×1200 PNG,GPU利用率仅0-8%(实测),单步1.2s大头在等CPU解码
    loader = DataLoader(ds, batch_size=batch_size, shuffle=True, num_workers=4, persistent_workers=True, pin_memory=True)
    iterator = iter(loader)
    output.mkdir(parents=True)
    metrics = []
    print(json.dumps({"phase": "training", "steps": steps, "batch_size": batch_size, "device":device,"threads":torch.get_num_threads()}), flush=True)
    for step in range(steps):
        synchronize(device);began=time.perf_counter()
        try:
            batch = next(iterator)
        except StopIteration:
            iterator = iter(loader)
            batch = next(iterator)
        batch = {k: v.to(device) if isinstance(v, torch.Tensor) else v for k, v in batch.items()}
        opt.zero_grad(set_to_none=True)
        loss, detail = policy(batch)
        if not torch.isfinite(loss):
            raise RuntimeError("non-finite loss")
        loss.backward()
        if any(x.grad is not None and not torch.isfinite(x.grad).all() for x in policy.parameters()):
            raise RuntimeError("non-finite gradients")
        torch.nn.utils.clip_grad_norm_(policy.parameters(), 1)
        opt.step()
        synchronize(device)
        item = {"step": step + 1, "loss": loss.item(), "step_s":time.perf_counter()-began,"device":device,**memory(device)}
        metrics.append(item)
        if tb is not None: tb.add_scalar("train/loss", item["loss"], step + 1)
        print(json.dumps(item), flush=True)
        # Keep the last complete weights when cancellation interrupts a new save.
        target = output / "policy"
        target.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=output, prefix=".checkpoint-") as staging:
            policy.save_pretrained(Path(staging))
            for file in Path(staging).iterdir():
                if file.is_file():
                    os.replace(file, target / file.name)
    difference=(probe.detach().float().cpu()-before).abs().max().item()
    if difference<=0:raise RuntimeError("ACT权重未发生更新")
    (output/"weight-update.json").write_text(json.dumps({"parameter":"model.action_head.weight","max_abs_change":difference,"device":device}))
    pre, post = make_act_pre_post_processors(cfg, stats)
    pre.save_pretrained(output / "policy")
    post.save_pretrained(output / "policy")
    (output / "metrics.json").write_text(json.dumps(metrics, indent=2))
    (output / "normalization.json").write_text(json.dumps({"mapping": "IDENTITY", "state_dim":action_dim, "action_dim":action_dim, "seed": 42}))
    print(json.dumps({"phase": "validating", "message": "正在评估与保存 checkpoint"}, ensure_ascii=False), flush=True)
    policy.eval()
    eval_losses = []
    with torch.no_grad():
        for eval_batch in DataLoader(evaluation, batch_size=batch_size, num_workers=2):
            eval_batch = {k: v.to(device) if isinstance(v, torch.Tensor) else v for k, v in eval_batch.items()}
            eval_loss, _ = policy(eval_batch)
            if not torch.isfinite(eval_loss):
                raise RuntimeError("non-finite evaluation loss")
            eval_losses.append(eval_loss.item())
    if tb is not None:
        tb.add_scalar("eval/loss", float(np.mean(eval_losses)), steps)
        tb.close()
    print(json.dumps({"phase": "evaluated", "eval_loss": float(np.mean(eval_losses)), "held_out_episodes": len(episodes[-1:])}, ensure_ascii=False), flush=True)
    (output / "evaluation.json").write_text(json.dumps({"train_episodes": episodes[:-1], "evaluation_episodes": episodes[-1:], "loss": float(np.mean(eval_losses)), "purpose": "offline held-out episode evaluation; real task success requires hardware test"}))
    reloaded = place(ACTPolicy.from_pretrained(output / "policy",config=cfg),device)
    result = reloaded.select_action({k:v for k,v in batch.items() if k.startswith("observation.")})
    if not torch.isfinite(result).all():
        raise RuntimeError("checkpoint reload failed")
    (output / "reload.json").write_text(json.dumps({"ok": True, "shape": list(result.shape), "torch": torch.__version__, "device":device,"gpu": torch.cuda.get_device_name(0) if device=="cuda" else None}))
    print("checkpoint reload OK", flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "sample":
        sample(Path(sys.argv[2]))
    elif sys.argv[1] == "train":
        train(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], int(sys.argv[5]), int(sys.argv[6]))
