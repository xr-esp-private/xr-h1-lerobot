import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile

import pytest

from xr_lerobot.artifacts import SCHEMA
from xr_lerobot.core import Platform
from xr_lerobot.dataset_management import list_datasets

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import import_dataset_archive
from import_dataset_archive import import_archive, main


def manifest(episode, files):
    return {
        "schema": SCHEMA, "episode_id": episode, "state": "SEALED",
        "kind": "dataset", "category": "trainable", "device_id": "old-collector",
        "joint_space": "vendor_joint", "files": [
            {"path": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            for name, data in files.items()
        ],
    }


def add(tar, name, data):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    tar.addfile(info, io.BytesIO(data))


@pytest.fixture
def platform(tmp_path):
    return Platform(tmp_path, {"name": "test", "role": "trainer", "host": "127.0.0.1", "port": 8092})


def test_import_current_archive_twice_and_list_original_metadata(platform, capsys):
    archive = platform.root / "data.tar"
    payload = {"observations.jsonl": b"{}\n", "frames/head/000000.jpg": b"image"}
    spec = manifest("run-1", payload)
    raw_manifest = json.dumps(spec, indent=4).encode()
    with tarfile.open(archive, "w") as tar:
        root = tarfile.TarInfo("./")
        root.type = tarfile.DIRTYPE
        tar.addfile(root)
        for name, data in payload.items():
            add(tar, "./" + name, data)
        add(tar, "./manifest.json", raw_manifest)

    checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
    args = ["--root", str(platform.root), str(archive), "--sha256", checksum]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out) == [{"episode_id": "run-1", "state": "imported"}]
    target = platform.var / "datasets/run-1"
    assert (target / "manifest.json").read_bytes() == raw_manifest
    assert (target / "frames/head/000000.jpg").read_bytes() == payload["frames/head/000000.jpg"]
    assert list_datasets(platform) == [spec]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out) == [{"episode_id": "run-1", "state": "existing"}]
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == checksum
    with pytest.raises(ValueError, match="归档 SHA-256 校验失败"):
        import_archive(platform.root, archive, expected_sha256="0" * 64)


def test_import_legacy_archive_with_sidecar_and_omitted_preview(platform):
    archive = platform.root / "legacy.tar"
    sidecar = platform.root / "raw-manifest.json"
    payload = {"observations.jsonl": b"{}\n", "frames/left/000000.jpg": b"image"}
    spec = manifest("legacy-1", {**payload, "left.mp4": b"derived"})
    raw_manifest = json.dumps(spec).encode()
    sidecar.write_bytes(raw_manifest)
    with tarfile.open(archive, "w") as tar:
        for name, data in payload.items():
            add(tar, name, data)

    assert import_archive(platform.root, archive, sidecar) == [{"episode_id": "legacy-1", "state": "imported"}]
    restored = list_datasets(platform)[0]
    assert restored["episode_id"] == spec["episode_id"] and restored["device_id"] == spec["device_id"]
    assert restored["files"] == spec["files"][:-1]
    assert restored["archive_import"] == {"source_manifest_sha256": hashlib.sha256(raw_manifest).hexdigest(),
                                           "missing_previews": ["left.mp4"]}
    assert sidecar.read_bytes() == raw_manifest


def test_batch_verifies_every_dataset_before_publish(platform):
    archive = platform.root / "batch.tar.gz"
    payload = b"abc"
    with tarfile.open(archive, "w:gz") as tar:
        for episode, data in (("run-1", payload), ("run-2", b"def")):
            add(tar, f"{episode}/manifest.json", json.dumps(manifest(episode, {"rows.txt": payload})).encode())
            add(tar, f"{episode}/rows.txt", data)

    with pytest.raises(ValueError, match="文件哈希校验失败.*run-2"):
        import_archive(platform.root, archive)
    assert list_datasets(platform) == []
    assert not list(platform.var.glob(".dataset-import-*"))

    with tarfile.open(archive, "w:gz") as tar:
        for episode in ("run-1", "run-2"):
            add(tar, f"{episode}/manifest.json", json.dumps(manifest(episode, {"rows.txt": payload})).encode())
            add(tar, f"{episode}/rows.txt", payload)
    assert import_archive(platform.root, archive) == [
        {"episode_id": "run-1", "state": "imported"}, {"episode_id": "run-2", "state": "imported"}]
    assert [row["episode_id"] for row in list_datasets(platform)] == ["run-1", "run-2"]


@pytest.mark.parametrize(("problem", "message"), [
    ("traversal", "非法归档路径"), ("duplicate", "归档路径重复"), ("symlink", "非常规文件"),
    ("unlisted", "清单未声明"), ("video", "归档缺少文件"),
])
def test_rejects_unsafe_or_incomplete_archives(platform, problem, message):
    archive = platform.root / "bad.tar"
    files = {"rows.txt": b"data"}
    if problem == "video":
        files["lerobot/videos/left/chunk-000/file-000.mp4"] = b"training media"
    with tarfile.open(archive, "w") as tar:
        add(tar, "manifest.json", json.dumps(manifest("run-1", files)).encode())
        add(tar, "rows.txt", files["rows.txt"])
        if problem == "traversal":
            add(tar, "../outside", b"skip")
        elif problem == "duplicate":
            add(tar, "rows.txt", b"skip")
        elif problem == "unlisted":
            add(tar, "extra", b"skip")
        elif problem == "symlink":
            link = tarfile.TarInfo("pointer")
            link.type = tarfile.SYMTYPE
            link.linkname = "../outside"
            tar.addfile(link)

    with pytest.raises(ValueError, match=message):
        import_archive(platform.root, archive)
    assert list_datasets(platform) == []
    assert not (platform.var / "outside").exists()


def test_respects_existing_data_and_deleted_dataset_ids(platform):
    archive = platform.root / "archive.tar"
    files = {"rows.txt": b"new"}
    with tarfile.open(archive, "w") as tar:
        add(tar, "manifest.json", json.dumps(manifest("run-1", files)).encode())
        add(tar, "rows.txt", files["rows.txt"])
    platform.db.put("dataset_lifecycle", "run-1", {"state": "PURGED"})
    with pytest.raises(ValueError, match="拒绝重新导入"):
        import_archive(platform.root, archive)
    platform.db.put("dataset_lifecycle", "run-1", {"state": "ACTIVE"})
    target = platform.var / "datasets/run-1"
    target.mkdir()
    (target / "manifest.json").write_text(json.dumps(manifest("run-1", {"rows.txt": b"old"})))
    (target / "rows.txt").write_bytes(b"old")
    with pytest.raises(ValueError, match="拒绝覆盖"):
        import_archive(platform.root, archive)
    assert (target / "rows.txt").read_bytes() == b"old"



def test_import_cannot_replace_an_empty_directory_created_before_publish(platform, monkeypatch):
    archive = platform.root / "archive.tar"
    entries = {"rows.txt": b"data"}
    with tarfile.open(archive, "w") as tar:
        add(tar, "manifest.json", json.dumps(manifest("race", entries)).encode())
        add(tar, "rows.txt", entries["rows.txt"])

    original_publish = import_dataset_archive._publish

    def concurrent_create(staged, destination):
        destination.mkdir()
        original_publish(staged, destination)

    monkeypatch.setattr(import_dataset_archive, "_publish", concurrent_create)
    with pytest.raises(ValueError, match="拒绝覆盖"):
        import_archive(platform.root, archive)
    assert list((platform.var / "datasets/race").iterdir()) == []
