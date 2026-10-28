"""Fault injection stops real subprocesses without exhausting actual memory."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

@pytest.fixture
def check(monkeypatch):
    # Platform venv intentionally has no ML dependencies. Inject only the
    # resource readings; child launch, elapsed time and termination stay real.
    process = SimpleNamespace(children=lambda recursive: [], memory_info=lambda: SimpleNamespace(rss=0))
    readings = SimpleNamespace(Process=lambda pid: process,
        virtual_memory=lambda: SimpleNamespace(available=4 * 1024**3), NoSuchProcess=ProcessLookupError)
    monkeypatch.setitem(sys.modules, "psutil", readings)
    spec = importlib.util.spec_from_file_location("cpu_check", Path(__file__).parents[1] / "tools/check_cpu_training.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("failure", ["low_memory", "timeout"])
def test_monitor_terminates_worker_and_records_failure(tmp_path, monkeypatch, failure, check):
    processes = []
    real_popen = subprocess.Popen
    def track(*args, **kwargs):
        process = real_popen(*args, **kwargs)
        processes.append(process)
        return process
    monkeypatch.setattr(check.subprocess, "Popen", track)
    if failure == "low_memory":
        monkeypatch.setattr(check.psutil, "virtual_memory", lambda: SimpleNamespace(available=1024))
    measurements = []
    with pytest.raises(RuntimeError, match="failed"):
        check.run_phase([sys.executable, "-c", "import time;time.sleep(60)"], failure,
            output=tmp_path, env=os.environ.copy(), measurements=measurements,
            timeout=.01 if failure == "timeout" else 30)
    assert processes[0].poll() is not None
    record = json.loads((tmp_path / "resources.json").read_text())[0]
    assert record["returncode"] != 0
    assert ("超时" if failure == "timeout" else "内存") in record["error"]
    assert record["elapsed_s"] < 6


def test_failed_worker_is_not_reported_as_success(tmp_path, check):
    measurements = []
    with pytest.raises(RuntimeError, match="failed"):
        check.run_phase([sys.executable, "-c", "raise SystemExit(7)"], "failed",
            output=tmp_path, env=os.environ.copy(), measurements=measurements)
    assert measurements[0]["returncode"] == 7
