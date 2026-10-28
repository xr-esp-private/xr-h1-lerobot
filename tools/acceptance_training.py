"""GPU smoke acceptance, staged model delivery, never robot motion."""
import json
from acceptance import ROOT, call, clients, wait


def main():
    pc, h1 = clients
    sample = wait(pc, call(pc, "datasets/sample", {}), timeout=180)
    train = wait(pc, call(pc, "training-jobs", {"dataset_id": sample["dataset_id"], "preset": "act-smoke", "steps": 5, "batch_size": 2}), timeout=300)
    hid = call(h1, "identity")["device_id"]
    transfer = wait(pc, call(pc, "transfers", {"episode_id": train["model_id"], "target_device_id": hid, "kind": "model"}), timeout=180)
    model = next(m for m in call(h1, "models") if m["episode_id"] == train["model_id"])
    response = h1.post("/api/v1/model-installations", json={"model_id": train["model_id"]})
    assert response.status_code == 409, "Synthetic model must never be activated on H1"
    report = {"sample": sample, "training": train, "model_transfer": transfer, "model": model, "activation_rejected": response.json()}
    (ROOT / "var/acceptance-training.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print("GPU training / reload / staged delivery / activation guard OK", flush=True)


if __name__ == "__main__":
    main()
