"""Signed, versioned release archives. The trust key is supplied out of band."""
import hashlib
import json
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

SCHEMA = 'xr-lerobot.release.v1'
ROS_SCHEMA = 'xr-h1-ros2.release.v1'
ARCH = {'x86_64': 'amd64', 'aarch64': 'arm64', 'arm64': 'arm64'}
PROFILES = {'amd64': ('trainer', 'cpu', 'cuda'), 'arm64': ('collector', 'collector-ml')}
VERSION = re.compile(r'[0-9]+\.[0-9]+\.[0-9]+(?:[-.+][a-zA-Z0-9.-]+)?\Z')
HASH = re.compile(r'[0-9a-f]{64}\Z')
MANIFEST = 'release.json'
SIGNATURE = 'release.sig'


class ReleaseError(RuntimeError):
    pass


def digest(path):
    with open(path, 'rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode() + b'\n'


def describe(metadata, payload):
    files = {p.relative_to(payload).as_posix(): digest(p)
             for p in sorted(payload.rglob('*')) if p.is_file()}
    value = {'schema': SCHEMA, **metadata, 'files': files}
    value['build_id'] = hashlib.sha256(canonical(value)).hexdigest()
    return value


def verify_manifest(manifest):
    content = dict(manifest)
    build_id = content.pop('build_id', None)
    if build_id != hashlib.sha256(canonical(content)).hexdigest():
        raise ReleaseError('发布版本构建 ID 无效')
    arch, profile = manifest.get('arch'), manifest.get('profile')
    schema = manifest.get('schema')
    if not VERSION.fullmatch(str(manifest.get('version'))):
        raise ReleaseError('发布版本无效')
    if schema == ROS_SCHEMA:
        executables = manifest.get('executables')
        if (arch != 'arm64' or profile != 'xr-aih1' or manifest.get('os') != 'ubuntu-24.04'
                or manifest.get('ros_distro') != 'jazzy' or not isinstance(executables, list)
                or not set(executables) <= manifest['files'].keys()):
            raise ReleaseError('整机 ROS2 发布清单无效')
    elif schema != SCHEMA or arch not in PROFILES or profile not in PROFILES[arch]:
        raise ReleaseError('发布清单或架构无效')
    return manifest


def verify_archive(archive, trust_key, destination=None, *, schema=None):
    """Validate signature first, then stream and hash every declared regular file."""
    try:
        with tarfile.open(archive, 'r:*') as bundle:
            meta = bundle.next()
            signature = bundle.next()
            if (meta is None or signature is None or meta.name != MANIFEST or signature.name != SIGNATURE
                    or not meta.isreg() or not signature.isreg() or meta.size > 8 * 1024 * 1024 or signature.size != 64):
                raise ReleaseError('安装包缺少签名清单')
            encoded = bundle.extractfile(meta).read()
            signed = bundle.extractfile(signature).read()
            with tempfile.TemporaryDirectory() as temp:
                path = Path(temp)
                (path / MANIFEST).write_bytes(encoded)
                (path / SIGNATURE).write_bytes(signed)
                result = subprocess.run(['openssl', 'pkeyutl', '-verify', '-pubin', '-rawin',
                                         '-inkey', str(trust_key), '-in', str(path / MANIFEST),
                                         '-sigfile', str(path / SIGNATURE)], capture_output=True)
                if result.returncode:
                    raise ReleaseError('签名验证失败，请核对发布公钥')
            manifest = verify_manifest(json.loads(encoded))
            if schema is not None and schema != manifest['schema']:
                raise ReleaseError('安装包类型与所选组件不一致')
            ros = manifest['schema'] == ROS_SCHEMA
            categories = ('ros2', 'integration', 'config', 'tools') if ros else ('app', 'wheels')
            executables = set(manifest.get('executables', ())) if ros else set()
            remaining = dict(manifest['files'])
            if not remaining:
                raise ReleaseError('发布包为空')
            while (member := bundle.next()) is not None:
                name = member.name
                relative = PurePosixPath(name)
                expected = remaining.pop(name, None)
                if (not member.isreg() or expected is None or not HASH.fullmatch(expected)
                        or relative.is_absolute() or '..' in relative.parts or len(relative.parts) < 2
                        or relative.as_posix() != name or relative.parts[0] not in categories):
                    raise ReleaseError(f'安装包包含未声明或不安全的文件 {name!r}')
                output = destination / relative if destination is not None else None
                source = bundle.extractfile(member)
                if output is None:
                    actual = hashlib.file_digest(source, 'sha256').hexdigest()
                else:
                    output.parent.mkdir(parents=True, exist_ok=True)
                    output_hash = hashlib.sha256()
                    with output.open('xb') as target:
                        while chunk := source.read(1024 * 1024):
                            output_hash.update(chunk)
                            target.write(chunk)
                    actual = output_hash.hexdigest()
                    if ros:
                        output.chmod(0o755 if name in executables else 0o644)
                if actual != expected:
                    raise ReleaseError(f'文件校验失败 {name}')
            if remaining:
                raise ReleaseError('安装包缺少清单中的文件')
            return manifest
    except (tarfile.TarError, EOFError, OSError, ValueError, TypeError, KeyError) as exc:
        raise ReleaseError(f'无法读取安装包 {archive.name}: {exc}') from exc
