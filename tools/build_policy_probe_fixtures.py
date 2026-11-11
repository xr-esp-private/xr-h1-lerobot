"""构建后端精度对照fixture：真实连续独立验证序列 + FP32参考输出。

按 docs/agent-tasks/onboard-rk3576-npu/plan.md T02/8.1 合同实现：
- 复用模型checkpoint的split.json/sampling.json，样本与训练评估完全同口径；
- 第一遍流式读取源parquet，物化原始PNG字节为独立文件并记录sha256（板端无需pyarrow）；
- 第二遍按训练评估同路径(DataLoader/pre/predict_action_chunk/post)计算归一化+物理
  FP32参考，附pre/post/config/weights散列；
- 重算MAE并与checkpoint evaluation.json交叉核对，数量或指标不符直接失败；
- --help无硬件副作用；输出目录已存在即拒绝，不覆盖任何已有产物，不改源数据。
校准用途必须显式 --split train；验证fixture绝不复用作校准。
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def resolve_dataset(dataset_dir: Path) -> tuple[Path, Path]:
    """接受数据集根(含manifest.json+lerobot/)或lerobot根；返回(lerobot根,数据集manifest)。"""
    if (dataset_dir / 'lerobot' / 'meta').is_dir():
        manifest = dataset_dir / 'manifest.json'
        if not manifest.is_file():
            raise SystemExit(f'数据集根缺少manifest.json: {dataset_dir}')
        return dataset_dir / 'lerobot', manifest
    if (dataset_dir / 'meta').is_dir():
        parent = dataset_dir.parent
        manifest = parent / 'manifest.json'
        if not manifest.is_file():
            raise SystemExit(f'lerobot根的父目录缺少manifest.json: {parent}')
        return dataset_dir, manifest
    raise SystemExit(f'无法识别数据集目录: {dataset_dir}')


def window_phase(gripper_values, pad):
    """按16步标签窗口(0闭/1开)粗分阶段，供来源级完整行为挑选，不作成功判据。"""
    g = [v for v, p in zip(gripper_values, pad) if not p]
    if not g:
        return 'unknown'
    closed = next((i for i, v in enumerate(g) if v < 0.3), None)
    if closed is None:
        return 'approach_or_open'
    reopened = next((i for i, v in enumerate(g[closed:], start=closed) if v > 0.7), None)
    return 'release_window' if reopened is not None else 'close_or_transport'


def main():
    ap = argparse.ArgumentParser(description='构建策略后端精度fixture(只读源数据/模型，无硬件副作用)')
    ap.add_argument('--model-dir', type=Path, required=True, help='含manifest.json的模型包根')
    ap.add_argument('--dataset-dir', type=Path, required=True, help='数据集根(含manifest.json与lerobot/)或lerobot根')
    ap.add_argument('--split', choices=('validation', 'train'), default='validation',
                    help='validation=独立验证fixture；train仅限显式校准用途')
    ap.add_argument('--output', type=Path, required=True, help='fixture输出目录(必须不存在)')
    ap.add_argument('--limit', type=int, default=0, help='调试子集(0=全部；产生的fixture仅限冒烟，不得用于验收)')
    ap.add_argument('--no-materialize', action='store_true', help='不物化PNG文件(仅记录parquet引用与hash)')
    ap.add_argument('--onnx-check', type=int, default=64, help='ONNX一致对照的分层抽样样本数(0=跳过)')
    args = ap.parse_args()

    out = args.output
    if out.exists():
        raise SystemExit(f'输出目录已存在，拒绝覆盖: {out}')
    out.mkdir(parents=True)

    model_manifest = json.loads((args.model_dir / 'manifest.json').read_text())
    checkpoint = args.model_dir / 'checkpoint'
    policy_dir = checkpoint / 'policy'
    split = json.loads((checkpoint / 'split.json').read_text())
    sampling = json.loads((checkpoint / 'sampling.json').read_text())
    lerobot_root, dataset_manifest_path = resolve_dataset(args.dataset_dir)
    dataset_manifest = json.loads(dataset_manifest_path.read_text())

    episodes_key = 'evaluation_episodes' if args.split == 'validation' else 'train_episodes'
    sources_key = 'evaluation_sources' if args.split == 'validation' else 'train_sources'
    episode_sources = {}
    windows = dataset_manifest.get('exported_windows') or []
    if windows:
        for i, w in enumerate(windows):
            episode_sources[i] = w['episode_id']

    sys.path.insert(0, str(ROOT / 'tools'))
    sys.path.insert(0, str(ROOT / 'src'))
    import numpy as np
    import pyarrow.parquet as pq
    import torch
    from lerobot.datasets.lerobot_dataset import LeRobotDataset
    from live_policy_worker import load

    full = LeRobotDataset('local/xr_fixture', root=lerobot_root, video_backend='pyav')
    delta = {'action': [i / full.fps for i in range(16)]}
    ds = LeRobotDataset('local/xr_fixture', root=lerobot_root, episodes=split[episodes_key],
                        delta_timestamps=delta, video_backend='pyav')
    keep = set(sampling.get('global_indices') or [])
    print(json.dumps({'phase': 'dataset', 'split': args.split, 'episodes': len(split[episodes_key]),
                      'sources': split[sources_key], 'samples': len(ds)}, ensure_ascii=False), flush=True)

    # 全局index -> (parquet文件, 行号, episode)；只读index/episode列
    row_meta = {}
    for pf in sorted((lerobot_root / 'data').rglob('*.parquet')):
        t = pq.read_table(pf, columns=['index', 'episode_index'])
        for row, (g, e) in enumerate(zip(t.column('index').to_pylist(), t.column('episode_index').to_pylist())):
            row_meta[int(g)] = (str(pf), row, int(e))
    wanted = {int(ds.hf_dataset.select_columns(['index']).to_dict()['index'][i]) for i in range(len(ds))}
    eval_files = sorted({row_meta[g][0] for g in wanted})

    # 第一遍：逐文件物化PNG并哈希(每次内存仅一个parquet的图像列)
    images_dir = out / 'images'
    if not args.no_materialize:
        images_dir.mkdir()
    blobs = {}
    for pf in eval_files:
        t = pq.read_table(pf, columns=['index', 'observation.images.head', 'observation.images.left'])
        indices = t.column('index').to_pylist()
        heads = t.column('observation.images.head').to_pylist()
        lefts = t.column('observation.images.left').to_pylist()
        for row, g in enumerate(indices):
            if int(g) not in wanted:
                continue  # 同parquet混有训练episode行，只物化本split需要的帧
            rec = {}
            for cam, col in (('head', heads), ('left', lefts)):
                data = col[row]['bytes'] if isinstance(col[row], dict) else col[row]
                digest = hashlib.sha256(data).hexdigest()
                rel = None
                if not args.no_materialize:
                    p = images_dir / f'{g:06d}-{cam}.png'
                    p.write_bytes(data)
                    rel = f'images/{p.name}'
                rec[cam] = {'sha256': digest, 'bytes': len(data), 'file': rel,
                            'parquet': {'file': Path(pf).name, 'row': row}}
            blobs[int(g)] = rec
        print(json.dumps({'phase': 'materialize', 'file': Path(pf).name}), flush=True)

    # 第二遍：训练评估同路径计算FP32参考
    policy, pre, post = load(policy_dir)
    device = policy.config.device
    policy.eval()
    dim = policy.config.output_features['action'].shape[0]

    samples_path = out / 'samples.jsonl'
    normalized_all, physical_all = [], []
    sample_ids, active_flags = [], []
    eval_mae_sum = torch.zeros(dim, dtype=torch.float64)
    valid_count = 0
    phase_counts = {}
    with samples_path.open('w') as sf, torch.inference_mode():
        for i in range(len(ds)):
            if args.limit and i >= args.limit:
                break
            item = ds[i]
            g = int(item['index'])
            pf, row, ep = row_meta[g]
            label = item['action'].clone()
            pad = item['action_is_pad']
            batch = {k: (v.unsqueeze(0).to(device) if isinstance(v, torch.Tensor) else v)
                     for k, v in item.items() if k.startswith('observation.')}
            norm = policy.predict_action_chunk(pre(batch))
            phys = torch.stack([post(norm[:, j, :]) for j in range(norm.shape[1])], dim=1)[0].float().cpu()
            norm = norm[0].float().cpu()
            if not torch.isfinite(norm).all() or not torch.isfinite(phys).all():
                raise SystemExit(f'样本{i}(全局{g})出现非有限输出')
            mask = ~pad
            eval_mae_sum += ((phys - label).abs() * mask.unsqueeze(-1)).sum(dim=0).double()
            valid_count += int(mask.sum())
            phase = window_phase(label[:, 14].tolist() if dim == 16 else [], pad.tolist())
            phase_counts[phase] = phase_counts.get(phase, 0) + 1
            rec = {'sample_id': i, 'global_index': g, 'episode_index': ep,
                   'source_recording_id': episode_sources.get(ep),
                   'state': item['observation.state'].tolist(),
                   'label_action': label.tolist(), 'action_is_pad': pad.tolist(),
                   'active_subset': g in keep, 'phase': phase, 'images': blobs[g]}
            sf.write(json.dumps(rec) + '\n')
            normalized_all.append(norm.numpy())
            physical_all.append(phys.numpy())
            sample_ids.append(i)
            active_flags.append(g in keep)
            if i % 128 == 0:
                print(json.dumps({'phase': 'reference', 'sample': i, 'of': len(ds)}), flush=True)

    normalized_all = np.stack(normalized_all) if normalized_all else np.zeros((0, 16, dim), np.float32)
    physical_all = np.stack(physical_all) if physical_all else np.zeros((0, 16, dim), np.float32)
    np.savez_compressed(out / 'reference_fp32.npz', normalized=normalized_all, physical=physical_all,
                        sample_ids=np.array(sample_ids), active=np.array(active_flags))

    # 与checkpoint评估交叉核对(非limit、validation模式)
    cross = None
    if not args.limit and args.split == 'validation':
        evaluation = json.loads((checkpoint / 'evaluation.json').read_text())
        recomputed = (eval_mae_sum / max(1, valid_count)).tolist()
        delta_deg = max(abs(a - b) for a, b in zip(recomputed, evaluation['model']['per_axis_mae'])) * 57.2958
        if evaluation['samples'] != len(ds):
            raise SystemExit(f"样本数与评估不符: fixture {len(ds)} vs evaluation {evaluation['samples']}")
        if delta_deg > 0.05:
            raise SystemExit(f'重算MAE与评估偏差过大: max {delta_deg:.4f}deg')
        cross = {'evaluation_samples': evaluation['samples'], 'fixture_samples': len(ds),
                 'per_axis_mae_max_delta_deg': round(delta_deg, 6),
                 'joint_mae_deg_recomputed': round(sum(recomputed[:7]) / 7 * 57.2958, 4)}

    # ONNX一致对照(分层抽样，CPU runtime，比对物理输出)
    onnx_report = None
    if args.onnx_check and len(sample_ids) >= args.onnx_check and not args.no_materialize:
        import io
        import onnxruntime as ort
        from PIL import Image
        sess = ort.InferenceSession(str(policy_dir / 'policy.onnx'), providers=['CPUExecutionProvider'])
        picks = np.linspace(0, len(sample_ids) - 1, args.onnx_check, dtype=int).tolist()
        diffs = []
        for i in picks:
            item = ds[i]
            g = int(item['index'])
            feed = {'observation_state': item['observation.state'].unsqueeze(0).float().numpy()}
            for cam in ('head', 'left'):
                im = Image.open(out / 'images' / f'{g:06d}-{cam}.png').convert('RGB')
                feed[f'image_{cam}'] = np.asarray(im, dtype=np.float32).transpose(2, 0, 1)[None] / 255.
            feed = {k.name: feed[k.name] for k in sess.get_inputs()}
            got = sess.run(['actions'], feed)[0]
            diffs.append(float(np.abs(got[0] - physical_all[i]).max()) * 57.2958)
        onnx_report = {'samples': len(picks),
                       'physical_max_abs_diff_deg': {'max': round(max(diffs), 6), 'mean': round(float(np.mean(diffs)), 6)}}

    manifest = {
        'schema': 'onboard-npu-fixtures/1', 'model_id': model_manifest.get('episode_id'),
        'model_manifest_sha256': sha256_file(args.model_dir / 'manifest.json'),
        'dataset_id': dataset_manifest.get('episode_id'),
        'dataset_manifest_sha256': sha256_file(dataset_manifest_path),
        'split': args.split, 'split_definition': split, 'sampling_method': sampling.get('method'),
        'fps': full.fps, 'samples': len(sample_ids), 'active_subset_samples': int(sum(active_flags)),
        'sources': split[sources_key], 'phase_counts': phase_counts, 'limit': args.limit,
        'reference': {'pipeline': 'live_policy_worker.load->pre->predict_action_chunk->post',
                      'device': str(device), 'dtype': 'fp32',
                      'weights_sha256': sha256_file(policy_dir / 'model.safetensors'),
                      'config_sha256': sha256_file(policy_dir / 'config.json'),
                      'preprocessor_sha256': sha256_file(policy_dir / 'policy_preprocessor.json'),
                      'postprocessor_sha256': sha256_file(policy_dir / 'policy_postprocessor.json')},
        'cross_check': cross, 'onnx_check': onnx_report,
        'note': 'labels与PNG来自SEALED数据集只读；校准必须另行--split train构建，不得复用validation fixture',
    }
    (out / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    print(json.dumps({'phase': 'done', 'output': str(out), 'samples': len(sample_ids),
                      'active': int(sum(active_flags)), 'cross_check': cross,
                      'onnx_check': onnx_report}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
