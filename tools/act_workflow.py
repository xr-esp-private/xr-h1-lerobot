"""ACT data split and evaluation shared by training and offline diagnosis.

ML dependencies stay inside functions so split validation is testable in the platform venv.
"""
import json
import math
import random
from pathlib import Path


def split_episodes(root, total_episodes):
    manifest_path = Path(root).parent / 'manifest.json'
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    windows = manifest.get('exported_windows')
    if windows is not None:
        if len(windows) != total_episodes or any(not w.get('episode_id') for w in windows):
            raise ValueError('训练窗口来源与 LeRobot episode 数量不一致')
        sources = [w['episode_id'] for w in windows]
    else:
        if manifest.get('source_kind') == 'h1-demonstration-bundle':
            raise ValueError('示教训练集缺少窗口来源，请重新导出以按原始录制划分验证集')
        sources = [str(i) for i in range(total_episodes)]
    groups = sorted(set(sources))
    if len(groups) < 2:
        raise ValueError('至少需要两条独立原始录制，才能划分训练与验证')
    random.Random(42).shuffle(groups)
    held_out = set(groups[:min(len(groups)-1, max(1, math.ceil(len(groups)*.2)))])
    return {'method': 'source_recording' if windows is not None else 'episode', 'seed': 42,
            'train_episodes': [i for i,s in enumerate(sources) if s not in held_out],
            'evaluation_episodes': [i for i,s in enumerate(sources) if s in held_out],
            'train_sources': sorted(set(sources)-held_out), 'evaluation_sources': sorted(held_out)}


def training_stats(root, episodes):
    """Aggregate per-episode statistics without leaking held-out observations."""
    import numpy as np
    import pyarrow.parquet as pq
    from lerobot.datasets.compute_stats import aggregate_stats
    from dataset_stats import validate_image_statistics
    selected = set(episodes)
    stats = []
    for file in sorted((Path(root)/'meta/episodes').rglob('*.parquet')):
        table = pq.read_table(file)
        for row in table.to_pylist():
            if row['episode_index'] not in selected:
                continue
            entry = {}
            for key, value in row.items():
                if key.startswith('stats/'):
                    feature, stat = key[6:].rsplit('/', 1)
                    entry.setdefault(feature, {})[stat] = np.asarray(value)
            validate_image_statistics(entry)
            stats.append(entry)
    if len(stats) != len(selected):
        raise ValueError('缺少训练 episode 统计，不能使用包含验证集的全局统计替代')
    return aggregate_stats(stats)


def profile(preset):
    if preset not in ('act','act-smoke'):
        raise ValueError('未知 ACT 训练预设')
    if preset == 'act-smoke':
        return dict(chunk_size=4, n_action_steps=4, dim_model=32, n_heads=4,
                    dim_feedforward=128, n_encoder_layers=1, n_decoder_layers=1,
                    use_vae=False, pretrained_backbone_weights=None,
                    optimizer_lr=1e-4, optimizer_lr_backbone=1e-4,
                    normalization_mapping={'VISUAL':'IDENTITY','STATE':'IDENTITY','ACTION':'IDENTITY'})
    # Keep vendored LeRobot ACT architecture, pretrained vision and normalization defaults.
    # At 5Hz predict 3.2s, execute at most 1.6s before observing again.
    # Small demonstration sets need to fit the full motion before adding
    # regularization. The recorded single-source control reproduces severe
    # underfitting with 0.1 dropout, including with the VAE disabled.
    return dict(chunk_size=16, n_action_steps=8, optimizer_lr=1e-4, dropout=0.)


def configure_training_dropout(policy, value):
    """Apply an explicit training setting to loaded as well as new ACTs."""
    import torch
    if not isinstance(value,(int,float)) or isinstance(value,bool) or not math.isfinite(value) or not 0<=value<1:
        raise ValueError('ACT dropout must be finite in [0,1)')
    before=policy.config.dropout
    policy.config.dropout=float(value)
    for module in policy.modules():
        if isinstance(module,torch.nn.Dropout):module.p=float(value)
        if isinstance(module,torch.nn.MultiheadAttention):module.dropout=float(value)
    return {'dropout_before':before,'dropout_after':float(value)}


