#!/usr/bin/env python3
"""Install, upgrade and roll back signed LeRobot releases."""
import argparse
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
import platform
import re
import shutil
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import HTTPSHandler, ProxyHandler, build_opener

from xr_bundle import ARCH, MANIFEST, PROFILES, SCHEMA, ReleaseError, canonical, digest, verify_archive

SERVICE = 'xr-lerobot.service'
ACTIVE_STATES = ('RUNNING', 'QUEUED', 'VALIDATING', 'RECORDING', 'FINALIZING', 'TRANSFERRING',
                 'RECEIVING', 'VERIFYING', 'IMPORTING', 'PULLING', 'SEALING')


class Busy(ReleaseError):
    pass


def command(*args, output=False, timeout=60):
    result = subprocess.run([str(a) for a in args], check=True, timeout=timeout,
                            text=True, capture_output=output)
    return result.stdout.strip() if output else None


def document(path):
    return json.loads(path.read_text())


def atomic_write(path, data, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def switch(pointer, target):
    if target is None:
        pointer.unlink(missing_ok=True)
        return
    temporary = pointer.with_suffix('.next')
    temporary.unlink(missing_ok=True)
    temporary.symlink_to(target, target_is_directory=True)
    temporary.replace(pointer)


@contextmanager
def exclusive(path):
    with path.open('a+b') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Busy('设备正在处理其他请求或安装') from exc
        yield


def check_platform(meta, role):
    values = dict(line.split('=', 1) for line in Path('/etc/os-release').read_text().splitlines() if '=' in line)
    if values['ID'].strip('"') != 'ubuntu' or values['VERSION_ID'].strip('"') != '24.04':
        raise ReleaseError('此版本支持 Ubuntu 24.04 或该版本的 systemd WSL')
    arch = ARCH.get(platform.machine())
    if sys.version_info[:2] != (3, 12) or meta['arch'] != arch:
        raise ReleaseError(f'需要 Python 3.12 与匹配的架构，当前为 {arch}')
    if PROFILES[arch][0] != role or meta['profile'] != role:
        raise ReleaseError('安装包和设备角色不匹配')
    programs = ('openssl', 'systemctl', 'ip') + (('ffmpeg',) if role == 'collector' else ())
    for program in programs:
        if not shutil.which(program):
            raise ReleaseError(f'系统缺少 {program}')


def request(config, path, certificate=None):
    port = config.get('peer_port', 8094) if certificate else config.get('port', 8092)
    handlers = [ProxyHandler({})]
    scheme = 'http'
    if certificate:
        context = ssl.create_default_context(cafile=str(certificate))
        context.check_hostname = False  # The existing paired certificate is pinned.
        handlers.append(HTTPSHandler(context=context))
        scheme = 'https'
    with build_opener(*handlers).open(f'{scheme}://127.0.0.1:{port}{path}', timeout=5) as r:
        return r.read()


def read_api(config, endpoint, certificate=None):
    return json.loads(request(config, '/api/v1/' + endpoint, certificate))


def systemd(role, *args, change=False, output=False):
    if role == 'trainer':
        prefix = ['systemctl', '--user']
    else:
        prefix = ['sudo', '-n', '/usr/bin/systemctl'] if change and os.geteuid() else ['systemctl']
    return command(*prefix, *args, output=output)


def active_database(state):
    path = state / 'db/platform.sqlite3'
    if not path.is_file():
        return False
    with sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=5) as db:
        for kind, value in db.execute("SELECT kind,value FROM objects WHERE kind IN ('job','follow-execution')"):
            record = json.loads(value)
            if record.get('deleted_at'):
                continue
            states = ACTIVE_STATES if kind == 'job' else ('STARTING', 'ACTIVE', 'STOPPING')
            if record.get('state') in states:
                return True
    return False


