"""Build the GitHub workstation archive from an explicit runtime allowlist."""
import argparse
import io
import json
from pathlib import Path
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_TOOLS = frozenset((
    'setup.py', 'service.py', 'install_ml.py', 'probe_ml.py', 'ml_runtime.py',
    'ml_worker.py', 'act_workflow.py', 'smolvla_worker.py', 'live_policy_worker.py',
    'active_state_processor.py', 'dataset_stats.py', 'export_demonstrations.py',
    'import_dataset_archive.py', 'prepare_vla.py', 'metrics_to_tb.py',
    'official_ml_worker.py', 'official_runtime_probe.py', 'map_leader_serial.py',
    'leader_usb_helper.py', 'install_usb_mapping.py', 'install_release.py',
))
FORBIDDEN_DIRS = frozenset((
    'var', '.git', '.ai', '.vitepress', 'node_modules', '__pycache__',
    '.pytest_cache', 'datasets', 'models', 'checkpoints',
))
FORBIDDEN_SUFFIXES = frozenset(('.pyc', '.pyo', '.so', '.db', '.sqlite', '.sqlite3',
                                '.log', '.pem', '.key', '.pt', '.pth', '.safetensors'))


def safe_runtime_path(path):
    return (not path.is_absolute() and '..' not in path.parts
            and not any(part in FORBIDDEN_DIRS or part.startswith('.venv') for part in path.parts)
            and not path.name.startswith('.env') and path.name != 'local.json'
            and path.suffix not in FORBIDDEN_SUFFIXES)


def included(name):
    path = Path(name)
    if not safe_runtime_path(path):
        return False
    if name in ('README.md', 'DEPLOY.md', 'pyproject.toml', 'install.sh'):
        return True
    if name in ('config/default.json', 'config/leader-joint-semantics.json',
                'config/official-ml-constraints.txt', 'config/vlm-assets.json',
                'config/official-runtime.example.json'):
        return True
    if any(name.startswith(prefix) for prefix in
           ('src/', 'assets/', 'vendor/xr_arm_reference/', 'config/leader-urdf/',
            'tools/ros/', 'tools/native/')):
        return True
    return path.parent == Path('tools') and path.name in RUNTIME_TOOLS


def build(root, output, version, revision):
    root = root.resolve()
    tracked = subprocess.check_output(['git', 'ls-files', '--cached', '--others', '--exclude-standard', '-z'], cwd=root).decode().split('\0')
    files = [root / name for name in tracked if included(name) and (root / name).is_file()]
    files += [p for p in (root / 'frontend/dist').rglob('*')
              if p.is_file() and safe_runtime_path(p.relative_to(root))]
    for required in ('frontend/dist/index.html', 'config/default.json', 'tools/setup.py',
                     'vendor/xr_arm_reference/source.json', 'config/leader-joint-semantics.json',
                     'src/xr_lerobot/configuration.py', 'tools/service.py',
                     'tools/install_usb_mapping.py', 'tools/leader_usb_helper.py',
                     'tools/map_leader_serial.py', 'tools/install_release.py', 'tools/ros/wired_base.py'):
        if root / required not in files:
            raise ValueError('发布文件缺失：' + required)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(output, 'w:gz') as archive:
        for path in sorted(set(files)):
            if path.is_symlink() or not path.resolve().is_relative_to(root):
                raise ValueError('发布文件不得通过符号链接引用外部内容：' + str(path))
            archive.add(path, arcname='xr-h1-lerobot/' + path.relative_to(root).as_posix(), recursive=False)
        receipt = json.dumps({'version': version, 'build_id': revision}).encode()
        entry = tarfile.TarInfo('xr-h1-lerobot/release.json')
        entry.size = len(receipt)
        archive.addfile(entry, io.BytesIO(receipt))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--version', required=True)
    parser.add_argument('--revision', required=True)
    args = parser.parse_args()
    build(ROOT, args.output, args.version, args.revision)


if __name__ == '__main__':
    main()
