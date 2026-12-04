"""把历史训练任务的metrics.json补转成TensorBoard事件文件。
用法: ~/.venvs/h1-lerobot/bin/python tools/metrics_to_tb.py var/jobs/<任务ID>
产出: var/jobs/<任务ID>/checkpoints/tb/  (与在线训练的事件目录结构一致)"""
import json
import sys
from pathlib import Path


def convert(job_dir):
    metrics_file = Path(job_dir) / "checkpoints" / "metrics.json"
    if not metrics_file.exists():
        raise FileNotFoundError(f"未找到 {metrics_file}（任务未结束或非训练任务）")
    from torch.utils.tensorboard import SummaryWriter
    metrics = json.loads(metrics_file.read_text())
    writer = SummaryWriter(log_dir=str(Path(job_dir) / "checkpoints" / "tb"))
    for m in metrics:
        writer.add_scalar("train/loss", m["loss"], m["step"])
    eval_file = Path(job_dir) / "checkpoints" / "evaluation.json"
    if eval_file.exists():
        writer.add_scalar("eval/loss", json.loads(eval_file.read_text())["loss"], metrics[-1]["step"])
    writer.close()
    return len(metrics)


if __name__ == "__main__":
    print(f"{convert(sys.argv[1])} 个点已转换", flush=True)
