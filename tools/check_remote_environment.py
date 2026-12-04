import subprocess
from acceptance import ROOT, host, remote_root

subprocess.run(["ssh", "-o", "BatchMode=yes", host, "bash -lc 'source ~/h1_env.sh && python " + remote_root + "/tools/check_dataset.py'"], check=True)
subprocess.run(["ssh", "-o", "BatchMode=yes", host, remote_root + "/.venv-agent/bin/python " + remote_root + "/tools/lock_environment.py"], check=True)
for kind in ("agent", "ml"):
    name = "collector-" + kind + ".txt"
    data = subprocess.check_output(["ssh", "-o", "BatchMode=yes", host, "cat " + remote_root + "/config/locks/" + name])
    (ROOT / "config/locks" / name).write_bytes(data)
data = subprocess.check_output(["ssh", "-o", "BatchMode=yes", host, "cat " + remote_root + "/var/acceptance-dataset.json"])
(ROOT / "var/acceptance-dataset-h1.json").write_bytes(data)
print("ARM64 dataset write/read / real video decode / exact locks OK", flush=True)
