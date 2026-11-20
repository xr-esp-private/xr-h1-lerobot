"""Root-owned H1 ROS 2 release slots and guarded systemd cutover."""
from contextlib import ExitStack
import json
import os
import platform
import pwd
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

from xr_bundle import ARCH, MANIFEST, ROS_SCHEMA, ReleaseError, canonical, digest, verify_archive
from xr_install import Busy, atomic_write, command, document, exclusive, switch

PREFIX = Path('/opt/xrlab/ros2')
SYSTEMD = Path('/etc/systemd/system')
CALIBRATION = Path('/etc/xr-arm/arm-calibration.json')
DEVICE = Path('/etc/xrlab/device.json')
CONFIG = Path('/etc/xrlab/robot-config.json')
DBUS_RULE = Path('/etc/dbus-1/system.d/com.xiaorgeek.XrArm.Driver1.conf')
POLKIT_RULE = Path('/etc/polkit-1/rules.d/49-xr-arm-console.rules')
DRIVER = 'xr-arm-driver.service'
CONSOLE = 'xr-arm-console.service'
GATEWAY = 'xr-body-gateway.service'
LEROBOT = 'xr-lerobot.service'
OBSERVING = ('xr-arm-can.service', DRIVER, GATEWAY, CONSOLE)
OPERATING = (*OBSERVING, 'xr-bodycontrol.service', 'xr-vendor-base.service')
GAMEPAD = 'xr-arm-gamepad.service'
CALIBRATION_UNITS = ('xr-arm-calibration-apply.service', 'xr-arm-calibration-rollback.service')
NATIVE = (*OPERATING, GAMEPAD, *CALIBRATION_UNITS)
VENDOR = ('x1.service', 'base_tracking.service', 'application.service')
GROUP = (*NATIVE, *VENDOR, LEROBOT)
DRIVER_PATH = 'ros2/lib/xr_arm_driver/xr_arm_driverd'
CONSOLE_PATH = 'ros2/share/xr_arm_console/web/static/console-vue'
BUS = 'com.xiaorgeek.XrArm.Driver1'
BUS_PATH = '/com/xiaorgeek/XrArm/Driver1'
ROS_SETUP = Path('/opt/ros/jazzy/setup.bash')
FACTORY_SETUP = Path('/opt/wlab/robot/setup.bash')
ENABLED = ('enabled', 'disabled', 'static', 'not-found', '')


def system(*args, output=False):
    return command('/usr/bin/systemctl', *args, output=output)


def property_of(unit, key):
    return system('show', unit, '-p', key, '--value', output=True)


def unit_state(unit):
    return {'active': property_of(unit, 'ActiveState'),
            'enabled': property_of(unit, 'UnitFileState'),
            'load': property_of(unit, 'LoadState')}


def vendor_gate(unit):
    return SYSTEMD / (unit + '.d') / '99-xr-install-vendor-gate.conf'


def system_files():
    return (CONFIG, DEVICE, DBUS_RULE, POLKIT_RULE,
            *(SYSTEMD/unit for unit in NATIVE),
            *(SYSTEMD/(unit+'.d') for unit in NATIVE),
            *(vendor_gate(unit) for unit in VENDOR))


def http(port, path):
    url = f'http://127.0.0.1:{port}{path}'
    with build_opener(ProxyHandler({})).open(url, timeout=5) as response:
        return response.read()


def lerobot_health():
    if json.loads(http(8092, '/api/v1/health')).get('ok') is not True:
        raise ReleaseError('LeRobot 健康检查失败')


def driver_state():
    wire = command('/usr/bin/busctl', '--system', '--json=short', 'call',
                   BUS, BUS_PATH, BUS, 'GetState', output=True, timeout=6)
    return json.loads(json.loads(wire)['data'][0])


def idle_state(state):
    commands = state.get('active_commands')
    held_joints, held_grippers = state.get('held_joints'), state.get('held_grippers')
    if (not isinstance(commands, dict) or set(commands) != {'left', 'right'}
            or not isinstance(held_joints, list) or not isinstance(held_grippers, list)):
        raise ReleaseError('无法确认 Driver1 活动指令与保持状态')
    if any(commands.values()) or held_joints or held_grippers:
        raise Busy('驱动有活动指令或受力保持')