def driver(contract_root):
    import shlex
    setup = Path(os.environ.get('XR_GATEWAY_SETUP', '/opt/xrlab/ros2/current/ros2/setup.bash'))
    if not setup.is_file():
        raise ReleaseError('缺少官方网关 ROS 环境；请设置 XR_GATEWAY_SETUP')
    shell = ('source /opt/ros/jazzy/setup.bash && source /opt/wlab/robot/setup.bash && source '
             + shlex.quote(str(setup)) + ' && RMW_IMPLEMENTATION=rmw_zenoh_cpp ROS_DOMAIN_ID=0 /usr/bin/python3 '
             + shlex.quote(str(contract_root / 'tools/driver_bridge.py')) + ' snapshot')
    data = json.loads(command('/bin/bash', '-c', shell, output=True, timeout=12))
    state = data['state']
    if data['contract']['calibration_sha256'] != state.get('calibration_sha256'):
        raise ReleaseError('整机磁盘标定与驱动已加载标定不同')
    return state


def check_native(root, idle):
    for unit in ('application.service', 'xr-body-gateway.service'):
        if command('systemctl', 'is-active', unit, output=True) != 'active':
            raise ReleaseError(f'整机缺少运行中的 {unit}')
    if not Path('/opt/ros/jazzy/setup.bash').is_file():
        raise ReleaseError('整机缺少系统 ROS2 Jazzy')
    state = driver(root)
    if state.get('contract_version') != 3 or state.get('backend') != 'vendor_ros':
        raise ReleaseError('整机官方网关接口不符合要求')
    if idle:
        commands = state.get('active_commands')
        if (not isinstance(commands, dict) or not {'left', 'right'} <= commands.keys()
                or not isinstance(state.get('held_joints'), list) or not isinstance(state.get('held_grippers'), list)):
            raise ReleaseError('无法确认整机当前运动与保持状态')
        if any(commands.values()) or state['held_joints'] or state['held_grippers']:
            raise Busy('整机有活动指令或受力保持')


def require_idle(config, state, old_root, managed):
    if active_database(state):
        raise Busy('设备有进行中的任务或跟随会话')
    if old_root is not None:
        if managed:
            status = read_api(config, 'service/upgrade-readiness')
            if not status.get('interlock'):
                raise ReleaseError('运行实例缺少升级互锁')
            if not status['ready']:
                raise Busy('设备忙 ' + ', '.join(status['blockers']))
    if config['role'] == 'collector':
        with build_opener(ProxyHandler({})).open('http://127.0.0.1:8088/api/lift/status', timeout=5) as resp:
            if json.load(resp).get('busy') is not False:
                raise Busy('整机升降正在运动或状态未确认')


def install_wheels(app, wheel_dir, name):
    env = app / name
    command(sys.executable, '-m', 'venv', '--without-pip', env)
    wheel_files = sorted(wheel_dir.glob('*.whl'))
    if not wheel_files:
        raise ReleaseError('依赖包没有 wheel')
    pip = [sys.executable, '-m', 'pip', '--isolated', '--python', env, '--disable-pip-version-check']
    command(*pip, 'install', '--no-index', '--no-deps', *wheel_files, timeout=900)
    command(*pip, 'check', timeout=60)


def verify_live(app, config, state, old_instance=None):
    meta = document(app / MANIFEST)
    health = read_api(config, 'health')
    wired_only = config['role'] == 'trainer' and config.get('ros_direct_wired') is True
    pinned = health if wired_only else read_api(config, 'health', state / 'identity/cert.pem')
    identity = document(state / 'identity/identity.json')['device_id']
    if Path(read_api(config, 'settings')['paths']['root']).resolve() != app.resolve():
        raise ReleaseError('运行进程仍指向其他版本目录')
    keys = ('device_id', 'service_instance', 'role', 'release_version', 'build_id')
    if not health['ok'] or not pinned['ok'] or any(health[k] != pinned[k] for k in keys):
        raise ReleaseError('HTTP 与设备 TLS 通道身份不一致')
    if (health['device_id'] != identity or health['role'] != config['role']
            or health['release_version'] != meta['version'] or health['build_id'] != meta['build_id']
            or health['service_instance'] == old_instance):
        raise ReleaseError('运行实例未加载目标版本')
    prefix = 'app/frontend/dist/'
    for filename, expected in meta['files'].items():
        if filename.startswith(prefix):
            relative = filename.removeprefix(prefix)
            path = '/' if relative == 'index.html' else '/' + relative
            if sha256(request(config, path)).hexdigest() != expected:
                raise ReleaseError(f'线上网页资源校验失败 {path}')
    return {key: health[key] for key in keys}


