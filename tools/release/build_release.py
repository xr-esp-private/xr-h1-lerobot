#!/usr/bin/env python3
"""Build versioned archives on Ubuntu 24.04 with Python 3.12 and Node."""
import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipapp
from pathlib import Path

from xr_bundle import ARCH, MANIFEST, PROFILES, SIGNATURE, VERSION, canonical, describe, digest

ROOT = Path(__file__).resolve().parents[2]
ML_LOCK = {'cpu': 'trainer-cpu-ml.txt', 'cuda': 'trainer-ml.txt', 'collector-ml': 'collector-ml.txt'}


def run(*argv, **kw):
    subprocess.run([str(a) for a in argv], check=True, **kw)


def lock_requirements(name):
    return [line.strip() for line in (ROOT / 'config/locks' / name).read_text().splitlines()
            if line.strip() and not line.strip().startswith(('#', '-', 'pytest==', 'iniconfig==', 'pluggy=='))]


def wheel_download(target, arch, requirements, index=None):
    machine = 'x86_64' if arch == 'amd64' else 'aarch64'
    platforms = [f'manylinux_2_{n}_{machine}' for n in range(39, 16, -1)]
    platforms += ['manylinux2014_' + machine, 'linux_' + machine]
    if arch == 'amd64':
        platforms += ['manylinux2010_x86_64', 'manylinux1_x86_64']
    args = [a for tag in platforms for a in ('--platform', tag)]
    if index:
        args += ['--extra-index-url', index]
    run(sys.executable, '-m', 'pip', 'download', '--disable-pip-version-check', '--no-deps',
        '--only-binary=:all:', '--python-version', '3.12', '--implementation', 'cp', '--abi', 'cp312',
        '--dest', target, *args, *requirements)


def project_wheel(source, wheels):
    run(sys.executable, '-m', 'pip', 'wheel', '--disable-pip-version-check', '--no-deps',
        '--wheel-dir', wheels, source)


def copy_tree(source, target):
    shutil.copytree(source, target, ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '*.egg-info'))


def build_base(stage, arch, profile, scratch, ui):
    wheels = stage / 'wheels'
    app = stage / 'app'
    app.mkdir()
    source = scratch / 'project'
    source.mkdir()
    shutil.copy2(ROOT / 'pyproject.toml', source)
    copy_tree(ROOT / 'src', source / 'src')
    project_wheel(source, wheels)
    requirements = lock_requirements(profile + '-agent.txt')
    if profile == 'trainer':
        requirements.append('imageio-ffmpeg==0.6.0')
    wheel_download(wheels, arch, requirements)
    copy_tree(ROOT / 'src', app / 'src')  # System-Python ROS and D-Bus workers.
    copy_tree(ui, app / 'frontend/dist')
    (app / 'systemd').mkdir()
    shutil.copy2(Path(__file__).parent / 'xr-lerobot.service.in', app / 'systemd')
    for name in ('trainer', 'collector', 'leader-joint-semantics', 'source', 'vlm-assets',
                 'official-runtime.example'):
        (app / 'config').mkdir(exist_ok=True)
        shutil.copy2(ROOT / 'config' / (name + '.json'), app / 'config')
    if (ROOT / 'config/leader-urdf').is_dir():
        copy_tree(ROOT / 'config/leader-urdf', app / 'config/leader-urdf')
    copy_tree(ROOT / 'assets/capture-voice', app / 'assets/capture-voice')
    for helper in ('ros', 'native'):
        copy_tree(ROOT / 'tools' / helper, app / 'tools' / helper)
    # Runtime subprocess scripts and their imports. Fleet/data migration helpers
    # and experimental tools are separate from the installed program.
    for name in ('active_state_processor', 'act_workflow', 'dataset_stats', 'driver_bridge', 'export_demonstrations',
                 'import_dataset_archive',
                 'jetson_inference_service', 'jetson_install', 'jetson_policy_bridge',
                 'live_policy_worker', 'metrics_to_tb', 'ml_runtime', 'ml_worker',
                 'official_dataset_validate', 'official_ml_worker', 'official_policy_worker',
                 'official_runtime_probe', 'official_session_runtime', 'official_stop', 'official_worker',
                 'prepare_vla', 'probe_ml', 'smolvla_worker'):
        shutil.copy2(ROOT / 'tools' / (name + '.py'), app / 'tools')
    if profile == 'trainer':
        vendor = ROOT / 'vendor/xr_arm_reference'
        copy_tree(vendor, app / 'vendor/xr_arm_reference')
        script = ('from xr_lerobot.leader.native import build; from pathlib import Path; '
                  'import sys,shutil; shutil.copy2(build(Path(sys.argv[1])), Path(sys.argv[2]))')
        # Native adapter is only used by trainer. Its signed copy is loaded
        # directly in releases, without a compiler or write access at runtime.
        run(sys.executable, '-c', script, app, app / 'tools/native/leader.so',
            env={**os.environ, 'PYTHONPATH': str(ROOT / 'src')})
        shutil.rmtree(app / 'var')


