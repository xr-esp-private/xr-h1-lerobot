"""Runs exclusively in the ML venv; platform and ROS never import torch."""
import json
import importlib.metadata as metadata
import sys
import os
import math
import tempfile
import time
from ml_runtime import select_device,configure,synchronize,memory,place
from act_workflow import split_episodes,training_stats,profile,evaluate,validation_probe,configure_training_dropout,initial_motion_indices
from pathlib import Path

import numpy as np
import torch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from xr_lerobot.policy_schema import dimension


def sample(root):
    from dataset_stats import enable_safe_statistics
    enable_safe_statistics()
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


def train(root, output, preset, steps, batch_size, evaluation_samples=0, resume_policy=None, source_steps=0):
    print(json.dumps({"phase": "loading", "message": "正在准备训练环境与数据", "preset": preset}, ensure_ascii=False), flush=True)
    if preset == "smolvla":
        if resume_policy is not None:raise ValueError('此入口暂不支持 SmolVLA 续训')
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
    split=split_episodes(root,all_data.meta.total_episodes)
    options=profile(preset)
    if resume_policy is not None:
        from lerobot.configs import PreTrainedConfig
        source_cfg=PreTrainedConfig.from_pretrained(resume_policy)
        options['chunk_size']=source_cfg.chunk_size
        options['n_action_steps']=source_cfg.n_action_steps
    if 'normalization_mapping' in options:
        options['normalization_mapping']={k:NormalizationMode(v) for k,v in options['normalization_mapping'].items()}
    delta={"action":[i/all_data.fps for i in range(options['chunk_size'])]}
    ds = LeRobotDataset("local/xr_smoke", root=root, episodes=split['train_episodes'], delta_timestamps=delta, video_backend="pyav")
    evaluation = LeRobotDataset("local/xr_smoke", root=root, episodes=split['evaluation_episodes'], delta_timestamps=delta, video_backend="pyav")
    stats = training_stats(root,split['train_episodes'])
    action_dim=dimension(ds.features['action'])
    if tuple(ds.features['observation.state']['shape'])!=(action_dim,):raise ValueError('状态/动作维度不一致')
    if action_dim==16 and ds.features['observation.state'].get('names')!=ds.features['action'].get('names'):raise ValueError('状态/动作名称不一致')
    cfg = ACTConfig(device=device, **options,
        input_features={k:PolicyFeature(type=FeatureType.STATE if k=="observation.state" else FeatureType.VISUAL,
            shape=tuple(v["shape"]) if k=="observation.state" else (v["shape"][2],v["shape"][0],v["shape"][1]))
            for k,v in ds.features.items() if k=="observation.state" or k.startswith("observation.images.")},
        output_features={"action": PolicyFeature(type=FeatureType.ACTION, shape=(action_dim,))},
        push_to_hub=False)
    if tuple(ds.features["action"]["shape"])!=(action_dim,):raise ValueError('ACT动作schema错误')
    if resume_policy is not None:
        from live_policy_worker import load
        if json.loads((resume_policy.parent/'split.json').read_text()) != split:
            raise ValueError('续训训练/验证划分不一致')
        policy, pre, post = load(resume_policy)
        if (policy.config.input_features != cfg.input_features or policy.config.output_features != cfg.output_features
                or policy.config.chunk_size != cfg.chunk_size or policy.config.n_action_steps != cfg.n_action_steps):
            raise ValueError('续训模型与数据/预设不一致')
        cfg=policy.config
        policy.train()
        output.mkdir(parents=True,exist_ok=True)
        report={'mode':'weights_with_fresh_optimizer','source_policy':str(resume_policy),
                'source_steps':source_steps,'additional_steps':steps,'total_steps':source_steps+steps,
                'optimizer_restored':False}
        if 'dropout' in options:report.update(configure_training_dropout(policy,options['dropout']))
        (output/'continuation.json').write_text(json.dumps(report,indent=2))
        print(json.dumps({'phase':'continuation',**report},ensure_ascii=False),flush=True)
    else:
        policy = place(ACTPolicy(cfg),device).train()
        pre, post = make_act_pre_post_processors(cfg, stats)
    sampling=initial_motion_indices(root) if preset=='act' else None
    if preset=='act':
        from active_state_processor import select_active_state
        dataset_manifest=json.loads((root.parent/'manifest.json').read_text()) if (root.parent/'manifest.json').exists() else {}
        state_side=dataset_manifest.get('active_side','both')
        pre=select_active_state(pre,state_side)
        print(json.dumps({'phase':'state_features','active_side':state_side,
                          'inactive_state_masked':state_side in ('left','right')},ensure_ascii=False),flush=True)
    active_evaluation=None
    if sampling is not None:
        from torch.utils.data import Subset
        keep=set(sampling['global_indices'])
        def sampled(dataset):
            global_indices=dataset.hf_dataset.select_columns(['index']).to_dict()['index']
            positions=[i for i,index in enumerate(global_indices) if int(index) in keep]
            if not positions:raise ValueError('排除启动等待后训练/验证子集为空')
            subset=Subset(dataset,positions);subset.root=dataset.root
            return subset
        ds=sampled(ds);active_evaluation=sampled(evaluation)
        output.mkdir(parents=True,exist_ok=True)
        (output/'sampling.json').write_text(json.dumps(sampling,ensure_ascii=False,indent=2))
        print(json.dumps({'phase':'sampling','method':sampling['method'],'training_frames':len(ds),
                          'active_validation_frames':len(active_evaluation),'full_validation_frames':len(evaluation)},ensure_ascii=False),flush=True)
    probe=policy.model.action_head.weight
    before=probe.detach().float().cpu().clone()
    opt = torch.optim.AdamW(policy.get_optim_params(), lr=cfg.optimizer_lr, weight_decay=cfg.optimizer_weight_decay)
    # 2026-11-02 用户定稿:数据加载开4进程并行解码——此前num_workers=0串行解码
    # 三路1600×1200 PNG,GPU利用率仅0-8%(实测),单步1.2s大头在等CPU解码
    loader = DataLoader(ds, batch_size=batch_size, shuffle=True, num_workers=4, persistent_workers=True, pin_memory=True)
    iterator = iter(loader)
    # SummaryWriter已可能创建output(装了tensorboard时),exist_ok幂等
    output.mkdir(parents=True, exist_ok=True)
    (output/'split.json').write_text(json.dumps(split,indent=2))
    pre.save_pretrained(output / 'policy')
    post.save_pretrained(output / 'policy')
    metrics = []
    print(json.dumps({"phase": "training", "steps": steps, "batch_size": batch_size, "device":device,"threads":torch.get_num_threads()}), flush=True)
    for step in range(steps):
        synchronize(device);began=time.perf_counter()
        try:
            batch = next(iterator)
        except StopIteration:
            iterator = iter(loader)
            batch = next(iterator)
        batch = pre(batch)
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
        global_step=source_steps+step+1
        item = {"step": step + 1, "global_step":global_step, "loss": loss.item(), "step_s":time.perf_counter()-began,"device":device,**memory(device)}
        item.update(detail)
        metrics.append(item)
        if tb is not None:
            tb.add_scalar("train/loss", item["loss"], global_step)
            tb.add_scalar('train/l1_loss',detail['l1_loss'],global_step)
            if 'kld_loss' in detail:tb.add_scalar('train/kld_loss',detail['kld_loss'],global_step)
        print(json.dumps(item), flush=True)
        # Keep the last complete weights when cancellation interrupts a new save.
        if step==0 or (step+1)%100==0 or step+1==steps:
            target = output / "policy"
            target.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(dir=output, prefix=".checkpoint-") as staging:
                staging_path = Path(staging)
                policy.save_pretrained(staging_path)
                config_path = staging_path / "config.json"
                saved_config = json.loads(config_path.read_text())
                saved_config["type"] = policy.config.type
                config_path.write_text(json.dumps(saved_config, indent=2))
                for file in staging_path.iterdir():
                    if file.is_file():
                        os.replace(file, target / file.name)
        if (step+1)%1000==0:
            probe_result={'phase':'validation_probe','step':step+1,'global_step':global_step,
                          'held_out_source_count':len(split['evaluation_sources']),
                          **validation_probe(policy,pre,post,evaluation,batch_size)}
            with (output/'evaluation-probes.jsonl').open('a') as probes:
                probes.write(json.dumps(probe_result)+'\n')
            print(json.dumps(probe_result,ensure_ascii=False),flush=True)
            if tb is not None:
                tb.add_scalar('eval_sample64/action_l1',probe_result['loss'],global_step)
                for label in ('model','copy_state_baseline'):
                    value=probe_result[label]
                    tb.add_scalar('eval_sample64/'+label+'_joint_mae_deg',math.degrees(value['joint_mae_rad']),global_step)
                    if value['gripper_mae'] is not None:tb.add_scalar('eval_sample64/'+label+'_gripper_mae',value['gripper_mae'],global_step)
                tb.flush()
    difference=(probe.detach().float().cpu()-before).abs().max().item()
    if difference<=0:raise RuntimeError("ACT权重未发生更新")
    (output/"weight-update.json").write_text(json.dumps({"parameter":"model.action_head.weight","max_abs_change":difference,"device":device}))
    pre.save_pretrained(output / "policy")
    post.save_pretrained(output / "policy")
    (output / "metrics.json").write_text(json.dumps(metrics, indent=2))
    (output / "normalization.json").write_text(json.dumps({"mapping":{k:v.value for k,v in cfg.normalization_mapping.items()}, "state_dim":action_dim, "action_dim":action_dim, "seed": 42,'stats_scope':'training episodes only'}))
    print(json.dumps({"phase": "validating", "message": "正在评估与保存 checkpoint"}, ensure_ascii=False), flush=True)
    policy.eval()
    result=evaluate(policy,pre,post,evaluation,batch_size,max_samples=evaluation_samples)
    if tb is not None:
        tb.add_scalar("eval/loss", result['loss'], source_steps+steps)
        tb.add_scalar('eval/joint_mae_rad',result['model']['joint_mae_rad'],source_steps+steps)
        tb.add_scalar('eval/copy_state_joint_mae_rad',result['copy_state_baseline']['joint_mae_rad'],source_steps+steps)
        tb.close()
    print(json.dumps({"phase": "evaluated", **result}, ensure_ascii=False), flush=True)
    (output / "evaluation.json").write_text(json.dumps({**split,**result},indent=2))
    if active_evaluation is not None:
        active_result=evaluate(policy,pre,post,active_evaluation,batch_size,max_samples=evaluation_samples)
        (output/'evaluation-active.json').write_text(json.dumps({**split,**active_result},indent=2))
    from copy import deepcopy
    reload_cfg=deepcopy(cfg);reload_cfg.pretrained_backbone_weights=None
    reloaded = place(ACTPolicy.from_pretrained(output / "policy",config=reload_cfg,strict=True),device)
    result = reloaded.select_action({k:v for k,v in batch.items() if k.startswith("observation.")})
    if not torch.isfinite(result).all():
        raise RuntimeError("checkpoint reload failed")
    (output / "reload.json").write_text(json.dumps({"ok": True, "shape": list(result.shape), "lerobot_revision": metadata.version("lerobot"), "lerobot_version": metadata.version("lerobot"), "torchvision": metadata.version("torchvision"), "torch": torch.__version__, "device":device,"gpu": torch.cuda.get_device_name(0) if device=="cuda" else None}))
    print("checkpoint reload OK", flush=True)


