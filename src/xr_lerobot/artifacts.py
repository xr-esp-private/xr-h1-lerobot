"""Pure stdlib artifact contracts shared by the agent and isolated ML workers."""
import hashlib
import re
from pathlib import Path,PurePosixPath
SCHEMA="xr.episode/v1"

def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def safe_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", value):
        raise ValueError("非法标识")
    return value


def safe_file(root, name):
    if not isinstance(name, str):
        raise ValueError("文件路径必须是字符串")
    p = PurePosixPath(name)
    if not name or "\\" in name or p.is_absolute() or any(x in ("", ".", "..") for x in name.split("/")):
        raise ValueError("非法文件路径")
    root = Path(root).resolve()
    result = root.joinpath(*p.parts).resolve()
    if not result.is_relative_to(root):
        raise ValueError("文件超出目录")
    return result


def validate_manifest(manifest):
    if not isinstance(manifest, dict) or not all(k in manifest for k in ("schema", "episode_id", "state", "category", "files")):
        raise ValueError("数据合同字段缺失")
    if manifest.get("schema") != SCHEMA:
        raise ValueError("不支持的数据合同")
    safe_id(manifest["episode_id"])
    if manifest.get("state") != "SEALED" or manifest.get("category") not in ("observation-only", "trainable", "quarantined"):
        raise ValueError("未封存或类别错误")
    files = manifest.get("files", [])
    if not isinstance(files, list) or not files or len(files) > 10000:
        raise ValueError("文件清单为空或超限")
    names = set()
    total = 0
    for f in files:
        if not isinstance(f, dict) or not all(k in f for k in ("path", "size", "sha256")) or not isinstance(f["sha256"], str):
            raise ValueError("文件合同字段缺失")
        safe_file(Path("/tmp/xr-validation"), f["path"])
        if f["path"] in names or f["path"] == "manifest.json" or not re.fullmatch(r"[0-9a-f]{64}", f["sha256"]):
            raise ValueError("文件重复或哈希非法")
        names.add(f["path"])
        size = f["size"]
        if not isinstance(size, int) or size < 0 or size > 20 * 1024**3:
            raise ValueError("文件大小非法")
        total += size
    if total > 20 * 1024**3:
        raise ValueError("数据集超过 20GiB 配额")
    return total