def interlock(stack, states):
    """Hold the running LeRobot admission lock across native stop and verification."""
    if states[LEROBOT]['active'] == 'active':
        pid = int(property_of(LEROBOT, 'MainPID'))
        if not pid:
            raise ReleaseError('无法确定 LeRobot 进程')
        env = dict(item.split(b'=', 1) for item in Path(f'/proc/{pid}/environ').read_bytes().split(b'\0')
                   if b'=' in item)
        lock = env.get(b'XR_LEROBOT_MAINTENANCE_LOCK')
        if not lock or not Path(os.fsdecode(lock)).is_file():
            raise ReleaseError('LeRobot 未配置切换互锁，请在空闲维护窗口先停止该服务')
        stack.enter_context(exclusive(Path(os.fsdecode(lock))))
        readiness = json.loads(http(8092, '/api/v1/service/upgrade-readiness'))
        if not readiness.get('interlock'):
            raise ReleaseError('LeRobot 当前实例没有切换互锁')
        if not readiness.get('ready'):
            raise Busy('LeRobot 正忙 ' + ', '.join(readiness['blockers']))
    if states[DRIVER]['active'] == 'active':
        idle_state(driver_state())
    if states[CONSOLE]['active'] == 'active':
        if json.loads(http(8088, '/api/lift/status')).get('busy') is not False:
            raise Busy('升降正在运行或无法确认状态')


def target_prerequisites():
    values = dict(line.split('=', 1) for line in Path('/etc/os-release').read_text().splitlines() if '=' in line)
    if (values['ID'].strip('"') != 'ubuntu' or values['VERSION_ID'].strip('"') != '24.04'
            or ARCH.get(platform.machine()) != 'arm64'):
        raise ReleaseError('本版 ROS2 包用于原厂 H1 的 Ubuntu 24.04 ARM64')
    pwd.getpwnam('wlab')
    for path in (ROS_SETUP, FACTORY_SETUP):
        if not path.is_file():
            raise ReleaseError(f'缺少系统前置环境 {path}')
    if property_of('hardware.service', 'LoadState') != 'loaded':
        raise ReleaseError('缺少原厂 hardware.service')


def verify_slot_runtime(slot):
    """Validate loaders and ROS lookup from a clean shell before touching systemd."""
    shell = r'''
set -e
source /opt/ros/jazzy/setup.bash
source "$1/ros2/setup.bash"
test "$(ros2 pkg prefix xr_arm_console)" = "$1/ros2"
test "$(ros2 pkg prefix xr_motion_guard)" = "$1/ros2"
ldd "$1/ros2/lib/xr_arm_driver/xr_arm_driverd"
python3 -c 'import flask, gi, numpy, rclpy, yaml; from xr_arm_msgs.msg import ArmStatus'
'''
    output = command('/usr/bin/env', '-i', 'PATH=/usr/bin:/bin', 'LANG=C.UTF-8',
                     '/bin/bash', '--noprofile', '--norc', '-c', shell, 'xr-check', slot,
                     output=True, timeout=60)
    if 'not found' in output:
        raise ReleaseError('Driver1 共享库缺失\n' + output)


def config_for(slot, overlay, output, *, observe=False):
    value = document(overlay)
    if value.get('product') != 'xr-aih1':
        raise ReleaseError('台账产品必须为 xr-aih1')
    command('/usr/bin/python3', slot/'tools/xr-config', 'resolve', '--root', slot,
            '--product', 'xr-aih1', '--overlay', overlay, '--output', output, output=True)
    if observe:
        # The gateway derives its lift command permission from this file.
        config = document(output)
        for module in config['modules'].values():
            if module['mode'] == 'control':
                module['mode'] = 'observe'
            operations = module.get('operations', {})
            for name, mode in operations.items():
                if mode == 'control':
                    operations[name] = 'observe'
        atomic_write(output, canonical(config), 0o644)


def erase(path):
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        raise ReleaseError(f'不能替换特殊系统文件 {path}')