def wait_live(app, config, state, previous):
    deadline = time.monotonic() + 35
    error = '服务没有响应'
    while time.monotonic() < deadline:
        try:
            return verify_live(app, config, state, previous)
        except (OSError, ValueError, KeyError, ReleaseError) as exc:
            error = str(exc)
            time.sleep(.5)
    raise ReleaseError(error)


def unit_value(value):
    return json.dumps(str(value).replace('%', '%%'), ensure_ascii=False)


def unit_body(prefix, role, adopt):
    app = prefix / 'current/app'
    if any(ord(char) < 32 for char in str(app)):
        raise ReleaseError('安装目录不能包含控制字符')
    user = ''
    if role == 'collector':
        import pwd
        if os.geteuid() == 0:
            raise ReleaseError('请以整机的运行用户启动安装器，由 sudo 仅安装和重启 systemd 服务')
        user = 'User=' + pwd.getpwuid(os.geteuid()).pw_name + '\n'
    paths = [app / '.venv-agent/bin/xr-lerobot', 'serve', '--root', app]
    legacy = 'Environment=' + unit_value('XR_LEROBOT_ADOPT_ROOT=' + str(adopt)) + '\n' if adopt else ''
    return (app / 'systemd/xr-lerobot.service.in').read_text().format(
        user=user, working_directory=str(app).replace('%','%%'), command=' '.join(unit_value(path) for path in paths),
        admission=unit_value('XR_LEROBOT_MAINTENANCE_LOCK=' + str(prefix/'admission.lock')), legacy=legacy,
        runtime_path=unit_value('PATH=' + str(app/'.venv-agent/bin')
                                + ':/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'),
        wanted_by='default.target' if role=='trainer' else 'multi-user.target').encode()


def unit_file(role):
    parent = Path.home()/'.config/systemd/user' if role == 'trainer' else Path('/etc/systemd/system')
    return parent / SERVICE


def write_unit(role, text):
    path = unit_file(role)
    if role == 'trainer':
        atomic_write(path, text, 0o644)
    else:
        with tempfile.NamedTemporaryFile() as instance:
            instance.write(text)
            instance.flush()
            command('sudo', '-n', '/usr/bin/install', '-m', '0644', instance.name, path)
    systemd(role, 'daemon-reload', change=True)


def slot_meta(slot):
    return document(slot / 'app' / MANIFEST)


def check_slot(slot, meta):
    if slot_meta(slot) != meta or any(digest(slot / name) != expected for name, expected in meta['files'].items()):
        raise ReleaseError('本地版本文件与签名清单不一致')


def service_status(prefix, settings):
    current = prefix / 'current'
    if (prefix / 'activation.json').is_file():
        return {'result': 'interrupted', 'reason': '请重新运行上次安装命令以恢复切换'}
    if not current.is_symlink():
        return {'installed': None, 'running': None}
    meta = slot_meta(current.resolve())
    config = document(Path(settings['config']))
    try:
        health = read_api(config, 'health')
        running = {key: health[key] for key in ('release_version', 'build_id', 'device_id')}
    except (OSError, ValueError, KeyError):
        running = None
    return {'role': config['role'], 'installed': meta['version'], 'installed_build': meta['build_id'],
            'running': running, 'previous': settings.get('previous')}


