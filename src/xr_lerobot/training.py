import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from .core import SCHEMA, atomic_json, digest, safe_file, safe_id, utc, validate_manifest


def worker(p, job, argv):
    folder = p.var / "jobs" / job["id"]
    folder.mkdir(exist_ok=True)
    atomic_json(folder / "request.json", {"spec": job["spec"], "argv": argv, "at": utc()})
    with (folder / "output.log").open("w") as log:
        log.write(json.dumps({"phase": "starting", "message": "正在启动 worker / 加载环境与数据", "at": utc()}, ensure_ascii=False) + "\n")
        log.flush()
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "WANDB_MODE": "disabled", "HF_HUB_DISABLE_TELEMETRY": "1", "HF_HOME": str(p.var / "hf-cache"), "TOKENIZERS_PARALLELISM": "false"}
        env["XR_ML_DEVICE"]=os.environ.get("XR_ML_DEVICE",p.config.get("ml_device","auto"))
        if p.config.get("ml_threads") is not None:env.setdefault("XR_ML_THREADS",str(p.config["ml_threads"]))
        proc = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT, cwd=p.root, env=env, start_new_session=True)
        p.processes[job["id"]] = proc
        p.update_job(job["id"], state="RUNNING", pid=proc.pid)
        while proc.poll() is None:
            if p.stops[job["id"]].is_set():
                import signal
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                p.update_job(job["id"], state="INTERRUPTED" if p.closing.is_set() else "CANCELLED")
                return False
            time.sleep(.5)
        if proc.returncode:
            if p.closing.is_set() or p.stops[job["id"]].is_set():
                p.update_job(job["id"], state="INTERRUPTED" if p.closing.is_set() else "CANCELLED")
                return False
            if proc.returncode == -15:
                # systemd KillMode=control-group may terminate the worker before
                # uvicorn reaches lifespan shutdown and sets the closing flag.
                p.update_job(job["id"], state="INTERRUPTED", error="worker 收到 SIGTERM；保留 checkpoint，不自动重启训练")
                return False
            message = (folder / "output.log").read_text(errors="replace")[-1500:]
            raise ValueError(f"worker exit {proc.returncode}: {message}")
    return True


def seal(folder, eid, metadata):
    manifest = {"schema": SCHEMA, "episode_id": eid, "state": "SEALED", "category": "trainable", "created_at": utc(), **metadata,
        "files": [{"path": str(f.relative_to(folder)), "size": f.stat().st_size, "sha256": digest(f)} for f in sorted(folder.rglob("*")) if f.is_file() and f.name != "manifest.json"]}
    atomic_json(folder / "manifest.json", manifest)
    return manifest


def _detect_gpu():
    """返回(名称,显存字节);WSL下nvidia-smi在/usr/lib/wsl/lib,systemd服务PATH
    里没有——which失败再按常见绝对路径兜底。"""
    import subprocess as _sp, shutil as _sh, os as _os
    smi=_sh.which("nvidia-smi") or next((c for c in ("/usr/lib/wsl/lib/nvidia-smi","/usr/bin/nvidia-smi","/usr/local/bin/nvidia-smi") if _os.path.exists(c)), None)
    if not smi:
        return None, 0
    try:
        line=_sp.run([smi,"--query-gpu=name,memory.total","--format=csv,noheader"],capture_output=True,text=True,timeout=5).stdout.strip().splitlines()[0]
        name, mib = [x.strip() for x in line.split(",",1)]
        return name, int(mib.split()[0])<<20
    except Exception:
        return None, 0


