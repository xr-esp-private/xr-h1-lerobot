"""Real pretrained SmolVLA fine-tuning and offline inference, in the ML venv."""
import gc
import hashlib
import json
import os
import shutil
import time
from pathlib import Path

import numpy as np
import torch
from ml_runtime import select_device,configure,precision,synchronize,memory,place

BASE_REPO = "lerobot/smolvla_base"
BASE_REVISION = "5e8d12a6e2975b0e5e5fce7c8caf47c371d257b6"
VLM_REPO = "HuggingFaceTB/SmolVLM2-500M-Video-Instruct"
VLM_REVISION = "7b375e1b73b11138ff12fe22c8f2822d8fe03467"
ROOT = Path(__file__).resolve().parents[1]


def write(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2))


def assets():
    """Only published, pinned weights; a download failure must fail the job."""
    from huggingface_hub import snapshot_download
    cache = ROOT / "var/hf-cache/hub"
    prepared = ROOT / "var/smolvla-base.json"
    base = Path(json.loads(prepared.read_text())["path"]) if prepared.exists() else Path(snapshot_download(BASE_REPO, revision=BASE_REVISION, cache_dir=cache,
        allow_patterns=["config.json", "model.safetensors"], local_files_only=True))
    prepared_vlm = ROOT / "var/smolvla-vlm.json"
    vlm = Path(json.loads(prepared_vlm.read_text())["path"]) if prepared_vlm.exists() else Path(snapshot_download(VLM_REPO, revision=VLM_REVISION, cache_dir=cache,
        allow_patterns=["*.json", "*.txt"], local_files_only=True))
    if not (base / "model.safetensors").exists() or not (vlm / "tokenizer.json").exists():
        raise RuntimeError("官方 SmolVLA 权重未准备完成；先运行 tools/prepare_vla.py")
    return base, vlm


def sample(root):
    from lerobot.datasets.lerobot_dataset import LeRobotDataset
    names = [f"synthetic_{i}" for i in range(14)]
    ds = LeRobotDataset.create(repo_id="local/xr_vla_smoke", root=root, fps=5,
        robot_type="synthetic-vla-smoke", use_videos=False, features={
            "observation.state": {"dtype": "float32", "shape": (14,), "names": names},
            "observation.images.left": {"dtype": "image", "shape": (64, 64, 3), "names": ["height", "width", "channels"]},
            "action": {"dtype": "float32", "shape": (14,), "names": names}})
    for ep in range(4):
        direction = 1 if ep % 2 == 0 else -1
        task = "Move the synthetic joints forward" if direction == 1 else "Move the synthetic joints backward"
        for i in range(12):
            state = (np.sin(np.arange(14) * .2 + i * .05 + ep * .03) * .15).astype(np.float32)
            image = np.zeros((64, 64, 3), np.uint8)
            image[16:48, 10+i:20+i, ep % 2] = 200
            ds.add_frame({"observation.state": state, "observation.images.left": image,
                "action": state + direction * .03, "task": task})
        ds.save_episode()
    ds.finalize()
    print(json.dumps({"samples": 48, "tasks": 2, "provenance": "synthetic VLA pipeline acceptance only"}), flush=True)


