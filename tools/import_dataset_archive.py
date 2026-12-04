#!/usr/bin/env python3
"""Import sealed XR dataset archives into the local data center."""
import argparse
from contextlib import closing
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from xr_lerobot.artifacts import digest, safe_file, safe_id, validate_manifest


_BLOCK_SIZE = 1024 * 1024
_MANIFEST_LIMIT = 8 * 1024 * 1024


def _read_manifest(raw):
    if len(raw) > _MANIFEST_LIMIT:
        raise ValueError("清单过大")
    manifest = json.loads(raw)
    validate_manifest(manifest)
    if manifest.get("kind", "dataset") != "dataset":
        raise ValueError("归档只能导入数据集")
    return manifest


def _archive_members(archive):
    files = {}
    names = set()
    for member in archive:
        # Directory entries created by tar may end with a slash.
        name = member.name.rstrip("/") if member.isdir() else member.name
        if name == "." and member.isdir():
            continue
        name = name.removeprefix("./")
        if (not name or "\\" in name or "\x00" in name
                or any(part in ("", ".", "..") for part in name.split("/"))):
            raise ValueError(f"非法归档路径：{name}")
        if name in names:
            raise ValueError(f"归档路径重复：{name}")
        names.add(name)
        if member.isdir():
            continue
        if member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE):
            raise ValueError(f"归档包含非常规文件：{name}")
        files[name] = member
    return files


def _manifest_sources(archive, files, sidecar):
    if sidecar is not None or "manifest.json" in files:
        embedded = None
        if "manifest.json" in files:
            with archive.extractfile(files["manifest.json"]) as source:
                embedded = source.read(_MANIFEST_LIMIT + 1)
        if sidecar is not None:
            with sidecar.open("rb") as source:
                raw = source.read(_MANIFEST_LIMIT + 1)
            if embedded is not None and _read_manifest(embedded) != _read_manifest(raw):
                raise ValueError("独立清单和包内清单不一致")
            return {"": embedded if embedded is not None else raw}
        return {"": embedded}

    manifests = {}
    for name, member in files.items():
        prefix, _, path = name.partition("/")
        if path == "manifest.json":
            safe_id(prefix)
            with archive.extractfile(member) as source:
                manifests[prefix + "/"] = source.read(_MANIFEST_LIMIT + 1)
    if not manifests:
        raise ValueError("找不到数据集清单，可为旧单集归档提供 --manifest")
    return manifests


