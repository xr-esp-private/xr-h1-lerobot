"""Native LeRobot 0.6.1 training and offline inference; never constructs a robot."""
import importlib.metadata as metadata
import json
import logging
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from xr_lerobot.official_contract import action_contract, validate_info

LEROBOT_REVISION = '7e241bd630a3719a56157a497ce5d08f244784f1'


class NativeMetrics(logging.Handler):
    def emit(self, record):
        if not hasattr(record.msg, 'to_dict'):
            return
        values = record.msg.to_dict()
        if 'steps' not in values or 'loss' not in values:
            return
        row = {key: value for key, value in values.items()
               if isinstance(value, (int, float)) and math.isfinite(value)}
        row.update(phase='training', step=values['steps'])
        print(json.dumps(row, allow_nan=False), flush=True)


def lerobot_identity(version, direct):
    """PyPI lerobot==0.6.1 has no git commit. A different git checkout is still refused."""
    if version != '0.6.1':
        raise ValueError('official_lerobot_version_mismatch')
    commit = ((direct or {}).get('vcs_info') or {}).get('commit_id') or None
    if commit not in (None, LEROBOT_REVISION):
        raise ValueError('official_lerobot_revision_unverified')
    return {'lerobot': '0.6.1', 'lerobot_revision': commit or '0.6.1'}


def environment():
    direct_text = metadata.distribution('lerobot').read_text('direct_url.json')
    info = lerobot_identity(metadata.version('lerobot'), json.loads(direct_text) if direct_text else {})
    info.update(torch=metadata.version('torch'), python=sys.version, prefix=sys.prefix)
    return info


def load_policy(path, device):
    from lerobot.configs import PreTrainedConfig
    from lerobot.policies.act.modeling_act import ACTPolicy
    from lerobot.policies import make_pre_post_processors
    config = PreTrainedConfig.from_pretrained(path)
    if config.type != 'act' or config.input_features['observation.state'].shape != (16,) or config.output_features['action'].shape != (16,):
        raise ValueError('official_checkpoint_feature_mismatch')
    config.device = device
    # Complete checkpoint weights are authoritative; constructor initialization
    # must not download a second copy of ImageNet weights during offline reload.
    config.pretrained_backbone_weights = None
    policy = ACTPolicy.from_pretrained(path, config=config, strict=True).eval()
    pre, post = make_pre_post_processors(config, pretrained_path=str(path),
        preprocessor_overrides={'device_processor': {'device': device}},
        postprocessor_overrides={'device_processor': {'device': 'cpu'}})
    return policy, pre, post


def infer_value(checkpoint, dataset_root, repo_id, device, task=''):
    import torch
    from lerobot.datasets.lerobot_dataset import LeRobotDataset
    dataset = LeRobotDataset(repo_id, root=str(dataset_root), video_backend='pyav')
    # Runtime DatasetInfo converts persisted shapes to tuples. Validate the
    # canonical on-disk contract instead of rejecting that library conversion.
    validate_info(json.loads((Path(dataset_root) / 'meta/info.json').read_text()))
    policy, pre, post = load_policy(checkpoint, device)
    sample = dataset[0]
    batch = {key: value for key, value in sample.items() if key.startswith('observation.')}
    batch['task'] = task or sample.get('task', '')
    with torch.inference_mode():
        prediction = post(policy.select_action(pre(batch))).detach().cpu()
    if tuple(prediction.shape) != (1, 16) or not torch.isfinite(prediction).all():
        raise ValueError('official_inference_action_invalid')
    return prediction[0].tolist()