def choose_settings(args, prefix, role):
    existing = prefix / 'install.json'
    if existing.is_file():
        settings = document(existing)
        if settings['role'] != role:
            raise ReleaseError('不能在升级中改变设备角色')
        return settings
    adopt = args.adopt_root.resolve() if args.adopt_root else None
    config, state = (adopt / 'config/local.json', adopt / 'var') if adopt else (
        prefix / 'config/local.json', prefix / 'state')
    return {'role': role, 'config': str(config.resolve()), 'state': str(state.resolve()),
            'adopt': str(adopt) if adopt else None, 'previous': None}


def prepare_slot(prefix, files, meta, settings, addon, previous):
    base = meta['build_id']
    old_ml = previous / 'app/.venv-lerobot' if previous else None
    if old_ml is None and settings['adopt']:
        old_ml = Path(settings['adopt']) / '.venv-lerobot'
    if old_ml is not None and not (old_ml / 'bin/python').is_file():
        old_ml = None
    addon_file, addon_meta = addon if addon else (None, None)
    if addon_meta:
        profiles = ('collector-ml',) if meta['profile'] == 'collector' else ('cpu', 'cuda')
        if (addon_meta['profile'] not in profiles or addon_meta['arch'] != meta['arch']
                or addon_meta['version'] != meta['version'] or addon_meta['source_revision'] != meta['source_revision']):
            raise ReleaseError('选装依赖与基础包角色、架构或版本不匹配')
        base += '-' + addon_meta['build_id'][:20]
    elif old_ml is not None:
        base += '-carry-' + sha256(os.fsencode(old_ml.resolve())).hexdigest()[:16]
    slot = prefix / 'versions' / base
    if (slot / 'complete').is_file():
        check_slot(slot, meta)
        return slot
    if slot.exists():
        raise ReleaseError('存在未完成的版本目录，请使用另一发布版本或清理该目录')
    files.replace(slot)  # venv scripts must be generated at the final paths.
    app = slot / 'app'
    try:
        (app / MANIFEST).write_bytes(canonical(meta))
        install_wheels(app, slot / 'wheels', '.venv-agent')
        if settings['role'] == 'trainer':
            env = app / '.venv-agent'
            media = list(env.glob('lib/python3.12/site-packages/imageio_ffmpeg/binaries/ffmpeg-*'))
            if len(media) != 1:
                raise ReleaseError('安装包中的 FFmpeg 不完整')
            (env / 'bin/ffmpeg').symlink_to(media[0])
            command(env / 'bin/ffmpeg', '-version', output=True)
        if addon_file:
            install_wheels(app, addon_file / 'wheels', '.venv-lerobot')
        elif old_ml is not None:
            (app / '.venv-lerobot').symlink_to(old_ml.resolve(), target_is_directory=True)
        if addon_file or old_ml is not None:
            python = app / '.venv-lerobot/bin/python'
            try:
                command(python, app / 'tools/probe_ml.py', output=True, timeout=180)
            except (subprocess.SubprocessError, OSError) as exc:
                raise ReleaseError('已有机器学习能力与候选程序不兼容，请提供匹配的 --addon') from exc
        (app / 'var').symlink_to(settings['state'], target_is_directory=True)
        (app / 'config/local.json').symlink_to(settings['config'])
        (slot / 'complete').touch()
        return slot
    except BaseException:
        shutil.rmtree(slot)
        raise