def train(root, output, steps, batch_size, device=None):
    device=select_device(device);configure(device)
    print(json.dumps({"phase": "loading", "message": "正在加载 SmolVLA 权重与训练数据"}, ensure_ascii=False), flush=True)
    from lerobot.configs import FeatureType, PolicyFeature
    from lerobot.datasets.lerobot_dataset import LeRobotDataset
    from lerobot.policies.smolvla.configuration_smolvla import SmolVLAConfig
    from lerobot.policies.smolvla.modeling_smolvla import SmolVLAPolicy
    from lerobot.policies.smolvla.processor_smolvla import make_smolvla_pre_post_processors
    from torch.utils.data import DataLoader
    torch.manual_seed(42)
    base, vlm = assets()
    output.mkdir(parents=True, exist_ok=False)
    from lerobot.configs import PreTrainedConfig
    cfg = PreTrainedConfig.from_pretrained(base)
    cfg.device, cfg.push_to_hub = device, False
    # The complete published VLM weights are already inside smolvla_base.
    # Load its architecture/tokenizer locally instead of downloading a second VLM.
    cfg.load_vlm_weights = False
    cfg.vlm_model_name = str(vlm)
    cfg.chunk_size = cfg.n_action_steps = 4
    all_data = LeRobotDataset("local/xr_vla_smoke", root=root, video_backend="pyav")
    features = all_data.features
    cfg.input_features = {k: PolicyFeature(type=FeatureType.STATE if k == "observation.state" else FeatureType.VISUAL,
        shape=tuple(v["shape"]) if k == "observation.state" else (v["shape"][2], v["shape"][0], v["shape"][1]))
        for k, v in features.items() if k == "observation.state" or k.startswith("observation.images.")}
    cfg.output_features = {"action": PolicyFeature(type=FeatureType.ACTION, shape=tuple(features["action"]["shape"]))}
    if cfg.output_features["action"].shape[0] > cfg.max_action_dim or cfg.input_features["observation.state"].shape[0] > cfg.max_state_dim:
        raise ValueError("动作/状态维度超过基础模型 32 维上限")
    episodes = list(range(all_data.meta.total_episodes))
    if len(episodes) < 2:
        raise ValueError("至少需要两集，按 episode 分离训练与评估")
    delta = {"action": [i / all_data.fps for i in range(cfg.chunk_size)]}
    ds = LeRobotDataset("local/xr_vla_smoke", root=root, episodes=episodes[:-1], delta_timestamps=delta, video_backend="pyav")
    evaluation = LeRobotDataset("local/xr_vla_smoke", root=root, episodes=episodes[-1:], delta_timestamps=delta, video_backend="pyav")
    # Compute normalization from training episodes only, without held-out data.
    stats = dict(ds.meta.stats)
    for key in ("observation.state", "action"):
        values = torch.stack([ds[i][key][0] if ds[i][key].ndim > 1 else ds[i][key] for i in range(len(ds))])
        stats[key] = {"mean": values.mean(0), "std": values.std(0, unbiased=False).clamp_min(1e-6),
            "min": values.amin(0), "max": values.amax(0)}
    pre, post = make_smolvla_pre_post_processors(cfg, stats)
    policy = place(SmolVLAPolicy.from_pretrained(base, config=cfg, strict=True),device).train()
    params = [p for p in policy.parameters() if p.requires_grad]
    probe = policy.model.action_out_proj.weight
    before = probe.detach().float().cpu().clone()
    optimizer = torch.optim.AdamW(params, lr=1e-4, weight_decay=1e-10)
    loader = DataLoader(ds, batch_size=batch_size, shuffle=True, num_workers=0)
    iterator = iter(loader)
    metrics = []
    if device=="cuda":torch.cuda.reset_peak_memory_stats()
    print(json.dumps({"phase": "training", "steps": steps, "batch_size": batch_size, "device":device,"threads":torch.get_num_threads(),"precision":"float32" if device=="cpu" else "cuda autocast bf16"}), flush=True)
    for step in range(steps):
        synchronize(device);step_started=time.perf_counter()
        try:
            raw = next(iterator)
        except StopIteration:
            iterator = iter(loader)
            raw = next(iterator)
        batch = pre(raw)
        optimizer.zero_grad(set_to_none=True)
        with precision(device):
            loss, _ = policy(batch)
        if not torch.isfinite(loss):
            raise RuntimeError("SmolVLA loss 非有限值")
        loss.backward()
        if any(p.grad is not None and not torch.isfinite(p.grad).all() for p in params):
            raise RuntimeError("SmolVLA 梯度非有限值")
        norm = torch.nn.utils.clip_grad_norm_(params, 10)
        optimizer.step()
        synchronize(device)
        item = {"step": step+1, "loss": loss.item(), "grad_norm": norm.item(),
            "step_s":time.perf_counter()-step_started,"device":device,**memory(device)}
        metrics.append(item)
        print(json.dumps(item), flush=True)
    difference = (probe.detach().float().cpu() - before).abs().max().item()
    if not difference > 0:
        raise RuntimeError("权重未发生更新")
    print(json.dumps({"phase": "validating", "message": "正在评估与保存 checkpoint"}, ensure_ascii=False), flush=True)
    policy.eval()
    with torch.no_grad(), precision(device):
        eval_loss, _ = policy(pre(next(iter(DataLoader(evaluation, batch_size=1)))))
    if not torch.isfinite(eval_loss):
        raise RuntimeError("评估 loss 非有限值")
    target = output / "policy"
    target.mkdir()
    shutil.copytree(vlm, target / "vlm-assets", symlinks=False, ignore=shutil.ignore_patterns("model.safetensors"))
    # Saved config refers to the public identifier. Runtime rewrites it to the
    # bundled assets, allowing a moved model to load with the network disabled.
    cfg.vlm_model_name = VLM_REPO
    policy.save_pretrained(target)
    pre.steps[3].tokenizer_name = VLM_REPO
    pre.save_pretrained(target)
    post.save_pretrained(target)
    write(output / "metrics.json", metrics)
    write(output / "evaluation.json", {"train_episodes": episodes[:-1], "evaluation_episodes": episodes[-1:],
        "loss": eval_loss.item(), "purpose": "pipeline validation; no H1 task success claim"})
    write(output / "weight-update.json", {"parameter": "model.action_out_proj.weight", "max_abs_change": difference,
        "trainable_parameters": sum(p.numel() for p in params),"device":device,"threads":torch.get_num_threads(),
        "freeze_vision_encoder":cfg.freeze_vision_encoder,"train_expert_only":cfg.train_expert_only})
    write(output / "normalization.json", {"space": "dataset native units after postprocessor", "mapping": "MEAN_STD",
        "statistics_source": "training episodes only"})
    write(output / "source.json", {"base_repo": BASE_REPO, "base_revision": BASE_REVISION,
        "vlm_repo": VLM_REPO, "vlm_revision": VLM_REVISION,
        "base_weights_sha256": sha256(base / "model.safetensors"), "fully_offline_reload": True})
    # A separate process verifies offline reload, rather than retaining the
    # original in-memory network and accidentally testing it twice.
    del optimizer, policy, params, probe, batch, loss
    gc.collect()
    if device=="cuda":torch.cuda.empty_cache()
    import subprocess, sys
    subprocess.run([sys.executable, str(Path(__file__).resolve()), "infer", str(target), str(root),
        str(output / "reload.json"), "Move the synthetic joints forward"], check=True,
        env={**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "XR_ML_DEVICE":device})