def infer(path, root, output, task):
    from live_policy_worker import load
    from lerobot.datasets.lerobot_dataset import LeRobotDataset
    policy,pre,post=load(path)
    delta={'action':[i/float(json.loads((root/'meta/info.json').read_text())['fps']) for i in range(policy.config.chunk_size)]}
    dataset=LeRobotDataset('local/xr_smoke',root=root,delta_timestamps=delta,video_backend='pyav')
    result=evaluate(policy,pre,post,dataset,batch_size=1,max_samples=128)
    raw=dataset[0]
    raw['task']=task
    with torch.inference_mode():
        predicted=policy.predict_action_chunk(pre(raw))
        actions=torch.stack([post(predicted[:,i,:]) for i in range(predicted.shape[1])],dim=1)
    output.write_text(json.dumps({'ok':True,'actions_postprocessed':True,'actions':actions[0].float().tolist(),
        'execution':False,'evaluation_scope':'up to 128 evenly spaced observations from source dataset; includes training data',
        'diagnostics':result},ensure_ascii=False,indent=2))


if __name__ == "__main__":
    if sys.argv[1] == "sample":
        sample(Path(sys.argv[2]))
    elif sys.argv[1] == "train":
        train(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], int(sys.argv[5]), int(sys.argv[6]),
              resume_policy=Path(sys.argv[7]) if len(sys.argv)>7 else None,source_steps=int(sys.argv[8]) if len(sys.argv)>8 else 0)
    elif sys.argv[1] == 'infer':
        infer(Path(sys.argv[2]),Path(sys.argv[3]),Path(sys.argv[4]),sys.argv[5])
