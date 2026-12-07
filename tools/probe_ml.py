"""ML-only diagnosis; invoked as a subprocess by the lightweight platform."""
import json
import os
from pathlib import Path
import torch
from ml_runtime import select_device,configure


def main():
    import lerobot
    import importlib.metadata as metadata
    from lerobot.datasets.lerobot_dataset import LeRobotDataset
    from lerobot.policies.smolvla.modeling_smolvla import SmolVLAPolicy
    from lerobot.policies.act.modeling_act import ACTPolicy
    from lerobot.utils.import_utils import get_safe_default_video_backend
    device=select_device();configure(device)
    print(json.dumps({'ready':True,'training_ready':True,'dataset_ready':True,'smolvla_import':True,
        'vla_weights_validated':False,'lerobot_version':metadata.version('lerobot'),'torchvision':metadata.version('torchvision'),'torch':torch.__version__,'cuda':torch.cuda.is_available(),
        'requested_device':os.environ.get('XR_ML_DEVICE','auto'),'device':device,'threads':torch.get_num_threads(),
        'video_backend':get_safe_default_video_backend(),'gpu':torch.cuda.get_device_name(0) if device=='cuda' else None,
        'presets':['act-smoke','act','smolvla']}))


if __name__=='__main__':main()
