"""Resident policy worker: real image/state/task inputs, postprocessed actions only.

后端选择(XR_POLICY_BACKEND, 默认auto)：auto 在有 CUDA 时用 torch，否则优先本机 onnx，再回退 torch。
显式 torch / onnx_cpu 缺制品或加载失败时直接退出，不静默换成另一套引擎。
"""
import base64
import contextlib
import io
import json
import os
import sys
import time
from pathlib import Path
import numpy as np
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from xr_lerobot.policy_schema import inference_feedback as feedback,project_policy_grippers,latency_action_window

try:
    import torch  # torch路径需要;split整机路径无torch也能跑
except ImportError:  # pragma: no cover - 板端系统python场景
    torch=None


def _select_device():
    from ml_runtime import select_device
    return select_device()


def fixed_wrist_targets(path):
    """Only align wrists proven constant by the checkpoint's training statistics."""
    from safetensors import safe_open
    filename=path/'policy_postprocessor_step_0_unnormalizer_processor.safetensors'
    if not filename.exists():return {}
    with safe_open(str(filename),framework='np') as f:
        if not {'action.min','action.max','action.mean','action.std'}.issubset(f.keys()):return {}
        lo,hi,mean,std=(f.get_tensor('action.'+k).reshape(-1) for k in ('min','max','mean','std'))
    result={}
    for side,index in (('left',6),('right',13)):
        if all(len(v)>index for v in (lo,hi,mean,std)) and all(np.isfinite(v[index]) for v in (lo,hi,mean,std)):
            if lo[index]==hi[index] and std[index]==0:
                result[side]=float(mean[index])
    return result


def load(path):
    if torch is None:
        raise RuntimeError('当前解释器无 torch：请使用官方 H1 环境 ~/.venvs/h1-lerobot')
    import active_state_processor  # Register serialized feature selection before deserialization.
    from ml_runtime import select_device,configure,place  # 惰性导入：split整机路径无torch也可运行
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
    # The checkpoint already contains the complete backbone. Do not download
    # initialization weights when loading it on an offline collector.
    cfg.pretrained_backbone_weights=None
    policy=place(ACTPolicy.from_pretrained(path,config=cfg,strict=True),device).eval()
    pre=PolicyProcessorPipeline.from_pretrained(path,config_filename='policy_preprocessor.json',overrides={'device_processor':{'device':device}})
    post=PolicyProcessorPipeline.from_pretrained(path,config_filename='policy_postprocessor.json',to_transition=policy_action_to_transition,to_output=transition_to_policy_action)
    return policy,pre,post