def initial_motion_indices(root):
    """Exclude human startup waiting from reactive policy training, not pauses
    inside a task. Return original global frame indices; never edit recordings.
    Future action padding and original continuous-window boundaries stay intact.
    """
    import numpy as np
    import pyarrow.parquet as pq
    root=Path(root);path=root.parent/'manifest.json'
    manifest=json.loads(path.read_text()) if path.exists() else {}
    windows=manifest.get('exported_windows')
    if manifest.get('source_kind')!='h1-demonstration-bundle' or not windows:return None
    groups={}
    for file in sorted((root/'data').rglob('*.parquet')):
        for row in pq.read_table(file,columns=['index','episode_index','frame_index','action']).to_pylist():
            ep=int(row['episode_index'])
            if not 0<=ep<len(windows):raise ValueError('动作窗口来源索引越界')
            source=windows[ep]['episode_id']
            groups.setdefault(source,[]).append((windows[ep]['first_timestamp_s'],int(row['frame_index']),int(row['index']),row['action']))
    side=manifest.get('active_side','both')
    axes=list(range(7)) if side=='left' else list(range(7,14)) if side=='right' else list(range(14))
    claws=[14] if side=='left' else [15] if side=='right' else [14,15]
    selected=[];report=[]
    for source,rows in groups.items():
        rows.sort(key=lambda row:(row[0],row[1]));actions=np.asarray([r[3] for r in rows],dtype=float)
        reference=np.median(actions[:min(3,len(actions))],axis=0)
        changed=np.max(np.abs(actions[:,axes]-reference[axes]),axis=1)>math.radians(1)
        if actions.shape[1]==16:changed|=np.max(np.abs(actions[:,claws]-reference[claws]),axis=1)>.05
        candidates=np.flatnonzero(changed[:-1]&changed[1:])
        onset=int(candidates[0]) if len(candidates) else None
        cut=max(0,onset-2) if onset is not None else 0
        selected.extend(r[2] for r in rows[cut:])
        report.append({'source':source,'original_frames':len(rows),'excluded_initial_frames':cut,
                       'motion_start_frame':onset,'retained_frames':len(rows)-cut})
    if not selected:raise ValueError('排除启动等待后没有可训练的动作帧')
    return {'method':'initial_motion_prefix_v1','angle_threshold_rad':math.radians(1),'gripper_threshold':.05,
            'sustained_frames':2,'lead_in_frames':2,'sources':report,'global_indices':sorted(selected)}


def evaluate(policy, pre, post, dataset, batch_size=4, max_samples=0):
    """Physical-unit errors over valid future actions; no padded tails in denominators."""
    import numpy as np
    import torch
    from torch.utils.data import DataLoader, Subset
    indices = np.linspace(0, len(dataset)-1, min(max_samples, len(dataset)), dtype=int).tolist() if max_samples else None
    data = Subset(dataset, indices) if indices is not None else dataset
    dim = policy.config.output_features['action'].shape[0]
    model_sum = torch.zeros(dim, dtype=torch.float64)
    baseline_sum = torch.zeros_like(model_sum)
    valid_count = 0
    normalized_sum = 0.
    samples = 0
    manifest=Path(dataset.root).parent/'manifest.json' if getattr(dataset,'root',None) else None
    scope=json.loads(manifest.read_text()).get('active_side','both') if manifest and manifest.exists() else 'both'
    if scope not in ('both','left','right'):raise ValueError('训练集采集范围错误')
    joint_indices=list(range(14)) if scope=='both' else list(range(0,7) if scope=='left' else range(7,14))
    gripper_indices=[14,15] if scope=='both' else [14 if scope=='left' else 15]
    policy.eval()
    with torch.inference_mode():
        for raw in DataLoader(data, batch_size=batch_size, num_workers=0):
            target = raw['action'].clone().cpu()
            state = raw['observation.state'].clone().cpu()
            mask = ~raw['action_is_pad'].cpu()
            batch = pre(raw)
            predicted = policy.predict_action_chunk(batch)
            physical = torch.stack([post(predicted[:,i,:]) for i in range(predicted.shape[1])], dim=1).cpu()
            if not torch.isfinite(physical).all() or not torch.isfinite(predicted).all():
                raise ValueError('离线评估出现非有限模型输出')
            weights = mask.unsqueeze(-1)
            model_sum += ((physical-target).abs()*weights).sum(dim=(0,1)).double()
            baseline_sum += ((state[:,None,:]-target).abs()*weights).sum(dim=(0,1)).double()
            normalized_sum += float(((predicted-batch['action']).abs()*weights.to(predicted.device)).sum())
            valid_count += int(mask.sum())
            samples += len(state)
    def metrics(total):
        values = (total/max(1,valid_count)).tolist()
        return {'per_axis_mae': values, 'joint_mae_rad': sum(values[i] for i in joint_indices)/len(joint_indices),
                'all_joint_mae_rad':sum(values[:14])/14,
                'gripper_mae': sum(values[i] for i in gripper_indices)/len(gripper_indices) if dim==16 else None}
    return {'samples':samples, 'valid_future_actions':valid_count, 'loss':normalized_sum/max(1,valid_count*dim),
            'model':metrics(model_sum), 'copy_state_baseline':metrics(baseline_sum),
            'purpose':'offline action prediction; not physical grasp success', 'sample_indices':indices,'active_side':scope,'evaluated_joint_indices':joint_indices}


def validation_probe(policy, pre, post, dataset, batch_size=4):
    """Sample validation without leaving an in-flight trainer in eval mode."""
    was_training = policy.training
    try:
        return evaluate(policy, pre, post, dataset, batch_size, max_samples=64)
    finally:
        policy.train(was_training)