def _datasets(archive, files, sidecar):
    datasets = {}
    recognized = set()
    for prefix, raw in _manifest_sources(archive, files, sidecar).items():
        manifest = _read_manifest(raw)
        episode = manifest["episode_id"]
        if prefix and prefix != episode + "/":
            raise ValueError(f"归档目录和清单 ID 不一致：{episode}")
        recognized.add(prefix + "manifest.json")
        entries = []
        omitted = []
        paths = {entry["path"] for entry in manifest["files"]}
        for entry in manifest["files"]:
            path = entry["path"]
            member = files.get(prefix + path)
            if member is None:
                camera = PurePosixPath(path).stem
                frame_prefix = f"frames/{camera}/"
                # Historical downloads omit MP4 files. Only top-level derived
                # previews with their original JPEGs may be omitted.
                if (path in ("left.mp4", "right.mp4", "head.mp4") and "observations.jsonl" in paths
                        and any(frame.startswith(frame_prefix) and frame.endswith((".jpg", ".jpeg"))
                                and prefix + frame in files for frame in paths)):
                    omitted.append(path)
                    continue
                raise ValueError(f"归档缺少文件：{episode}/{path}")
            if type(entry["size"]) is not int or member.size != entry["size"]:
                raise ValueError(f"文件大小校验失败：{episode}/{path}")
            recognized.add(prefix + path)
            entries.append((entry, member))
        if omitted:
            manifest = {**manifest, "files": [entry for entry, _ in entries],
                        "archive_import": {"source_manifest_sha256": hashlib.sha256(raw).hexdigest(),
                                           "missing_previews": omitted}}
            raw = json.dumps(manifest, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")
        datasets[episode] = (manifest, raw, entries)
    unexpected = next(iter(files.keys() - recognized), None)
    if unexpected is not None:
        raise ValueError(f"发现清单未声明的文件：{unexpected}")
    return datasets


def _blocked(db, trash, episode):
    if (trash / episode).exists() or (trash / episode).is_symlink():
        return True
    row = db.execute("SELECT value FROM objects WHERE kind='dataset_lifecycle' AND id=?", (episode,)).fetchone()
    return bool(row and json.loads(row[0]).get("state") in ("TRASHED", "PURGING", "PURGED"))


def _existing(target, manifest, entries):
    if target.is_symlink():
        raise ValueError(f"本机目标是符号链接：{target.name}")
    if not target.exists():
        return False
    path = target / "manifest.json"
    if path.is_symlink() or not path.is_file() or json.loads(path.read_bytes()) != manifest:
        raise ValueError(f"本机已有同 ID 的不同数据，拒绝覆盖：{target.name}")
    for entry, _ in entries:
        file = safe_file(target, entry["path"])
        if not file.is_file() or file.stat().st_size != entry["size"] or digest(file) != entry["sha256"]:
            raise ValueError(f"本机同 ID 的数据不完整：{target.name}/{entry['path']}")
    return True


def _extract(archive, folder, raw, entries):
    folder.mkdir()
    for entry, member in entries:
        path = safe_file(folder, entry["path"])
        path.parent.mkdir(parents=True, exist_ok=True)
        sha = hashlib.sha256()
        with archive.extractfile(member) as source, path.open("xb") as target:
            while block := source.read(_BLOCK_SIZE):
                sha.update(block)
                target.write(block)
            if sha.hexdigest() != entry["sha256"]:
                raise ValueError(f"文件哈希校验失败：{folder.name}/{entry['path']}")
            target.flush()
            os.fsync(target.fileno())
    with (folder / "manifest.json").open("xb") as target:
        target.write(raw)
        target.flush()
        os.fsync(target.fileno())


def _publish(staged, destination):
    # os.rename on Linux can replace an existing empty directory. Explicitly
    # keep any destination created by a concurrent recording or import.
    if sys.platform.startswith("linux"):
        rename = ctypes.CDLL(None, use_errno=True).renameat2
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        at_cwd, no_replace = -100, 1
        if rename(at_cwd, os.fsencode(staged), at_cwd, os.fsencode(destination), no_replace) != 0:
            error = ctypes.get_errno()
            if error in (errno.EEXIST, errno.ENOTEMPTY):
                raise ValueError(f"本机已有同 ID 的数据，拒绝覆盖：{destination.name}")
            raise OSError(error, os.strerror(error), str(destination))
    else:
        staged.rename(destination)


def import_archive(root, archive_path, sidecar=None, expected_sha256=None):
    var = (root.resolve() / "var").resolve()
    datasets = var / "datasets"
    trash = var / "trash"
    db_path = var / "db/platform.sqlite3"
    if datasets.is_symlink() or not datasets.is_dir() or not db_path.is_file():
        raise ValueError("所选 --root 不是已初始化的数据中心")
    if trash.is_symlink():
        raise ValueError("回收站目录是符号链接")
    if not archive_path.is_file() or (sidecar is not None and not sidecar.is_file()):
        raise ValueError("归档或独立清单文件不可读")

    with archive_path.open("rb") as stream:
        if expected_sha256 is not None:
            if not re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha256):
                raise ValueError("无效的 --sha256")
            sha = hashlib.file_digest(stream, "sha256").hexdigest()
            if sha != expected_sha256.lower():
                raise ValueError("归档 SHA-256 校验失败")
            stream.seek(0)
        with (tarfile.open(fileobj=stream, mode="r:*") as archive,
              closing(sqlite3.connect(db_path.as_uri()+"?mode=ro", uri=True)) as db,
              tempfile.TemporaryDirectory(prefix=".dataset-import-", dir=var) as temporary):
            plans = _datasets(archive, _archive_members(archive), sidecar)
            stage = Path(temporary)
            result = []
            pending = []
            for episode, (manifest, raw, entries) in plans.items():
                if _blocked(db, trash, episode):
                    raise ValueError(f"本机已有回收或删除记录，拒绝重新导入：{episode}")
                staged = stage / episode
                _extract(archive, staged, raw, entries)
                destination = datasets / episode
                if _existing(destination, manifest, entries):
                    result.append({"episode_id": episode, "state": "existing"})
                else:
                    pending.append((episode, staged, destination))

            # Verify the complete archive before making any new dataset visible.
            # Each dataset is published with a single rename on the data volume.
            for episode, staged, destination in pending:
                if _blocked(db, trash, episode) or os.path.lexists(destination):
                    raise ValueError(f"导入过程中目标数据状态已变化，请重新核对：{episode}")
                _publish(staged, destination)
                result.append({"episode_id": episode, "state": "imported"})
            return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="从本地归档导入 XR 数据集")
    parser.add_argument("--root", type=Path, required=True, help="平台应用目录")
    parser.add_argument("archive", type=Path, help="单集或批量 TAR 归档")
    parser.add_argument("--manifest", type=Path, help="旧单集归档的独立 manifest.json")
    parser.add_argument("--sha256", help="可选的归档文件 SHA-256")
    options = parser.parse_args(argv)
    try:
        result = import_archive(options.root, options.archive, options.manifest, options.sha256)
    except (OSError, ValueError, tarfile.TarError, sqlite3.Error) as error:
        parser.exit(1, f"导入失败：{error}\n")
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