def serve(path):
    backend=os.environ.get('XR_POLICY_BACKEND','auto')
    if backend not in ('auto','torch','onnx_cpu'):
        raise SystemExit('未知XR_POLICY_BACKEND: '+backend)
    onnx_sess=None;onnx_inputs={}
    _want_onnx=(path/'policy.onnx').exists() and (backend=='onnx_cpu' or
                 (backend=='auto' and torch is not None and _select_device()=='cpu'))
    if backend=='onnx_cpu' and not (path/'policy.onnx').exists():
        raise SystemExit('onnx_cpu后端缺policy.onnx')
    if _want_onnx:
        try:
            import onnxruntime as _ort
            so=_ort.SessionOptions();so.intra_op_num_threads=int(os.environ.get('XR_ML_THREADS','4'))
            onnx_sess=_ort.InferenceSession(str(path/'policy.onnx'),so,providers=['CPUExecutionProvider'])
            for inp in onnx_sess.get_inputs():
                if inp.name!='observation_state':onnx_inputs[inp.name.removeprefix('image_')]=(inp.shape[2],inp.shape[3])
            print(json.dumps({'ready':True,'engine':'onnxruntime','device':'cpu'}),flush=True)
        except Exception as exc:
            if backend=='onnx_cpu':
                raise SystemExit('onnx_cpu后端加载失败(显式选择不回退): '+str(exc)[:200])
            print('ONNX加载失败，回退Torch: '+str(exc)[:200],file=sys.stderr,flush=True)
            onnx_sess=None
    if onnx_sess is None:
        with contextlib.redirect_stdout(sys.stderr):policy,pre,post=load(path)
        print(json.dumps({'ready':True,'engine':'torch','device':policy.config.device,
                          'fixed_wrist_targets':fixed_wrist_targets(path)}),flush=True)
    config=json.loads((path/'config.json').read_text())
    if onnx_sess is not None:
        dims=onnx_sess.get_outputs()[0].shape[2]
    else:
        dims=policy.config.output_features['action'].shape[0]
    for line in sys.stdin:
        try:
            if len(line)>20*1024*1024:raise ValueError('观测过大')
            began=time.monotonic();body=json.loads(line);obs=body['observation'];q=obs['position_rad']
            if len(q)!=14 or not all(type(v) in (int,float) and np.isfinite(v) for v in q) or obs.get('valid') is not True:raise ValueError('关节观测错误')
            if dims not in (14,16) or (onnx_sess is None and policy.config.input_features['observation.state'].shape[0]!=dims):raise ValueError('策略特征维度错误')
            if dims==16:q=q+feedback(obs)
            if onnx_sess is not None:
                feed={'observation_state':np.asarray(q,dtype=np.float32)[None]}
                for camera,(h,w) in onnx_inputs.items():
                    data=base64.b64decode(obs['images'][camera],validate=True)
                    if len(data)>4*1024*1024:raise ValueError('图像过大')
                    with Image.open(io.BytesIO(data)) as im:
                        if im.width*im.height>4096*4096:raise ValueError('图像尺寸过大')
                        im=im.convert('RGB').resize((w,h))
                    feed['image_'+camera]=np.asarray(im,dtype=np.float32).transpose(2,0,1)[None]/255.
                arr=onnx_sess.run(['actions'],feed)[0]
                if arr.ndim!=3 or arr.shape[0]!=1 or arr.shape[2]!=dims or not np.isfinite(arr).all():raise ValueError('模型输出合同错误')
                result={'actions':arr[0].tolist(),'actions_postprocessed':True}
            else:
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
                # Match training/validation numerics across CPU and CUDA.
                # Autocasting the absolute-angle postprocessor quantized some
                # physical joint targets by ~0.5 degrees in the real probe.
                with contextlib.redirect_stdout(sys.stderr),torch.inference_mode():
                    policy.reset();batch=pre(raw);normalized=policy.predict_action_chunk(batch)
                    actions=torch.stack([post(normalized[:,i,:]) for i in range(normalized.shape[1])],dim=1)
                if actions.shape[0]!=1 or actions.shape[2]!=dims or not torch.isfinite(actions).all():raise ValueError('模型输出合同错误')
                result={'actions':actions[0].float().tolist(),'actions_postprocessed':True}
            # Preserve the complete model horizon for diagnosis before n_action_steps slicing.
            result['full_actions']=[row[:14]+project_policy_grippers(row[14:]) if dims==16 else row[:] for row in result['actions']]
            if body.get('obs_id') is not None:result['obs_id']=body['obs_id']
            if config.get('type')=='act':
                steps=body.get('action_steps',config.get('n_action_steps',len(result['actions'])))
                if type(steps) is not int or not 1<=steps<=50:raise ValueError('动作执行点数无效')
                steps=min(steps,len(result['actions']))
                compensation=body.get('latency_compensation')
                if compensation:
                    age=float(compensation['observation_age_s'])+time.monotonic()-began
                    window,offset,requested=latency_action_window(result['actions'],steps,age,compensation['fps'])
                    result.update(actions=window,action_offset_steps=offset,requested_action_offset_steps=requested,action_observation_age_s=age)
                else:result['actions']=result['actions'][:steps]
            if dims==16:
                raw_grippers=[v for row in result['actions'] for v in row[14:]]
                result['gripper_raw_range']=[min(raw_grippers),max(raw_grippers)]
                result['gripper_saturated_count']=sum(v<0. or v>1. for v in raw_grippers)
                for row in result['actions']:row[14:]=project_policy_grippers(row[14:])
        except Exception as exc:result={'error':str(exc)[:500]}
        print(json.dumps(result,allow_nan=False),flush=True)

if __name__=='__main__':serve(Path(sys.argv[1]))
