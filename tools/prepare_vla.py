"""Download pinned official SmolVLA weights, with resumable verified ranges."""
import concurrent.futures
import hashlib
import json
import os
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
REVISION = "5e8d12a6e2975b0e5e5fce7c8caf47c371d257b6"
SHA256 = "7cd549ac2351fb069c0ddb3c34ad2d09cfc92b56a15dccdfc2e41467aaca01eb"
SIZE = 906712520
CHUNK = 8 * 1024**2


def main():
    folder = ROOT / "var/pretrained/smolvla-base"
    parts = folder / "parts"
    parts.mkdir(parents=True, exist_ok=True)
    endpoint = os.environ.get("XR_HF_DOWNLOAD_ENDPOINT", "https://hf-mirror.com")
    url = endpoint + "/lerobot/smolvla_base/resolve/" + REVISION
    cached_config = ROOT / "var/hf-cache/hub/models--lerobot--smolvla_base/snapshots" / REVISION / "config.json"
    if cached_config.exists():
        (folder / "config.json").write_bytes(cached_config.read_bytes())
    else:
        with httpx.Client(timeout=20, trust_env=False, follow_redirects=True) as client:
            config = client.get(url + "/config.json")
            config.raise_for_status()
            (folder / "config.json").write_bytes(config.content)
    print("pinned config ready; downloading official weights", flush=True)

    def get(index):
        start, end = index*CHUNK, min(SIZE, (index+1)*CHUNK)-1
        path = parts / f"{index:04d}"
        if path.exists() and path.stat().st_size == end-start+1:
            return
        for attempt in range(4):
            try:
                with httpx.Client(timeout=90, trust_env=False, follow_redirects=True) as client:
                    response = client.get(url + "/model.safetensors?part=" + str(index), headers={"Range": f"bytes={start}-{end}"})
                    response.raise_for_status()
                    if response.status_code != 206 or response.headers.get("content-range") != f"bytes {start}-{end}/{SIZE}" or len(response.content) != end-start+1:
                        raise RuntimeError("unexpected download range")
                    temporary = path.with_suffix(".tmp")
                    temporary.write_bytes(response.content)
                    temporary.replace(path)
                    return
            except Exception:
                if attempt == 3:
                    raise
                time.sleep(attempt+1)

    count = (SIZE+CHUNK-1)//CHUNK
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for done, _ in enumerate(pool.map(get, range(count)), 1):
            if done % 10 == 0 or done == count:
                print(f"verified ranges {done}/{count}", flush=True)
    digest = hashlib.sha256()
    tmp = folder / "model.safetensors.tmp"
    with tmp.open("wb") as output:
        for index in range(count):
            data = (parts / f"{index:04d}").read_bytes()
            output.write(data)
            digest.update(data)
    if digest.hexdigest() != SHA256:
        raise RuntimeError("official weights SHA256 mismatch")
    tmp.replace(folder / "model.safetensors")
    (ROOT / "var/smolvla-base.json").write_text(json.dumps({"repo_id": "lerobot/smolvla_base", "revision": REVISION,
        "path": str(folder), "sha256": SHA256, "transport": endpoint}, indent=2))
    print("official pretrained SmolVLA weights SHA256 verified", flush=True)
    source = json.loads((ROOT / "config/vlm-assets.json").read_text())
    vlm = ROOT / "var/pretrained/vlm-assets"
    vlm.mkdir(parents=True, exist_ok=True)
    for name, expected in source["files"].items():
        path = vlm / name
        if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == expected:
            continue
        cached = ROOT / "var/hf-cache/hub/models--HuggingFaceTB--SmolVLM2-500M-Video-Instruct/snapshots" / source["revision"] / name
        if cached.exists() and hashlib.sha256(cached.read_bytes()).hexdigest() == expected:
            data = cached.read_bytes()
        else:
            with httpx.Client(timeout=60, trust_env=False, follow_redirects=True) as client:
                response = client.get(endpoint + "/" + source["repository"] + "/resolve/" + source["revision"] + "/" + name)
                response.raise_for_status()
                data = response.content
        if hashlib.sha256(data).hexdigest() != expected:
            raise RuntimeError("VLM asset SHA256 mismatch: " + name)
        path.write_bytes(data)
    (ROOT / "var/smolvla-vlm.json").write_text(json.dumps({"repo_id": source["repository"],
        "revision": source["revision"], "path": str(vlm)}, indent=2))
    print("pinned VLM architecture and tokenizer SHA256 verified", flush=True)



if __name__ == "__main__":
    main()
