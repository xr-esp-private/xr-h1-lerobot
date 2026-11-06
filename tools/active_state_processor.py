"""Serialized active-arm feature selection, shared by ACT train and inference."""
from dataclasses import dataclass
import torch
from lerobot.processor.pipeline import ObservationProcessorStep,ProcessorStepRegistry

@dataclass
@ProcessorStepRegistry.register(name='xr_active_state_v1')
class ActiveStateProcessorStep(ObservationProcessorStep):
    active_side:str='both'

    def __post_init__(self):
        if self.active_side not in ('left','right','both'):raise ValueError('Invalid active state side')

    def observation(self,observation):
        if self.active_side=='both':return observation
        value=observation.get('observation.state')
        if not isinstance(value,torch.Tensor) or value.shape[-1] not in (14,16):raise ValueError('Active state selection requires 14 or 16 channels')
        inactive=list(range(7,14)) if self.active_side=='left' else list(range(7))
        if value.shape[-1]==16:inactive.append(15 if self.active_side=='left' else 14)
        # A constant multiplicative mask also exports without advanced-index
        # assignment/Scatter differences between Torch and ONNX runtimes.
        mask=value.new_tensor([0. if i in inactive else 1. for i in range(value.shape[-1])])
        selected=value*mask
        return {**observation,'observation.state':selected}

    def get_config(self):return {'active_side':self.active_side}

    def transform_features(self,features):return features


def select_active_state(pre,side):
    existing=[step for step in pre.steps if isinstance(step,ActiveStateProcessorStep)]
    if existing:
        if len(existing)!=1 or existing[0].active_side!=side:raise ValueError('Checkpoint active state selection differs from dataset')
        return pre
    if side in ('left','right'):pre.steps=[*pre.steps,ActiveStateProcessorStep(side)]
    elif side!='both':raise ValueError('Invalid active state side')
    return pre