def build_addon(stage, arch, profile, scratch):
    wheels = stage / 'wheels'
    wheels.mkdir()
    vendor = ROOT / 'vendor/lerobot'
    required = json.loads((ROOT / 'config/source.json').read_text())['commit']
    actual = subprocess.check_output(['git', '-C', vendor, 'rev-parse', required + '^{commit}'], text=True).strip()
    if actual != required:
        raise ValueError('找不到锁定的 LeRobot 上游提交')
    source = scratch / 'lerobot'
    source.mkdir()
    with subprocess.Popen(['git', '-C', vendor, 'archive', required], stdout=subprocess.PIPE) as process:
        with tarfile.open(fileobj=process.stdout, mode='r|') as archive:
            archive.extractall(source, filter='data')
        if process.wait():
            raise RuntimeError('无法导出锁定的 LeRobot 源码')
    project_wheel(source, wheels)
    index = {'cpu': 'https://download.pytorch.org/whl/cpu',
             'cuda': 'https://download.pytorch.org/whl/cu128'}.get(profile)
    requirements = lock_requirements(ML_LOCK[profile])
    # docopt upstream only publishes an sdist. Build its architecture-neutral
    # wheel here so an offline installer never needs build tools.
    source_only = ['docopt==0.6.2'] if 'docopt==0.6.2' in requirements else []
    if source_only:
        run(sys.executable, '-m', 'pip', 'wheel', '--no-deps', '--wheel-dir', wheels, *source_only)
    wheel_download(wheels, arch, [r for r in requirements if r not in source_only], index)


def seal(stage, output, key, metadata):
    manifest = describe(metadata, stage)
    (stage / MANIFEST).write_bytes(canonical(manifest))
    run('openssl', 'pkeyutl', '-sign', '-rawin', '-inkey', key, '-in', stage / MANIFEST, '-out', stage / SIGNATURE)
    temporary = output.with_suffix('.tmp')
    try:
        with tarfile.open(temporary, 'w:gz', compresslevel=1) as archive:
            for name in (MANIFEST, SIGNATURE, *manifest['files']):
                archive.add(stage / name, arcname=name, recursive=False)
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    output.with_suffix(output.suffix + '.sha256').write_text(f'{digest(output)}  {output.name}\n')
    print(output, manifest['build_id'], flush=True)


def build_installer(output, signing_key):
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        for name in ('xr_bundle.py', 'xr_install.py', 'xr_fleet.py', 'xr_ros_release.py'):
            shutil.copy2(Path(__file__).parent / name, directory)
        (directory / '__main__.py').write_text('from xr_install import main\nraise SystemExit(main())\n')
        zipapp.create_archive(directory, output / 'xr-install', interpreter='/usr/bin/env python3')
    installer = output / 'xr-install'
    run('openssl', 'pkeyutl', '-sign', '-rawin', '-inkey', signing_key, '-in', installer,
        '-out', output / 'xr-install.sig')
    (output / 'xr-install.sha256').write_text(f'{digest(installer)}  {installer.name}\n')

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', required=True)
    parser.add_argument('--arch', choices=PROFILES, action='append', required=True)
    parser.add_argument('--signing-key', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--addon', choices=ML_LOCK, action='append', default=[])
    parser.add_argument('--addons-only', action='store_true')
    args = parser.parse_args()
    if sys.version_info[:2] != (3, 12) or not VERSION.fullmatch(args.version):
        parser.error('请使用 Python 3.12 与明确的发布版本')
    if 'amd64' in args.arch and ARCH.get(platform.machine()) != 'amd64' and not args.addons_only:
        parser.error('amd64 示教适配器需要在 amd64 本机编译')
    if args.addons_only and not args.addon:
        parser.error('--addons-only 需要指定至少一个 --addon')
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    ui = ROOT / 'frontend/dist'
    if not args.addons_only:
        run('npm', 'ci', '--prefix', ROOT / 'frontend')
        run('npm', 'run', 'build', '--prefix', ROOT / 'frontend')
    for arch in dict.fromkeys(args.arch):
        profiles = ([] if args.addons_only else [PROFILES[arch][0]]) + list(
            dict.fromkeys(profile for profile in args.addon if profile in PROFILES[arch]))
        for profile in profiles:
            with tempfile.TemporaryDirectory(prefix='xr-make-', dir=output) as temp:
                scratch = Path(temp)
                stage = scratch / 'payload'
                stage.mkdir()
                base = profile not in ML_LOCK
                if base:
                    build_base(stage, arch, profile, scratch, ui)
                else:
                    build_addon(stage, arch, profile, scratch)
                seal(stage, output / f'xr-lerobot-{args.version}-{arch}-{profile}.tar.gz', args.signing_key,
                     {'version': args.version, 'arch': arch, 'profile': profile,
                      'source_revision': revision, 'python': '3.12', 'os': 'ubuntu-24.04'})
    build_installer(output, args.signing_key)


if __name__ == '__main__':
    main()