def activate(prefix, settings, candidate, previous):
    role = settings['role']
    config = document(Path(settings['config']))
    state = Path(settings['state'])
    adopt = Path(settings['adopt']) if settings['adopt'] else None
    managed = previous is not None
    runtime_root = previous / 'app' if managed else adopt
    source = candidate / 'app'
    if adopt and not managed:
        state_name = systemd(role, 'show', SERVICE, '-p', 'ActiveState', '--value', output=True)
        if state_name not in ('inactive', 'failed'):
            raise Busy('旧版服务没有升级互锁。请在维护窗口确认空闲并停止旧服务后继续接管')
        if not (state / 'identity/identity.json').is_file() or not (state / 'identity/cert.pem').is_file():
            raise ReleaseError('待接管目录缺少持久设备身份')
    if role == 'collector':
        check_native(source, idle=True)
    require_idle(config, state, runtime_root if managed else None, managed)
    old_info = read_api(config, 'health') if managed else None
    if old_info and (old_info['role'] != role or old_info['device_id'] !=
                     document(state / 'identity/identity.json')['device_id']):
        raise ReleaseError('本机服务与待接管数据身份不同')
    existing = unit_file(role)
    failed_unit = prefix / 'failed-fresh-unit'
    failed_fresh = (failed_unit.is_file() and existing.is_file()
                    and failed_unit.read_text() == digest(existing))
    if runtime_root:
        actual = systemd(role, 'show', SERVICE, '-p', 'WorkingDirectory', '--value', output=True)
        if Path(actual).resolve() != runtime_root.resolve():
            raise ReleaseError('正在运行的服务路径与安装记录不一致')
    else:
        installed = systemd(role, 'show', SERVICE, '-p', 'LoadState', '--value', output=True)
        if installed != 'not-found' and not failed_fresh:
            raise ReleaseError('发现已有服务，请明确指定 --adopt-root')
    prior_unit = existing.read_bytes() if existing.exists() and not failed_fresh else None
    if adopt and not managed and prior_unit is None:
        fragment = systemd(role, 'show', SERVICE, '-p', 'FragmentPath', '--value', output=True)
        if not fragment or not Path(fragment).is_file():
            raise ReleaseError('找不到原 systemd 服务文件以备回滚')
        prior_unit = Path(fragment).read_bytes()
    previous_instance = old_info['service_instance'] if old_info else None
    recovery = prefix / 'first-unit'
    if not managed and prior_unit:
        atomic_write(recovery, prior_unit)
    pointer = prefix / 'current'
    pending = prefix / 'activation.json'
    next_settings = {**settings, 'previous': previous.name if previous else ('legacy' if adopt else None)}
    atomic_write(pending, canonical({'settings':next_settings, 'candidate':candidate.name,
                                    'old_slot':previous.name if previous else None,
                                    'old_instance':previous_instance}))
    try:
        switch(pointer, candidate)
        if not managed:
            write_unit(role, unit_body(prefix, role, adopt))
            effective = systemd(role, 'show', SERVICE, '-p', 'WorkingDirectory', '--value', output=True)
            if Path(effective).resolve() != source.resolve():
                raise ReleaseError('systemd drop-in 覆盖了安装路径，请先核对现有服务')
        systemd(role, 'restart', SERVICE, change=True)
        checked = wait_live(source, config, state, previous_instance)
        if not managed and not adopt:
            systemd(role, 'enable', SERVICE, change=True)
        atomic_write(prefix / 'install.json', canonical(next_settings))
        failed_unit.unlink(missing_ok=True)
        pending.unlink()
    except BaseException:
        switch(pointer, previous)
        if not managed:
            if prior_unit:
                write_unit(role, prior_unit)
            else:
                systemd(role, 'stop', SERVICE, change=True)
                if role == 'trainer':
                    existing.unlink(missing_ok=True)
                    systemd(role, 'daemon-reload', change=True)
                elif existing.is_file():
                    atomic_write(failed_unit, digest(existing).encode())
        if runtime_root:
            systemd(role, 'restart', SERVICE, change=True)
        pending.unlink(missing_ok=True)
        raise
    return checked