def advice(p, did):
    """训练参数推荐:按数据集体量(帧数/相机数/分辨率)与本机GPU显存估算批大小与
    步数,并给出逐条依据——用户看得懂为什么,而不是盲填数字。"""
    from .dataset_management import folder
    info_path = folder(p, did) / "lerobot" / "meta" / "info.json"
    if not info_path.exists():
        return {"available": False, "reason": "该数据集不是导出的 LeRobot 训练集：请先在示教数据导出页生成训练集后再训练"}
    info = json.loads(info_path.read_text())
    frames = int(info.get("total_frames") or 0)
    eps = int(info.get("total_episodes") or 0)
    cams = [(k.rsplit(".",1)[-1], v["shape"][0], v["shape"][1]) for k,v in (info.get("features") or {}).items() if k.startswith("observation.images.")]
    if not frames or not cams:
        return {"available": False, "reason": "数据集缺少帧数或相机信息，无法给出推荐"}
    gpu_name, vram = _detect_gpu()
    # 单样本CNN主干显存估算: 像素数×64首层通道×4字节×3(前向缓存+反传峰值系数)
    pixels=sum(h*w for _,h,w in cams)
    per_sample=pixels*64*4*3
    reasons=[f"数据集共 {frames} 帧 / {eps} 个 episode",
             f"{len(cams)} 路相机（" + "、".join(f"{n} {h}×{w}" for n,h,w in cams) + f"），每样本卷积特征图约 {per_sample/1e9:.1f} GB"]
    if vram:
        usable=int(vram*0.6)
        b=1
        while b*2<=8 and per_sample*(b*2)<=usable: b*=2
        reasons.append(f"GPU：{gpu_name}（{vram>>30} GB），可用约 {usable>>30} GB → 建议批大小 {b}")
    else:
        b=1
        reasons.append("未检测到独立 GPU，按批大小 1 保守训练")
    steps=max(10000,min(50000,round(frames*2/b/5000)*5000))
    tail=f"，按 1~3 步/秒估算约 {steps/3/3600:.1f}~{steps/3600:.1f} 小时" if vram else ""
    reasons.append(f"{steps} 步 ≈ {steps*b/frames:.1f} 遍全部样本（实际按训练子集计）；需对照关节/夹爪误差和保持当前位置基线{tail}")
    return {"available": True, "frames": frames, "episodes": eps, "cameras": cams, "batch_size": b, "steps": steps, "reasons": reasons}


def create_sample(p, job):
    p.free_check(200 * 1024**2)
    folder = p.var / "datasets" / job["id"]
    folder.mkdir()
    vla = job["spec"].get("preset") == "smolvla"
    script = "smolvla_worker.py" if vla else "ml_worker.py"
    if worker(p, job, [str(p.root / ".venv-lerobot/bin/python"), str(p.root / "tools" / script), "sample", str(folder / "lerobot")]):
        seal(folder, job["id"], {"kind": "dataset", "device_id": p.device_id, "provenance": "deterministic synthetic VLA acceptance sample, not H1 demonstration" if vla else "deterministic synthetic ACT acceptance sample, not H1 demonstration",
            "robot_model": "synthetic-vla-smoke" if vla else "synthetic-smoke", "task": "synthetic language conditioned joints" if vla else "synthetic reach", "fps": 5, "samples": 48})
        p.update_job(job["id"], state="SUCCEEDED", progress=100, dataset_id=job["id"])


def continuation_source(p, spec, dataset_manifest, verify=False):
    """ACT weight continuation on the identical sealed dataset; never edits the source."""
    mid = spec.get("resume_model_id")
    if mid is None:
        return None
    folder = p.var / "models" / safe_id(mid)
    source = json.loads((folder / "manifest.json").read_text())
    if spec["preset"] not in ("act", "act-smoke") or source.get("policy") != spec["preset"]:
        raise ValueError("续训需要相同 ACT 预设的模型")
    if source.get("dataset_id") != spec["dataset_id"]:
        raise ValueError("续训需要使用原模型的同一数据集")
    dataset = p.var / "datasets" / safe_id(spec["dataset_id"])
    if source.get("dataset_manifest_sha256") != digest(dataset / "manifest.json"):
        raise ValueError("续训源数据版本已变化")
    if source.get("active_side", "both") != dataset_manifest.get("active_side", "both"):
        raise ValueError("续训活动机械臂不一致")
    safe_file(folder, "checkpoint/policy/config.json")
    safe_file(folder, "checkpoint/policy/model.safetensors")
    if verify:
        for file in source["files"]:
            if digest(safe_file(folder, file["path"])) != file["sha256"]:
                raise ValueError("续训模型哈希校验失败")
    return folder, source


