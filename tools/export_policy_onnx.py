"""Export an ACT checkpoint to policy.onnx for on-device onnxruntime inference.

Traces the full chunk path (processor -> policy.predict_action_chunk -> post)
so the runtime feeds raw tensors and gets final denormalized actions.
Usage: ~/.venvs/h1-lerobot/bin/python tools/export_policy_onnx.py <checkpoint_dir> [--verify]
"""
import argparse, sys
from pathlib import Path
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ml_runtime import select_device, configure, place


class ChunkModule(torch.nn.Module):
    def __init__(self, policy, pre, post):
        super().__init__()
        self.policy, self.pre, self.post = policy, pre, post

    @torch.inference_mode()
    def forward(self, observation_state, image_left, image_right, image_head):
        batch = self.pre({
            "observation.state": observation_state,
            "observation.images.left": image_left,
            "observation.images.right": image_right,
            "observation.images.head": image_head,
        })
        normalized = self.policy.predict_action_chunk(batch)
        return torch.stack([self.post(normalized[:, i, :]) for i in range(normalized.shape[1])], dim=1)


def main():
    import active_state_processor  # Register the serialized train/inference feature contract.
    ap = argparse.ArgumentParser()
    ap.add_argument("checkpoint", type=Path)
    ap.add_argument("--verify", action="store_true")
    args = ap.parse_args()
    path = args.checkpoint
    kind = __import__("json").loads((path / "config.json").read_text()).get("type")
    if kind != "act":
        raise SystemExit(f"仅支持 ACT（当前 {kind}）")
    from lerobot.policies.act.modeling_act import ACTPolicy
    from lerobot.configs import PreTrainedConfig
    from lerobot.processor import PolicyProcessorPipeline, policy_action_to_transition, transition_to_policy_action
    device = "cpu"; configure(device)  # 追踪在CPU上做,避免混合设备常量折叠问题
    cfg = PreTrainedConfig.from_pretrained(path); cfg.device = device
    cfg.pretrained_backbone_weights = None  # Complete local checkpoint; no initialization download.
    policy = place(ACTPolicy.from_pretrained(path, config=cfg, strict=True), device).eval()
    pre = PolicyProcessorPipeline.from_pretrained(path, config_filename="policy_preprocessor.json",
        overrides={"device_processor": {"device": device}})
    post = PolicyProcessorPipeline.from_pretrained(path, config_filename="policy_postprocessor.json",
        to_transition=policy_action_to_transition, to_output=transition_to_policy_action)
    dim = policy.config.input_features["observation.state"].shape[0]
    h, w = policy.config.input_features["observation.images.left"].shape[1], policy.config.input_features["observation.images.left"].shape[2]
    state = torch.zeros(1, dim, dtype=torch.float32)
    imgs = [torch.zeros(1, 3, h, w, dtype=torch.float32) for _ in range(3)]
    module = ChunkModule(policy, pre, post).eval()
    out = path / "policy.onnx"
    torch.onnx.export(module, (state, *imgs), str(out), opset_version=17,
        input_names=["observation_state", "image_left", "image_right", "image_head"],
        output_names=["actions"], dynamo=False)
    print(f"exported {out} ({out.stat().st_size // 1024} KB), output shape {tuple(module(state, *imgs).shape)}")
    if args.verify:
        torch.manual_seed(7)
        state = torch.rand(1, dim)
        imgs = [torch.rand(1, 3, h, w) for _ in range(3)]
        with torch.inference_mode():
            ref = module(state, *imgs).numpy()
        import onnxruntime as ort
        so = ort.SessionOptions(); so.intra_op_num_threads = 4
        sess = ort.InferenceSession(str(out), so, providers=["CPUExecutionProvider"])
        available = {
            "observation_state": state.numpy(),
            "image_left": imgs[0].numpy(), "image_right": imgs[1].numpy(), "image_head": imgs[2].numpy(),
        }
        got = sess.run(["actions"], {item.name: available[item.name] for item in sess.get_inputs()})[0]
        diff = abs(ref - got).max()
        print(f"verify: max abs diff = {diff:.6f} ({'OK' if diff < 1e-3 else 'MISMATCH'})")
        if diff >= 1e-3:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