def copy_saved(source, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    command('/bin/cp', '-a', '--', source, dest)


def snapshot(folder, states, previous, executable):
    for index, path in enumerate(system_files()):
        if path.exists() or path.is_symlink():
            copy_saved(path, folder/'backup'/str(index))
    value = {'states': states, 'previous': previous, 'driver_executable': executable,
             'saved_paths': [str(p) for p in system_files()]}
    atomic_write(folder/'snapshot.json', canonical(value))
    return value


def restore_files(folder):
    record = document(folder/'snapshot.json')
    paths = system_files()
    if record['saved_paths'] != [str(p) for p in paths]:
        raise ReleaseError('恢复记录与受管理的系统路径不匹配')
    for index, target in enumerate(paths):
        source = folder/'backup'/str(index)
        erase(target)
        if source.exists() or source.is_symlink():
            copy_saved(source, target)
    return record


def reload_units():
    system('daemon-reload')
    command('/usr/bin/busctl', '--system', 'call', 'org.freedesktop.DBus', '/org/freedesktop/DBus',
            'org.freedesktop.DBus', 'ReloadConfig', timeout=10)


def renderer(text, root, config, observe=None):
    text = text.replace('/opt/xrlab/ros2/', str(root/'ros2')+'/')
    text = text.replace('/usr/libexec/xrlab/xr-arm-calibrationctl', str(root/'integration/xr-arm-calibrationctl'))
    text = text.replace(str(CONFIG), str(config))
    if observe is not None:
        text = text.replace(str(CALIBRATION), str(observe/'arm-calibration.json'))
        text = text.replace('/var/lib/xrlab/data', str(observe/'data'))
        text = text.replace('/var/lib/xr-arm/calibration', str(observe/'calibration'))
        text = text.replace('--host 0.0.0.0', '--host 127.0.0.1')
        text = text.replace('ROS_DOMAIN_ID=0', 'ROS_DOMAIN_ID=213')
        text = text.replace('[Service]\n',
                            '[Service]\nEnvironment=ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST\n'
                            'Environment=ROS_DOMAIN_ID=213\n', 1)
    return text.encode()


def write_integration(slot, transaction, overlay, observe):
    root = PREFIX/'current'
    config = transaction/'robot-config.json' if observe else CONFIG
    if not observe:
        atomic_write(DEVICE, overlay.read_bytes(), 0o644)
        atomic_write(CONFIG, (transaction/'robot-config.json').read_bytes(), 0o644)
    for name in NATIVE:
        erase(SYSTEMD/(name+'.d'))
        template = (slot/'integration/systemd'/name).read_text()
        if observe and name not in OBSERVING:
            template = template.replace('[Unit]\n',
                f'[Unit]\nConditionPathExists={observe}/enable-control\n', 1)
        atomic_write(SYSTEMD/name, renderer(template, root, config, observe), 0o644)
    for name in VENDOR:
        gate = '[Unit]\nConditionPathExists=/run/xrlab-vendor-recovery\n'
        atomic_write(vendor_gate(name), gate.encode(), 0o644)
    atomic_write(DBUS_RULE, (slot/'integration/dbus'/DBUS_RULE.name).read_bytes(), 0o644)
    atomic_write(POLKIT_RULE, (slot/'integration/polkit'/POLKIT_RULE.name).read_bytes(), 0o644)
    reload_units()


def stop_loaded(states, names):
    targets = [name for name in names if states[name]['load'] == 'loaded']
    if targets:
        system('stop', *targets)


def enable_loaded(names, verb):
    targets = [unit for unit in names if property_of(unit, 'LoadState') == 'loaded'
               and property_of(unit, 'UnitFileState') not in ('static', 'disabled' if verb=='disable' else 'enabled')]
    if targets:
        system(verb, *targets)


def observe_state(state, pilot):
    idle_state(state)
    if state.get('contract_version') != 3 or state.get('stream_protocol') != 1:
        raise ReleaseError('Driver1 不符合当前 LeRobot 的执行流合同')
    if pilot and (state.get('mode') != 'observe_only' or state.get('calibration', {}).get('command_ready') is not False):
        raise ReleaseError('Driver1 未进入预期的无标定观察模式')
    for key, count in (('joints', 14), ('grippers', 2)):
        samples = state.get(key) or []
        if len(samples) != count or any(sample.get('valid') is not True for sample in samples):
            raise ReleaseError(f'Driver1 未取得 {count} 项 {key} 有效反馈')


def driver_exe(pid=None):
    if pid is None:
        pid = int(property_of(DRIVER, 'MainPID'))
    return str(Path(f'/proc/{pid}/exe').resolve(strict=True)) if pid else None


def check_live(slot, pilot):
    wanted = OBSERVING if pilot else (*OPERATING, GAMEPAD)
    for unit in wanted:
        if property_of(unit, 'ActiveState') != 'active':
            raise ReleaseError(f'未运行 {unit}')
        if property_of(unit, 'FragmentPath') != str(SYSTEMD/unit):
            raise ReleaseError(f'实际加载的单元不匹配 {unit}')
        if property_of(unit, 'DropInPaths'):
            raise ReleaseError(f'检测到意外的单元覆盖 {unit}')
    for unit in (CONSOLE, GATEWAY) if pilot else (CONSOLE, GATEWAY, 'xr-vendor-base.service'):
        if str(PREFIX/'current/ros2/setup.bash') not in property_of(unit, 'ExecStart'):
            raise ReleaseError(f'未从签名包启动 {unit}')
    if driver_exe() != str(slot/DRIVER_PATH):
        raise ReleaseError('Driver1 仍在使用其他运行目录')
    if any(property_of(name, 'ActiveState') == 'active' for name in VENDOR):
        raise ReleaseError('原厂冲突服务处于运行状态')
    if pilot and any(property_of(name, 'ActiveState') == 'active'
                     for name in (*[unit for unit in NATIVE if unit not in OBSERVING], LEROBOT)):
        raise ReleaseError('观察验收期间仍有整机或上层控制来源')
    first = driver_state()
    observe_state(first, pilot)
    time.sleep(.25)
    latest = driver_state()
    observe_state(latest, pilot)
    if not isinstance(first.get('sequence'), int) or latest.get('sequence', -1) <= first['sequence']:
        raise ReleaseError('关节反馈未持续刷新')
    json.loads(http(8088, '/api/status'))
    index = slot/CONSOLE_PATH/'index.html'
    expected = index.read_bytes()
    if http(8088, '/') != expected:
        raise ReleaseError('8088 实际网页与签名包不一致')
    assets = re.findall(rb'(?:href|src)="(/static/console-vue/[^"]+)"', expected)
    if not assets:
        raise ReleaseError('签名网页缺少控制台资源入口')
    for path in assets:
        relative = path.decode().removeprefix('/static/console-vue/')
        if http(8088, path.decode()) != (slot/CONSOLE_PATH/relative).read_bytes():
            raise ReleaseError('8088 实际网页资源与签名包不一致')
    return {'mode':latest['mode'], 'driver_executable':driver_exe(),
            'stream_protocol':latest['stream_protocol'], 'joints':14, 'grippers':2, 'motion_sent':False}


def wait_for(probe):
    error = None
    for _ in range(12):
        try:
            return probe()
        except (OSError, ValueError, KeyError, ReleaseError, subprocess.SubprocessError) as exc:
            error = exc
            time.sleep(.5)
    raise ReleaseError(str(error))


def restore(transaction):
    previous = document(transaction/'snapshot.json')
    states = {unit:unit_state(unit) for unit in GROUP}
    stop_loaded(states, (LEROBOT, *NATIVE))
    enable_loaded(NATIVE, 'disable')
    switch(PREFIX/'current', Path(previous['previous']['slot']) if previous['previous'] else None)
    record = restore_files(transaction)
    reload_units()
    for unit in GROUP:
        state = record['states'][unit]
        if state['load'] == 'loaded' and state['enabled'] in ('enabled', 'disabled'):
            enable_loaded((unit,), 'enable' if state['enabled']=='enabled' else 'disable')
    active = [name for name in (*NATIVE, *VENDOR) if record['states'][name]['active'] == 'active']
    if active:
        system('start', *active)
    if record['states'][DRIVER]['active'] == 'active':
        def healthy():
            idle_state(driver_state())
            if driver_exe() != record['driver_executable']:
                raise ReleaseError('旧 Driver1 可执行文件未恢复')
            if record['states'][CONSOLE]['active'] == 'active':
                json.loads(http(8088,'/api/status'))
        wait_for(healthy)
    if record['states'][LEROBOT]['active'] == 'active':
        system('start', LEROBOT)
        wait_for(lerobot_health)
    if record['previous']:
        atomic_write(PREFIX/'active.json', canonical(record['previous']))
    else:
        (PREFIX/'active.json').unlink(missing_ok=True)
    (PREFIX/'pending.json').unlink(missing_ok=True)


def stage_archive(args, temp):
    if not args.bundle or not args.trust_key:
        raise ReleaseError('需要 ROS2 安装包和 --trust-key')
    candidate = temp/'candidate'
    meta = verify_archive(args.bundle, args.trust_key, candidate, schema=ROS_SCHEMA)
    verify_slot_runtime(candidate)
    return candidate, meta


def activate(args, previous):
    with tempfile.TemporaryDirectory(prefix='.stage-', dir=PREFIX) as name:
        candidate, meta = stage_archive(args, Path(name))
        overlay = args.device_config or DEVICE
        if not overlay.is_file():
            raise ReleaseError('首次安装需要本机 --device-config')
        pilot = args.observe_only or bool(previous and previous['observe_only'])
        if not pilot and not CALIBRATION.is_file():
            raise ReleaseError('未找到本机标定。只读首装请使用 --observe-only')
        states = {unit:unit_state(unit) for unit in GROUP}
        if any(item['enabled'] not in ENABLED or item['active'] not in ('active','inactive','failed')
               for item in states.values()):
            raise ReleaseError('存在未支持的单元启用状态或服务正在变化')
        if any(states[name]['active']=='active' for name in VENDOR):
            raise Busy('原厂控制服务处于运行状态，请先现场确认空闲并停用')
        if Path('/run/xrlab-vendor-recovery').exists():
            raise ReleaseError('原厂恢复标志仍存在')
        slot = PREFIX/'versions'/meta['build_id']
        if slot.exists():
            if document(slot/MANIFEST) != meta or any(digest(slot/file) != sha for file,sha in meta['files'].items()):
                raise ReleaseError('已有版本目录内容与签名包不一致')
        else:
            slot.parent.mkdir(exist_ok=True)
            candidate.rename(slot)
            atomic_write(slot/MANIFEST, canonical(meta), 0o644)
        verify_slot_runtime(slot)
        with ExitStack() as stack:
            interlock(stack, states)
            log_root = PREFIX/'transactions'
            log_root.mkdir(exist_ok=True)
            transaction = Path(tempfile.mkdtemp(prefix='switch-', dir=log_root))
            config_for(slot, overlay, transaction/'robot-config.json', observe=pilot)
            observe = None
            if pilot:
                # Runtime state lives under the transaction. The original files
                # are never hidden from the legacy service or altered on disk.
                transaction.chmod(0o755)
                (transaction/'robot-config.json').chmod(0o644)
                observe = transaction/'observe'
                user = pwd.getpwnam('wlab')
                observe.mkdir(mode=0o755)
                for child in ('data/calibration', 'data/navigation', 'calibration/history'):
                    directory = observe/child
                    directory.mkdir(parents=True, exist_ok=True)
                    for path in (directory, directory.parent):
                        os.chown(path,user.pw_uid,user.pw_gid)
                # ProtectSystem=strict permits writing only the state paths for
                # the console; calibration file remains absent.
            snapshot(transaction, states, previous, driver_exe() if states[DRIVER]['active']=='active' else None)
            if pilot and (transaction/'backup').exists():
                (transaction/'backup').chmod(0o700)
            atomic_write(PREFIX/'pending.json', canonical({'transaction':str(transaction)}))
            try:
                stop_loaded(states, (LEROBOT, GAMEPAD, CONSOLE, GATEWAY, 'xr-vendor-base.service',
                                     'xr-bodycontrol.service', DRIVER, 'xr-arm-can.service'))
                enable_loaded((*NATIVE, *VENDOR, *((LEROBOT,) if pilot else ())), 'disable')
                switch(PREFIX/'current', slot)
                write_integration(slot, transaction, overlay, observe)
                active = OBSERVING if pilot else (*OPERATING, GAMEPAD)
                system('start', *active)
                result = wait_for(lambda:check_live(slot, pilot))
                if not pilot:
                    system('enable', *active)
                    if states[LEROBOT]['active']=='active':
                        system('start', LEROBOT)
                        wait_for(lerobot_health)
                receipt = {'slot':str(slot), 'transaction':str(transaction), 'version':meta['version'],
                           'build_id':meta['build_id'], 'observe_only':pilot}
                atomic_write(PREFIX/'active.json', canonical(receipt), 0o644)
                (PREFIX/'pending.json').unlink()
                return {**receipt, **result, 'result':'installed'}
            except BaseException:
                # If restoration also fails, keep pending.json and the original
                # snapshot for operator-assisted rollback.
                restore(transaction)
                raise


def run_cli(args):
    try:
        if args.addon or args.role or args.adopt_root or args.interface or args.guard_home_ros_setup:
            raise ReleaseError('LeRobot 安装选项不能用于 ROS2 驱动包')
        if args.action == 'status':
            path = PREFIX/'active.json'
            pid = int(property_of(DRIVER, 'MainPID'))
            result = {'component':'ros2','release':document(path) if path.is_file() else None,
                      'driver_pid':pid,'pending':(PREFIX/'pending.json').exists()}
            try:
                result['driver_executable'] = driver_exe(pid)
            except (PermissionError, FileNotFoundError):
                result['driver_executable'] = None
        elif args.action == 'check':
            target_prerequisites()
            with tempfile.TemporaryDirectory(prefix='xr-ros-check-') as folder:
                slot, meta = stage_archive(args, Path(folder))
                if args.device_config:
                    config_for(slot, args.device_config, Path(folder)/'resolved.json', observe=args.observe_only)
            result = {k:meta[k] for k in ('schema','version','arch','profile','build_id')}
        else:
            if not args.supported:
                raise ReleaseError('驱动切换前必须获得现场机械臂支撑确认 --supported')
            if os.geteuid() != 0:
                raise ReleaseError('安装整机系统文件需要设备管理员权限')
            target_prerequisites()
            PREFIX.mkdir(mode=0o755, parents=True, exist_ok=True)
            with exclusive(PREFIX/'install.lock'):
                active, pending = PREFIX/'active.json', PREFIX/'pending.json'
                previous = document(active) if active.is_file() else None
                if args.action == 'rollback':
                    record = document(pending if pending.is_file() else active)
                    transaction = Path(record['transaction']).resolve(strict=True)
                    if transaction.parent != PREFIX/'transactions':
                        raise ReleaseError('回滚目录不属于安装器')
                    states = {name:unit_state(name) for name in GROUP}
                    with ExitStack() as locks:
                        interlock(locks, states)
                        restore(transaction)
                    result = {'component':'ros2','result':'rolled-back',
                              'driver_executable':driver_exe(),'motion_sent':False}
                else:
                    if pending.is_file():
                        raise ReleaseError('有未完成的驱动切换，请先在现场确认后回滚')
                    if (args.action == 'upgrade') != bool(previous):
                        raise ReleaseError('首次使用 install，已有托管版本使用 upgrade')
                    result = activate(args, previous)
        print(json.dumps(result, ensure_ascii=False))
    except Busy as exc:
        print(json.dumps({'result':'busy','reason':str(exc)}, ensure_ascii=False))
        return 3
    except (OSError,RuntimeError,ValueError,KeyError,subprocess.SubprocessError) as exc:
        print(json.dumps({'result':'failed','reason':str(exc)}, ensure_ascii=False))
        return 1
    return 0