def train(request):
    import torch
    from lerobot.configs.default import DatasetConfig, WandBConfig
    from lerobot.configs.train import TrainPipelineConfig
    from lerobot.policies.act.configuration_act import ACTConfig
    from lerobot.scripts.lerobot_train import train as native_train
    from lerobot.scripts import lerobot_train as native_module
    from lerobot.common.train_utils import get_step_checkpoint_dir
    from ml_runtime import select_device, configure
    environment_info = environment()
    dataset = Path(request['dataset_root'])
    validate_info(json.loads((dataset / 'meta/info.json').read_text()))
    device = select_device(request['device'])
    configure(device)
    spec = request['spec']
    if spec['preset'] not in ('act', 'act-smoke'):
        raise ValueError('official_policy_preset_unavailable')
    if spec.get('resume_model_id'):
        raise ValueError('official_resume_requires_native_training_state')
    options = {'device': device, 'push_to_hub': False}
    if spec['preset'] == 'act-smoke':
        options.update(dim_model=64, n_heads=4, dim_feedforward=128, n_encoder_layers=1,
                       n_decoder_layers=1, n_vae_encoder_layers=1, chunk_size=8, n_action_steps=8,
                       pretrained_backbone_weights=None)
    output = Path(request['output'])
    cfg = TrainPipelineConfig(
        dataset=DatasetConfig(repo_id=request['repo_id'], root=str(dataset), video_backend='pyav', eval_split=0),
        policy=ACTConfig(**options), output_dir=output, job_name='xr-official-' + request['job_id'],
        num_workers=0, batch_size=spec['batch_size'], steps=spec['steps'], seed=42,
        env_eval_freq=0, eval_steps=0, log_freq=1, save_freq=0,
        wandb=WandBConfig(enable=False),
    )
    # This calls the official complete training/checkpoint implementation. No
    # custom optimizer loop, legacy feature reorder or platform normalization.
    original_logging = native_module.init_logging
    def init_logging(*args, **kwargs):
        original_logging(*args, **kwargs)
        logging.getLogger().addHandler(NativeMetrics())
    native_module.init_logging = init_logging
    try:
        native_train(cfg)
    finally:
        native_module.init_logging = original_logging
    checkpoint = get_step_checkpoint_dir(output, spec['steps'], spec['steps'])
    pretrained = checkpoint / 'pretrained_model'
    first = infer_value(pretrained, dataset, request['repo_id'], device)
    second = infer_value(pretrained, dataset, request['repo_id'], device)
    difference = max(abs(a - b) for a, b in zip(first, second))
    if not torch.allclose(torch.tensor(first), torch.tensor(second), rtol=1e-5, atol=1e-6):
        raise ValueError('official_checkpoint_reload_prediction_mismatch')
    report = {'ok': True, 'strict_reload': True, 'actions_postprocessed': True,
              'execution': False, 'device': device, 'steps': spec['steps'],
              'checkpoint': str(checkpoint), 'pretrained_model': str(pretrained),
              'reload_max_abs_diff': difference, 'sample_action': first,
              'reload_rtol': 1e-5, 'reload_atol': 1e-6,
              'environment': environment_info, 'action_contract': action_contract(),
              'scope': 'native training and deterministic offline reload; not physical task success'}
    Path(request['result_path']).write_text(json.dumps(report, ensure_ascii=False), encoding='utf-8')


def infer(request):
    from ml_runtime import select_device, configure
    environment_info = environment()
    device = select_device(request['device']); configure(device)
    values = infer_value(Path(request['checkpoint']), Path(request['dataset_root']),
                         request['repo_id'], device, request.get('task', ''))
    report = {'ok': True, 'execution': False, 'actions_postprocessed': True,
              'raw_action': values, 'action_contract': action_contract(), 'environment': environment_info,
              'source': 'first recorded dataset frame', 'device': device}
    Path(request['result_path']).write_text(json.dumps(report, ensure_ascii=False), encoding='utf-8')


if __name__ == '__main__':
    operation, request_path = sys.argv[1:]
    request = json.loads(Path(request_path).read_text(encoding='utf-8'))
    # TrainPipelineConfig may inspect CLI path fields. This worker's positional
    # request arguments are not the native training CLI and must not be parsed.
    sys.argv = [sys.argv[0]]
    {'train': train, 'infer': infer}[operation](request)