def sha256(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024*1024), b""):
            result.update(block)
    return result.hexdigest()


def load(path, device=None):
    device=select_device(device);configure(device)
    from lerobot.policies.smolvla.configuration_smolvla import SmolVLAConfig
    from lerobot.policies.smolvla.modeling_smolvla import SmolVLAPolicy
    from lerobot.processor import PolicyProcessorPipeline, policy_action_to_transition, transition_to_policy_action
    from lerobot.configs import PreTrainedConfig
    cfg = PreTrainedConfig.from_pretrained(path)
    cfg.vlm_model_name, cfg.load_vlm_weights, cfg.device = str(path / "vlm-assets"), False, device
    policy = place(SmolVLAPolicy.from_pretrained(path, config=cfg, strict=True),device).eval()
    pre = PolicyProcessorPipeline.from_pretrained(path, config_filename="policy_preprocessor.json",
        overrides={"tokenizer_processor": {"tokenizer_name": str(path / "vlm-assets")}, "device_processor": {"device": device}})
    post = PolicyProcessorPipeline.from_pretrained(path, config_filename="policy_postprocessor.json",
        to_transition=policy_action_to_transition, to_output=transition_to_policy_action)
    return policy, pre, post


def infer(path, dataset, output, task):
    from lerobot.datasets.lerobot_dataset import LeRobotDataset
    began = time.perf_counter()
    policy, pre, post = load(path)
    load_s = time.perf_counter() - began
    ds = LeRobotDataset("local/xr_vla_smoke", root=dataset, video_backend="pyav")
    row = ds[len(ds)-1]
    raw = {k: v for k, v in row.items() if k.startswith("observation.")}
    raw["task"] = task
    return predict(policy, pre, post, raw, output, {"load_s": load_s, "source": "held-out offline dataset"})


def predict(policy, pre, post, raw, output, metadata=None):
    policy.reset()
    batch = pre(raw)
    noise = torch.randn(1, policy.config.chunk_size, policy.config.max_action_dim,
        device=policy.config.device, generator=torch.Generator(device=policy.config.device).manual_seed(42))
    synchronize(policy.config.device)
    began = time.perf_counter()
    with torch.inference_mode(), precision(policy.config.device):
        normalized = policy.predict_action_chunk(batch, noise=noise)
    synchronize(policy.config.device)
    latency = time.perf_counter()-began
    actions = torch.stack([post(normalized[:,i,:]) for i in range(normalized.shape[1])], dim=1)
    if not torch.isfinite(actions).all():
        raise RuntimeError("推理动作非有限值")
    # Same image/state/noise, different language: prove that text reaches the
    # policy without claiming instruction following accuracy on a smoke run.
    alternate = {**raw, "task": "Move the synthetic joints backward" if raw["task"] != "Move the synthetic joints backward" else "Move the synthetic joints forward"}
    with torch.inference_mode(), precision(policy.config.device):
        other = policy.predict_action_chunk(pre(alternate), noise=noise.clone())
    result = {"ok": True, "policy": "smolvla", "shape": list(actions.shape), "task": raw["task"],
        "actions": actions.float().tolist(), "latency_s": latency, "device":policy.config.device, **memory(policy.config.device),
        "language_counterfactual_max_abs_difference": (normalized-other).abs().max().item(),
        "actions_postprocessed": True, "execution_authorized": False, "torch": torch.__version__, "lerobot_revision": __import__("importlib.metadata",fromlist=["version"]).version("lerobot"), "lerobot_version": __import__("importlib.metadata",fromlist=["version"]).version("lerobot"), **(metadata or {})}
    write(output, result)
    print(json.dumps(result), flush=True)
    return result


if __name__ == "__main__":
    import sys
    if sys.argv[1] == "sample":
        sample(Path(sys.argv[2]))
    elif sys.argv[1] == "train":
        train(Path(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5]))
    elif sys.argv[1] == "infer":
        infer(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]), sys.argv[5])
