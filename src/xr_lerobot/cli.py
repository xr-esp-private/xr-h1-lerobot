import argparse
import asyncio
import json
import os
import subprocess
import ssl
import time
import signal
from contextlib import contextmanager
from pathlib import Path

from .core import Platform, atomic_json
from .runtime_env import official_python
from .wired_teleop import direct_enabled


def diagnose(p):
    python = official_python()
    requested=os.environ.get("XR_ML_DEVICE",p.config.get("ml_device","auto"))
    try:
        result=subprocess.run([str(python),str(p.root/"tools/probe_ml.py")],cwd=p.root,
            env={**os.environ,"XR_ML_DEVICE":requested},capture_output=True,text=True,timeout=180)
    except (OSError,subprocess.TimeoutExpired) as exc:
        result=subprocess.CompletedProcess([],1,stdout="",stderr=str(exc))
    try:
        value = json.loads(result.stdout.splitlines()[-1]) if result.returncode == 0 else {"ready": False, "error": result.stderr[-2000:]}
    except (ValueError,IndexError):
        value={"ready":False,"error":"ML诊断没有返回有效JSON"}
    previous = p.var / "ml-status.json"
    if previous.exists():
        prior = json.loads(previous.read_text())
        jid = prior.get("vla_validation_job")
        evidence = p.var / "jobs" / jid / "checkpoints/reload.json" if jid else None
        if evidence and evidence.exists() and json.loads(evidence.read_text()).get("ok"):
            value.update({k: v for k, v in prior.items() if k.startswith("vla_")})
    atomic_json(p.var / "ml-status.json", value)
    print(json.dumps(value, ensure_ascii=False))
    return value


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("init", "serve", "diagnose", "wait"))
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[2]))
    parser.add_argument("--role", choices=("trainer", "collector"))
    args = parser.parse_args()
    root = Path(args.root).resolve()
    if (root / "config/leader-joint-semantics.json").is_file():
        os.environ["XR_LEROBOT_ROOT"] = str(root)
    if args.command == "init":
        target = root / "config/local.json"
        if not target.exists():
            if not args.role:
                parser.error("init requires --role")
            atomic_json(target, json.loads((root / f"config/{args.role}.json").read_text()))
        p = Platform(root)
        print(json.dumps({**p.identity(), "credentials_file": str(p.var / "identity/identity.json")}, ensure_ascii=False))
    elif args.command == "wait":
        import httpx
        p = Platform(root)
        wired_only = direct_enabled(p)
        context = True if wired_only else ssl.create_default_context(cafile=str(p.cert))
        urls = [f"http://localhost:{p.config['port']}/api/v1/health"]
        if not wired_only:
            urls.append(f"https://localhost:{p.config.get('peer_port',8094)}/api/v1/health")
        with httpx.Client(verify=context, trust_env=False, timeout=2) as client:
            for _ in range(30):
                try:
                    responses = [client.get(url) for url in urls]
                    for response in responses:
                        response.raise_for_status()
                    if all(response.json()["device_id"] == p.device_id for response in responses):
                        print("platform ready: " + p.config["role"])
                        return
                except httpx.HTTPError:
                    pass
                time.sleep(1)
        raise SystemExit("platform health timeout")
    elif args.command == "serve":
        import uvicorn
        from .app import create_app
        p = Platform(root)
        import threading
        threading.Thread(target=diagnose,args=(p,),daemon=True,name="ml-diagnose").start()
        class Server(uvicorn.Server):
            def install_signal_handlers(self):
                pass  # Older Uvicorn: keep the shared handler that closes SSE.

            @contextmanager
            def capture_signals(self):
                yield  # Both listeners share one signal handler and one app lifecycle.
        async def serve():
            app = create_app(p)
            common = dict(app=app, host=p.config.get("bind_host", "0.0.0.0"), lifespan="off", access_log=False, timeout_graceful_shutdown=5)
            servers = [Server(uvicorn.Config(**common, port=p.config["port"]))]
            if not direct_enabled(p):
                servers.append(Server(uvicorn.Config(**common, port=p.config.get("peer_port", 8094),
                    ssl_certfile=str(p.cert), ssl_keyfile=str(p.key))))
            def stop():
                p.closing.set()  # Finish SSE and passive teaching workers before waiting for HTTP shutdown.
                for server in servers:
                    server.should_exit = True
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGINT, signal.SIGTERM):
                loop.add_signal_handler(sig, stop)
            async with app.router.lifespan_context(app):
                await asyncio.gather(*(server.serve() for server in servers))
        asyncio.run(serve())
    else:
        p = Platform(root)
        diagnose(p)


if __name__ == "__main__":
    main()