def reconcile_activation(prefix):
    pending = prefix / 'activation.json'
    if not pending.exists():
        return
    transaction = document(pending)
    settings = transaction['settings']
    config = document(Path(settings['config']))
    state = Path(settings['state'])
    role = settings['role']
    candidate = prefix / 'versions' / transaction['candidate']
    old = prefix / 'versions' / transaction['old_slot'] if transaction['old_slot'] else None
    adopt = Path(settings['adopt']) if settings['adopt'] else None
    pointer = prefix / 'current'
    with exclusive(prefix / 'admission.lock'):
        try:
            checked = verify_live(candidate / 'app', config, state, transaction['old_instance'])
        except (OSError, ValueError, KeyError, ReleaseError):
            checked = None
        if checked and pointer.resolve() == candidate:
            if old is None and adopt is None:
                systemd(role, 'enable', SERVICE, change=True)
            atomic_write(prefix / 'install.json', canonical(settings))
            pending.unlink()
            return
        try:
            live = read_api(config, 'health')
        except OSError:
            live = {}
        original_running = bool(live and live.get('service_instance') == transaction['old_instance'])
        if not original_running:
            if role == 'collector':
                check_native(candidate / 'app', idle=True)
            running = candidate / 'app' if live else None
            require_idle(config, state, running, bool(running))
        switch(pointer, old)
        if not old:
            original = prefix / 'first-unit'
            if adopt and original.is_file():
                write_unit(role, original.read_bytes())
            else:
                systemd(role, 'stop', SERVICE, change=True)
                unit = unit_file(role)
                if unit.exists():
                    atomic_write(prefix / 'failed-fresh-unit', digest(unit).encode())
        if (old or adopt) and not original_running:
            systemd(role, 'restart', SERVICE, change=True)
        pending.unlink()


def install(args, prefix, settings, role):
    if not args.bundle or not args.trust_key:
        raise ReleaseError('需要安装包和独立分发的 --trust-key')
    current = prefix / 'current'
    previous = current.resolve() if current.is_symlink() else None
    if args.action == 'upgrade' and previous is None and not settings['adopt']:
        raise ReleaseError('设备没有已安装版本，请使用 install 或指定 --adopt-root')
    (prefix / 'versions').mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.stage-', dir=prefix) as tmp:
        staging = Path(tmp)
        payload = staging / 'base'
        meta = verify_archive(args.bundle, args.trust_key, payload, schema=SCHEMA)
        check_platform(meta, role)
        addon = None
        if args.addon:
            ml = staging / 'addon'
            addon = (ml, verify_archive(args.addon, args.trust_key, ml, schema=SCHEMA))
        config_path = Path(settings['config'])
        if not config_path.exists():
            if settings['adopt']:
                raise ReleaseError('找不到需要接管的设备配置')
            config = document(payload / 'app/config' / f'{role}.json')
            config.pop('host', None)
            if args.interface:
                config['discovery_interface'] = args.interface
            if args.guard_home_ros_setup:
                setup = args.guard_home_ros_setup.resolve()
                if role != 'collector' or not setup.is_file():
                    raise ReleaseError('需指定整机外部 ROS 工作空间的 setup.bash')
                config['guard_home_ros_setup'] = str(setup)
                config['gateway_ros_setup'] = str(setup)
            atomic_write(config_path, canonical(config))
        if document(config_path)['role'] != role:
            raise ReleaseError('持久配置角色不匹配')
        state = Path(settings['state'])
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        if active_database(state) and (previous is None or slot_meta(previous)['build_id'] != meta['build_id'] or addon):
            raise Busy('设备有进行中的任务或跟随会话')
        slot = prepare_slot(prefix, payload, meta, settings, addon, previous)
        if slot == previous:
            return {'result': 'already-installed', **verify_live(slot / 'app', document(config_path), Path(settings['state']))}
        with exclusive(prefix / 'admission.lock'):
            result = activate(prefix, settings, slot, previous)
        return {'result': 'installed', **result}


