"""Resident SmolVLA worker: real image/state/task inputs, postprocessed actions only."""
import base64
import contextlib
import io
import json
import sys
from pathlib import Path
import numpy as np
import torch
from PIL import Image
from ml_runtime import precision,select_device,configure,place
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from xr_lerobot.policy_schema import feedback


def load(path):
    kind=json.loads((path/'config.json').read_text()).get('type')
    if kind=='smolvla':
        from smolvla_worker import load as load_smolvla
        return load_smolvla(path)
    if kind!='act':raise ValueError('实时策略仅支持ACT或SmolVLA')
    from lerobot.policies.act.configuration_act import ACTConfig
    from lerobot.configs import PreTrainedConfig
    from lerobot.policies.act.modeling_act import ACTPolicy
    from lerobot.processor import PolicyProcessorPipeline,policy_action_to_transition,transition_to_policy_action
    device=select_device();configure(device);cfg=PreTrainedConfig.from_pretrained(path);cfg.device=device
    policy=place(ACTPolicy.from_pretrained(path,config=cfg,strict=True),device).eval()
    pre=PolicyProcessorPipeline.from_pretrained(path,config_filename='policy_preprocessor.json',overrides={'device_processor':{'device':device}})
    post=PolicyProcessorPipeline.from_pretrained(path,config_filename='policy_postprocessor.json',to_transition=policy_action_to_transition,to_output=transition_to_policy_action)
    return policy,pre,post


def serve(path):
    with contextlib.redirect_stdout(sys.stderr):policy,pre,post=load(path)
    print(json.dumps({'ready':True}),flush=True)
    for line in sys.stdin:
        try:
            if len(line)>20*1024*1024:raise ValueError('观测过大')
            body=json.loads(line);obs=body['observation'];q=obs['position_rad']
            if len(q)!=14 or not all(type(v) in (int,float) and np.isfinite(v) for v in q) or obs.get('valid') is not True:raise ValueError('关节观测错误')
            dims=policy.config.output_features['action'].shape[0]
            if dims not in (14,16) or policy.config.input_features['observation.state'].shape[0]!=dims:raise ValueError('策略特征维度错误')
            if dims==16:q=q+feedback(obs)
            raw={'observation.state':torch.tensor(q,dtype=torch.float32),'task':body['task']}
            for key,feature in policy.config.input_features.items():
                if not key.startswith('observation.images.'):continue
                camera=key.removeprefix('observation.images.')
                data=base64.b64decode(obs['images'][camera],validate=True)
                if len(data)>4*1024*1024:raise ValueError('图像过大')
                with Image.open(io.BytesIO(data)) as im:
                    if im.width*im.height>4096*4096:raise ValueError('图像尺寸过大')
                    im=im.convert('RGB').resize((feature.shape[2],feature.shape[1]))
                    raw[key]=torch.from_numpy(np.array(im).copy()).permute(2,0,1).float()/255
            with contextlib.redirect_stdout(sys.stderr),torch.inference_mode(),precision(policy.config.device):
                policy.reset();batch=pre(raw);normalized=policy.predict_action_chunk(batch)
                actions=torch.stack([post(normalized[:,i,:]) for i in range(normalized.shape[1])],dim=1)
            if actions.shape[0]!=1 or actions.shape[2]!=dims or not torch.isfinite(actions).all():raise ValueError('模型输出合同错误')
            if dims==16 and ((actions[:,:,14:]<0).any() or (actions[:,:,14:]>1).any()):raise ValueError('夹爪策略输出越界')
            result={'actions':actions[0].float().tolist(),'actions_postprocessed':True}
        except Exception as exc:result={'error':str(exc)[:500]}
        print(json.dumps(result,allow_nan=False),flush=True)

if __name__=='__main__':serve(Path(sys.argv[1]))