def train(p, job):
    p.free_check(1024**3)
    spec = job["spec"]
    dataset = p.var / "datasets" / safe_id(spec["dataset_id"])
    manifest = json.loads((dataset / "manifest.json").read_text())
    if manifest.get('engine') == 'onero-official-0.6.1':
        from .official_training import train as native_train
        return native_train(p, job)
    info = json.loads((dataset / "lerobot/meta/info.json").read_text())
    if manifest["category"] != "trainable" or "action" not in info["features"]:
        raise ValueError("数据不可训练")
    for file in manifest["files"]:
        if digest(safe_file(dataset, file["path"])) != file["sha256"]:
            raise ValueError("训练前数据哈希校验失败")
    output = p.var / "jobs" / job["id"] / "checkpoints"
    argv = [str(p.root / ".venv-lerobot/bin/python"), str(p.root / "tools/ml_worker.py"), "train", str(dataset / "lerobot"), str(output), spec["preset"], str(spec["steps"]), str(spec["batch_size"])]
    source = continuation_source(p, spec, manifest, verify=True)
    source_steps = 0
    if source:
        source_folder, source_manifest = source
        previous = source_manifest["training"]
        source_steps = previous.get("total_steps", previous["steps"])
        argv += [str(source_folder / "checkpoint/policy"), str(source_steps)]
    if not worker(p, job, argv):
        return
    if spec["preset"] == "smolvla":
        status_path = p.var / "ml-status.json"
        status = json.loads(status_path.read_text()) if status_path.exists() else {}
        status.update(vla_weights_validated=True, vla_inference_validated=True, vla_validation_job=job["id"],
            vla_validation_scope="pretrained fine-tuning + offline synthetic inference; not H1 task success")
        atomic_json(status_path, status)
    publish_trained_model(p, job, dataset, manifest, info, output, source, source_steps)


def publish_trained_model(p, job, dataset, manifest, info, output, source=None, source_steps=0):
    """Validate and seal completed checkpoints using the original training metadata."""
    spec = job["spec"]
    model = p.var / "models" / job["id"]
    model.mkdir()
    shutil.copytree(output, model / "checkpoint")
    environment = model / "environment"
    environment.mkdir()
    reload_info=json.loads((output/"reload.json").read_text())
    actual_device=reload_info.get("device","cuda")
    lock = p.root / ("config/locks/trainer-cpu-ml.txt" if "+cpu" in reload_info.get("torch","") else "config/locks/trainer-ml.txt")
    if lock.exists():
        shutil.copyfile(lock, environment / "requirements.txt")
    shutil.copyfile(p.root / "config/source.json", environment / "lerobot-source.json")
    from .policy_schema import validate_model
    validate_model(model,{'action_schema':info['features']['action'],'observation_schema':info['features']})
    runtime_environment=json.loads((p.var/"ml-status.json").read_text()) if (p.var/"ml-status.json").exists() else {}
    runtime_environment.update(device=actual_device,torch=reload_info.get("torch"),requirements_lock=lock.name)
    if actual_device=="cpu":runtime_environment["gpu"]=None
    # Same-dataset continuation must retain verified deployment metadata, e.g.
    # converted return paths and recorded task-entry alignment.
    deployment_environment=source[1].get('environment',manifest.get('environment')) if source else manifest.get('environment')
    seal(model, job["id"], {"kind": "model", "device_id": p.device_id, "dataset_id": spec["dataset_id"], "dataset_task": manifest.get("task"), "environment": deployment_environment, "dataset_manifest_sha256": digest(dataset / "manifest.json"),
        "robot_model": manifest.get("robot_model", "unverified"), "calibration_version": manifest.get("calibration_version", "unverified"),"active_side":manifest.get("active_side","both"),
        "policy": spec["preset"], "policy_fps":info['fps'], "training": {**spec,"device":actual_device,"total_steps":source_steps+spec["steps"]}, "action_contract": manifest.get("action_contract"), "execution_authorized": False, "architecture": "pytorch-portable", "provenance": manifest.get("provenance"), "installation": "STAGED",
        "observation_schema": {k: v for k, v in info["features"].items() if k.startswith("observation.")}, "action_schema": info["features"]["action"],
        "lerobot_revision": "5e0d14b4244264187964f39540823d46d4014f72", "runtime_environment": runtime_environment})
    evaluation_path=output/'evaluation.json'
    result={'execution':False,'diagnostics':json.loads(evaluation_path.read_text())} if evaluation_path.exists() else None
    p.update_job(job["id"], state="SUCCEEDED", progress=100, model_id=job["id"], result=result, error=None)