def rollback(prefix, settings):
    selected = settings.get('previous')
    current = prefix / 'current'
    if not selected or not current.is_symlink():
        raise ReleaseError('没有可回滚的上一版')
    old = current.resolve()
    with exclusive(prefix / 'admission.lock'):
        if selected != 'legacy':
            target = prefix / 'versions' / selected
            if not (target / 'complete').is_file():
                raise ReleaseError('上一版安装目录不完整')
            check_slot(target, slot_meta(target))
            return {'result': 'rolled-back', **activate(prefix, settings, target, old)}
        role = settings['role']
        config = document(Path(settings['config']))
        require_idle(config, Path(settings['state']), old / 'app', True)
        if role == 'collector':
            check_native(old / 'app', idle=True)
        try:
            write_unit(role, (prefix / 'first-unit').read_bytes())
            systemd(role, 'restart', SERVICE, change=True)
            for _ in range(25):
                try:
                    health = read_api(config, 'health')
                    if health['role'] == role and health['device_id'] == document(
                            Path(settings['state']) / 'identity/identity.json')['device_id'] and not health.get('build_id'):
                        break
                except (OSError, ValueError, KeyError):
                    pass
                time.sleep(.5)
            else:
                raise ReleaseError('原服务未恢复')
        except BaseException:
            write_unit(role, unit_body(prefix, role, Path(settings['adopt'])))
            systemd(role, 'restart', SERVICE, change=True)
            raise
        switch(current, None)
        settings['previous'] = None
        atomic_write(prefix / 'install.json', canonical(settings))
        return {'result': 'rolled-back', 'running': 'legacy', 'device_id': health['device_id']}


def main():
    if len(sys.argv) > 1 and sys.argv[1] == 'fleet':
        from xr_fleet import main as fleet
        return fleet(sys.argv[2:])
    parser = argparse.ArgumentParser(description=__doc__, epilog='fleet --help 查看内网批量安装')
    parser.add_argument('action', choices=('check','install','upgrade','status','rollback'))
    parser.add_argument('bundle', type=Path, nargs='?')
    parser.add_argument('--trust-key', type=Path)
    parser.add_argument('--addon', type=Path)
    parser.add_argument('--role', choices=('trainer', 'collector'))
    parser.add_argument('--prefix', type=Path, default=Path.home()/'.local/share/xr-lerobot')
    parser.add_argument('--adopt-root', type=Path)
    parser.add_argument('--interface')
    parser.add_argument('--guard-home-ros-setup', type=Path)
    parser.add_argument('--component', choices=('lerobot', 'ros2'), default='lerobot')
    parser.add_argument('--device-config', type=Path)
    parser.add_argument('--observe-only', action='store_true')
    parser.add_argument('--supported', action='store_true')
    args = parser.parse_args()
    if args.component == 'ros2':
        from xr_ros_release import run_cli
        return run_cli(args)
    if args.device_config or args.observe_only or args.supported:
        parser.error('整机驱动选项需要 --component ros2')
    prefix = args.prefix.resolve()
    try:
        settings_file = prefix / 'install.json'
        settings = document(settings_file) if settings_file.exists() else {}
        role = args.role or settings.get('role')
        if args.action == 'status':
            result = service_status(prefix, settings)
        elif args.action == 'check':
            if not args.bundle or not args.trust_key:
                raise ReleaseError('需要安装包和 --trust-key')
            meta = verify_archive(args.bundle, args.trust_key, schema=SCHEMA)
            check_platform(meta, role or meta['profile'])
            result = {key: meta[key] for key in ('version', 'arch', 'profile', 'build_id')}
        else:
            prefix.mkdir(parents=True, exist_ok=True)
            with exclusive(prefix / 'install.lock'):
                reconcile_activation(prefix)
                if not role and settings_file.exists():
                    role = document(settings_file)['role']
                if not role:
                    raise ReleaseError('首次安装必须指定 --role')
                settings = choose_settings(args, prefix, role)
                result = rollback(prefix, settings) if args.action == 'rollback' else install(args, prefix, settings, role)
        print(json.dumps(result, ensure_ascii=False))
    except Busy as exc:
        print(json.dumps({'result': 'busy', 'reason': str(exc)}, ensure_ascii=False))
        return 3
    except (OSError, RuntimeError, ValueError, KeyError, sqlite3.Error, subprocess.SubprocessError) as exc:
        print(json.dumps({'result': 'failed', 'reason': str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
