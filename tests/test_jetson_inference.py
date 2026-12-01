import json
import socket
import sys
import threading
from pathlib import Path

import pytest

from xr_lerobot.jetson_inference import (
    InferenceClient, ServiceSettings, _allowed_model, bridge_command, client_settings,
    discover_jetson, inference_backend, listening_address, load_service_settings,
    model_id_from_policy, refresh_jetson, serve,
)


TOKEN = "0123456789abcdef"


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def start_service(settings):
    started = threading.Event()
    thread = threading.Thread(target=lambda: serve(settings, once=True, started=started), daemon=True)
    thread.start()
    assert started.wait(2)
    return thread


def test_settings_reject_open_bind():
    with pytest.raises(ValueError):
        load_service_settings({"bind": "0.0.0.0", "token": TOKEN, "model_root": "/tmp/models", "worker_script": "/tmp/w.py"})


def test_backend_stays_local_without_host():
    assert inference_backend({}) == "local"
    assert inference_backend({"jetson_inference": {}}) == "local"
    assert inference_backend({"jetson_inference": {"host": "192.168.251.2"}}) == "jetson"
    with pytest.raises(ValueError):
        client_settings({"jetson_inference": {"host": "192.168.251.2", "token": "short"}})


def test_bridge_command_uses_platform_python(tmp_path, monkeypatch):
    class Platform:
        config = {}
        root = tmp_path
    monkeypatch.setattr("xr_lerobot.jetson_inference.discover_jetson", lambda *args, **kwargs: None)
    assert bridge_command(Platform(), tmp_path) is None
    Platform.config = {"jetson_inference": {"host": "192.168.251.2", "token": TOKEN}}
    argv, env = bridge_command(Platform(), tmp_path / "model")
    assert argv[0] == sys.executable
    assert argv[-1].endswith("model/checkpoint/policy")
    assert env["XR_JETSON_TOKEN"] == TOKEN
    assert model_id_from_policy(Path("/models/abc_1/checkpoint/policy")) == "abc_1"


def test_service_returns_action_and_log(tmp_path, capsys):
    worker = tmp_path / "worker.py"
    worker.write_text(
        "import json,sys\n"
        "print('worker-ready', file=sys.stderr, flush=True)\n"
        "print(json.dumps({'ready': True, 'engine': 'fake', 'device': 'cpu'}), flush=True)\n"
        "for line in sys.stdin:\n"
        "    body=json.loads(line)\n"
        "    print('saw '+str(body.get('obs_id')), file=sys.stderr, flush=True)\n"
        "    print(json.dumps({'actions': [[0.1]], 'actions_postprocessed': True, 'obs_id': body.get('obs_id')}), flush=True)\n"
    )
    model_root = tmp_path / "models"
    policy = model_root / "m1" / "checkpoint" / "policy"
    policy.mkdir(parents=True)
    port = free_port()
    settings = ServiceSettings("127.0.0.1", port, TOKEN, model_root, sys.executable, str(worker))
    thread = start_service(settings)
    client = InferenceClient("127.0.0.1", port, TOKEN)
    ready = client.start(str(policy))
    assert ready["ready"] is True and ready["engine"] == "fake"
    result = client.infer({"observation": {"valid": True}, "obs_id": "frame-7"})
    client.close()
    thread.join(2)
    assert result["obs_id"] == "frame-7"
    assert result["actions_postprocessed"] is True
    assert "worker-ready" in capsys.readouterr().err


def test_dhcp_change_updates_saved_host(tmp_path):
    mac = "ac:3a:e2:68:40:8f"
    neighbors = [("192.168.251.37", mac), ("192.168.251.9", "00:11:22:33:44:55")]
    assert discover_jetson("orin0", mac, "192.168.251.2", neighbor_source=lambda interface: neighbors,
                           ssh_source=lambda interface: []) == ("192.168.251.37", mac)
    assert discover_jetson("orin0", "", "", neighbor_source=lambda interface: neighbors,
                           ssh_source=lambda interface: []) is None
    seen = {"count": 0}

    def cold_then_warm(interface):
        seen["count"] += 1
        return [] if seen["count"] == 1 else [("192.168.251.37", mac)]

    assert discover_jetson("orin0", mac, "192.168.251.2", neighbor_source=cold_then_warm,
                           ssh_source=lambda interface: ["192.168.251.37"]) == ("192.168.251.37", mac)

    class Platform:
        config = {"jetson_inference": {"host": "192.168.251.2", "token": TOKEN, "mac": mac}}
        root = tmp_path
    (tmp_path / "config").mkdir()
    (tmp_path / "config/local.json").write_text(json.dumps(Platform.config))
    note = refresh_jetson(Platform(), discover=lambda interface, saved_mac, last_host: ("192.168.251.37", saved_mac))
    saved = json.loads((tmp_path / "config/local.json").read_text())
    assert saved["jetson_inference"]["host"] == "192.168.251.37"
    assert saved["jetson_inference"]["token"] == TOKEN
    assert "192.168.251.37" in note


def test_listening_address_follows_dhcp():
    assert listening_address("192.168.251.2", {"192.168.251.2"}) == "192.168.251.2"
    assert listening_address("192.168.251.2", {"192.168.251.37"}) == "192.168.251.37"


def test_model_path_must_stay_under_root(tmp_path):
    root = tmp_path / "models"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    settings = ServiceSettings("127.0.0.1", 8096, TOKEN, root, sys.executable, str(tmp_path / "worker.py"))
    with pytest.raises(ValueError, match="超出允许目录"):
        _allowed_model(settings, str(outside))


def test_service_rejects_bad_token_and_escaped_path(tmp_path):
    worker = tmp_path / "worker.py"
    worker.write_text("import json,sys\nprint(json.dumps({'ready': True}), flush=True)\n")
    model_root = tmp_path / "models"
    model_root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    port = free_port()
    settings = ServiceSettings("127.0.0.1", port, TOKEN, model_root, sys.executable, str(worker))
    start_service(settings)
    client = InferenceClient("127.0.0.1", port, "wrong-token-value")
    with pytest.raises(RuntimeError):
        client.start(str(outside))
