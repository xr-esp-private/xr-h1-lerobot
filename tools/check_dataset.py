"""Exercise native dataset write/read and decode one actual recorded preview."""
import json
import uuid
from pathlib import Path

import torch
from lerobot.datasets.lerobot_dataset import LeRobotDataset
from lerobot.datasets.video_utils import decode_video_frames
from ml_worker import sample

ROOT = Path(__file__).resolve().parents[1]
folder = ROOT / "var/checks" / uuid.uuid4().hex
folder.parent.mkdir(exist_ok=True)
sample(folder)
ds = LeRobotDataset("local/xr_smoke", root=folder, video_backend="pyav")
assert len(ds) == 48 and torch.isfinite(ds[0]["action"]).all()
videos = sorted((ROOT / "var/datasets").glob("*/*.mp4"))
assert videos, "no real H1 preview for codec acceptance"
frames = decode_video_frames(videos[-1], [0.0], tolerance_s=.3, backend="pyav")
assert frames.shape[0] == 1 and torch.isfinite(frames).all()
report = {"dataset_frames": len(ds), "image_shape": list(ds[0]["observation.images.left"].shape), "video": str(videos[-1].relative_to(ROOT)), "decoded_shape": list(frames.shape), "backend": "pyav", "torch": torch.__version__}
(ROOT / "var/acceptance-dataset.json").write_text(json.dumps(report, indent=2))
print(json.dumps(report), flush=True)
