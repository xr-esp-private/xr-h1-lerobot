"""Real pretrained GPU fine-tuning and independent inference, no robot motion."""
import json
from acceptance import ROOT, call, clients, wait


def main():
    pc, h1 = clients
    sample = wait(pc, call(pc, "datasets/sample", {"preset": "smolvla"}), timeout=180)
    training = wait(pc, call(pc, "training-jobs", {"dataset_id": sample["dataset_id"],
        "preset": "smolvla", "steps": 5, "batch_size": 1}), timeout=300)
    checkpoints = ROOT / "var/jobs" / training["id"] / "checkpoints"
    update = json.loads((checkpoints / "weight-update.json").read_text())
    reload = json.loads((checkpoints / "reload.json").read_text())
    assert update["max_abs_change"] > 0 and reload["ok"] and reload["shape"] == [1, 4, 14]
    inference = wait(pc, call(pc, "inference-jobs", {"model_id": training["model_id"],
        "task": "Move the synthetic joints backward"}), timeout=180)
    result = inference["result"]
    assert result["ok"] and result["shape"] == [1, 4, 14] and result["actions_postprocessed"]
    assert result["language_counterfactual_max_abs_difference"] > 0
    assert h1.post("/api/v1/inference-jobs", json={"model_id": "x", "task": "test"}).status_code == 403
    contract = call(h1, "vla/contract")
    assert len(contract["joint_names"]) == 14 and contract["unit"] == "rad"
    report = {"sample": sample, "training": training, "weight_update": update,
        "offline_reload": reload, "inference": inference, "h1_action_contract": contract,
        "real_motion": False, "h1_task_success_validated": False}
    (ROOT / "var/acceptance-vla.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print("real pretrained weights / GPU update / offline reload / language-image-state inference / H1 contract OK", flush=True)


if __name__ == "__main__":
    main()