def infer(p, job):
    """One offline inference task, never sends motion commands."""
    spec = job["spec"]
    model = p.var / "models" / safe_id(spec["model_id"])
    manifest = json.loads((model / "manifest.json").read_text())
    if manifest.get('engine') == 'onero-official-0.6.1':
        from .official_training import infer as native_infer
        return native_infer(p, job)
    if manifest.get("policy") not in ('act','act-smoke','smolvla'):
        raise ValueError("该推理入口需要 ACT 或 SmolVLA 模型")
    for file in manifest["files"]:
        if digest(safe_file(model, file["path"])) != file["sha256"]:
            raise ValueError("推理模型哈希校验失败")
    dataset = p.var / "datasets" / safe_id(manifest["dataset_id"]) / "lerobot"
    output = p.var / "jobs" / job["id"] / "inference.json"
    script='smolvla_worker.py' if manifest['policy']=='smolvla' else 'ml_worker.py'
    argv = [str(p.root / ".venv-lerobot/bin/python"), str(p.root / 'tools' / script), "infer",
        str(model / "checkpoint/policy"), str(dataset), str(output), spec["task"]]
    if worker(p, job, argv):
        result = json.loads(output.read_text())
        if not result.get("ok") or not result.get("actions_postprocessed"):
            raise ValueError("推理结果未通过校验")
        p.update_job(job["id"], state="SUCCEEDED", progress=100, result=result)


def install_model(p, body):
    mid = safe_id(body["model_id"])
    folder = p.var / "models" / mid
    manifest = json.loads((folder / "manifest.json").read_text())
    if manifest.get('engine') == 'onero-official-0.6.1':
        from .official_training import install
        return install(p, mid)
    validate_manifest(manifest)
    if manifest.get("kind") != "model":
        raise ValueError("不是模型包")
    for f in manifest["files"]:
        if digest(safe_file(folder, f["path"])) != f["sha256"]:
            raise ValueError("模型哈希错误")
    expected = p.config.get("robot_model")
    from .policy_schema import validate_model,POLICY_NAMES
    calibration = p.config.get("calibration_version")
    if not expected or not calibration or calibration == "unverified" or manifest.get("robot_model") != expected or manifest.get("calibration_version") != calibration:
        raise ValueError("模型/标定绑定未验证或不兼容，保留 STAGED，禁止激活")
    dim=validate_model(folder,manifest)
    import copy
    expected_obs=copy.deepcopy(p.config.get('observation_schema'));expected_action=copy.deepcopy(p.config.get('action_schema'))
    if dim==16 and expected_obs and expected_action:
        from .action_adapter import JOINT_NAMES
        if expected_action.get('names')==JOINT_NAMES and expected_obs.get('observation.state',{}).get('names')==JOINT_NAMES:
            expected_action.update(shape=[16],names=POLICY_NAMES)
            expected_obs['observation.state'].update(shape=[16],names=POLICY_NAMES)
    obs_ok = manifest.get("observation_schema") == expected_obs
    if not obs_ok and manifest.get("active_side") in ("left", "right"):
        # 2026-11-10 单臂模型合法缺少非活动侧相机：允许模型schema为板端schema
        # 去掉非活动侧相机后的子集；state/action仍须逐字段相等。
        inactive_cam = "observation.images.right" if manifest["active_side"] == "left" else "observation.images.left"
        trimmed = {k: v for k, v in expected_obs.items() if k != inactive_cam}
        obs_ok = manifest.get("observation_schema") == trimmed
    if not expected_obs or not expected_action or not obs_ok or manifest.get("action_schema") != expected_action or manifest.get("architecture") != "pytorch-portable":
        raise ValueError("观测/动作 schema 或运行架构不兼容")
    # Installation only, no inference service and no motion. Immutable bundles retained.
    prior = p.db.get("installation", "current")
    value = {"model_id": mid, "state": "INSTALLED", "at": utc(), "previous_model_id": prior.get("model_id") if prior else None, "execution_authorized": False}
    p.db.put("installation", "current", value)
    p.db.put("installation-history", str(time.time_ns()), value)
    return value
