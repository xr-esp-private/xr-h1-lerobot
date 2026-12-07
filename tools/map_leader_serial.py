"""Standalone Linux USB-position mapping; never opens a serial device."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

ALIASES = ("ttyMasterCANL", "ttyMasterCANR")
RULE_NAME = "99-xr-leader-serial.rules"
LEADER_USB = ('2e88', '4603')


def inventory(sys_tty=Path('/sys/class/tty'), dev_root=Path('/dev')):
    devices = []
    for entry in sorted(sys_tty.iterdir()):
        if not entry.name.startswith(('ttyACM', 'ttyUSB')):
            continue
        device = (entry / 'device').resolve()
        ancestors = (device, *device.parents)
        interface = next((p.name for p in ancestors
                          if re.fullmatch(r'\d+-[\d.]+:\d+\.\d+', p.name)), None)
        usb = next((p for p in ancestors if (p / 'idVendor').is_file()), None)
        if not interface or usb is None:
            continue
        def read(name):
            path = usb / name
            return path.read_text().strip() if path.exists() else ''
        devices.append(dict(node=str(dev_root / entry.name), interface=interface,
                            vid=read('idVendor'), pid=read('idProduct'),
                            serial=read('serial')))
    return devices


def render(devices, left, right):
    selected = []
    for node in (left, right):
        resolved = str(Path(node).resolve())
        match = next((d for d in devices if d['node'] == resolved), None)
        if match is None:
            raise ValueError(f'未识别到 USB 串口：{node}；先用 --list 查看')
        selected.append(match)
    if selected[0]['node'] == selected[1]['node']:
        raise ValueError('左右臂不能使用同一个串口')
    lines = ['# USB-position mapping; moving the hub or swapping its ports requires remapping.']
    for alias, device in zip(ALIASES, selected):
        # udev parent keys in one rule must all match the SAME ancestor.
        # Interface KERNELS and USB-device ATTRS therefore need separate rules.
        marker = '.XR_' + alias
        lines.append(f'SUBSYSTEM=="tty", KERNELS=="{device["interface"]}", '
                     f'ENV{{{marker}}}="1"')
        lines.append(f'SUBSYSTEM=="tty", ENV{{{marker}}}=="1", '
                     f'ATTRS{{idVendor}}=="{device["vid"]}", '
                     f'ATTRS{{idProduct}}=="{device["pid"]}", '
                     f'SYMLINK+="{alias}", GROUP="dialout", MODE="0660"')
    return '\n'.join(lines) + '\n'


def is_alias_rule(line):
    return not line.lstrip().startswith('#') and any(
        re.search(r'\b' + alias + r'\b', line) for alias in ALIASES)


def install(content, rules_dir, replace_existing=False):
    target = rules_dir / RULE_NAME
    edits = {}
    for path in sorted(rules_dir.glob('*.rules')):
        if path == target:
            continue
        old = path.read_text()
        logical = []
        for line in old.splitlines(keepends=True):
            logical.append(line)
            if not line.rstrip().endswith('\\'):
                if len(logical) > 1 and is_alias_rule(''.join(logical)):
                    raise ValueError(f'旧映射包含续行，请先人工处理：{path}；未修改任何规则')
                logical = []
        if logical and is_alias_rule(''.join(logical)):
            raise ValueError(f'旧映射包含未完成续行，请先人工处理：{path}；未修改任何规则')
        if any(is_alias_rule(line) for line in old.splitlines()):
            edits[path] = ''.join(line for line in old.splitlines(keepends=True)
                                  if not is_alias_rule(line))
    if edits and not replace_existing:
        raise ValueError('存在旧映射规则：' + ', '.join(str(p) for p in edits)
                         + '；核对后加 --replace-existing 备份并移除其中的左右示教映射行')
    edits[target] = content
    # Non-.rules backups are ignored by udev. Preserve unrelated rules in each file.
    stamp = str(time.time_ns())
    for path in edits:
        if path.exists():
            backup = path.with_name(path.name + '.' + stamp + '.bak')
            shutil.copy2(path, backup)
            print('备份：', backup)
    for path, value in edits.items():
        temp = path.with_name(path.name + '.' + stamp + '.tmp')
        temp.write_text(value)
        temp.chmod(0o644)
        temp.replace(path)
    return target


def device_key(device):
    return tuple(device.get(k, '') for k in ('interface', 'vid', 'pid', 'serial'))


def wizard(scan=inventory, ask=input):
    """Identify physical sides by insertion order, never by tty number."""
    print('左右串口绑定向导。请先停止示教/采集并承托双臂。按 Ctrl+C 随时退出。')
    def leaders():
        return [d for d in scan() if (d['vid'], d['pid']) == LEADER_USB]
    while True:
        ask('第1步：拔掉左右两臂的 USB（Hub 可以保留），然后按回车。')
        if not leaders():
            break
        print('仍检测到示教 USB，请将两侧都拔掉后重试。')
    while True:
        ask('第2步：只插入左臂 USB，右臂保持拔出，然后按回车。')
        devices = leaders()
        if len(devices) == 1:
            left = devices[0]
            print('已识别左臂。保持左臂连接，不要移动 Hub 或交换插口。')
            break
        print('未检测到左臂，请检查连接后重试。' if not devices
              else '检测到多个示教 USB，无法确定左臂。请只保留左臂后重试。')
    while True:
        ask('第3步：保持左臂连接，再插入右臂 USB，然后按回车。')
        devices = leaders()
        left_now = [d for d in devices if device_key(d) == device_key(left)]
        if not left_now:
            print('左臂连接已消失或 USB 位置改变。请恢复左臂原连接；无法恢复时按 Ctrl+C 重来。')
            continue
        new = [d for d in devices if device_key(d) != device_key(left)]
        if len(devices) == 2 and len(left_now) == 1 and len(new) == 1:
            print('已识别右臂，左右确认完成。')
            return devices, left_now[0], new[0]
        print('尚未检测到右臂，请检查连接后重试。' if not new
              else '检测到多余示教 USB，请只保留左右两臂后重试。')


def apply_selected(left_key, right_key):
    """Fixed two-device operation, shared by CLI and the root-owned web helper."""
    if tuple(left_key) == tuple(right_key):
        raise ValueError('左右臂不能使用同一个设备')
    # Re-enumerate before modifying rules; tty numbers can change after reconnect.
    current = inventory()
    if {device_key(d) for d in current if (d['vid'], d['pid']) == LEADER_USB} != {
            tuple(left_key), tuple(right_key)}:
        raise ValueError('设备连接发生变化，未修改规则。请重新运行向导。')
    selected = []
    for expected in (left_key, right_key):
        matches = [d for d in current if device_key(d) == tuple(expected)]
        if len(matches) != 1:
            raise ValueError('设备连接不明确，未修改规则。请重新运行向导。')
        selected.append(matches[0])
    left, right = selected
    content = render(current, left['node'], right['node'])
    target = install(content, Path('/etc/udev/rules.d'), replace_existing=True)
    subprocess.run(['udevadm', 'control', '--reload-rules'], check=True, timeout=3)
    # Only these two tty devices; udev changes aliases/permissions, no serial I/O.
    for device in (left, right):
        subprocess.run(['udevadm', 'trigger', '--action=change',
                        '/sys/class/tty/' + Path(device['node']).name], check=True, timeout=3)
    subprocess.run(['udevadm', 'settle', '--timeout=5'], check=True, timeout=6)
    for alias, device in zip(ALIASES, (left, right)):
        path = Path('/dev') / alias
        if not path.exists() or path.resolve() != Path(device['node']).resolve():
            raise ValueError(f'规则已保存到 {target}，但 {alias} 未正确生效；请勿开始示教。')
    return {'left':left, 'right':right, 'rules_file':str(target)}


def run_wizard():
    if os.geteuid() != 0:
        raise ValueError('请使用 sudo python3 ' + str(Path(__file__).resolve())
                         + ' 启动自动绑定向导，无需填写任何串口号。')
    _, left, right = wizard()
    apply_selected(device_key(left), device_key(right))
    print('绑定成功：左臂 → /dev/ttyMasterCANL；右臂 → /dev/ttyMasterCANR。')
    print('请刷新网页串口列表。以后保持 Hub 和左右 USB 插口不变；换口后重新运行本向导。')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--list', action='store_true', help='只读列出串口和 USB 路径')
    parser.add_argument('--wizard', action='store_true', help='按先左后右插入引导自动绑定（默认）')
    parser.add_argument('--left', help='物理左示教臂的 /dev/ttyACM* 或稳定链接')
    parser.add_argument('--right', help='物理右示教臂的串口')
    parser.add_argument('--output', type=Path, help='仅保存规则到文件')
    parser.add_argument('--install', action='store_true', help='安装规则并 reload；需 sudo')
    parser.add_argument('--replace-existing', action='store_true', help='备份并移除旧左右别名规则行')
    args = parser.parse_args()
    if sys.platform != 'linux':
        parser.error('请在连接示教 USB 的 Linux 电脑上运行')
    if args.wizard or len(sys.argv) == 1:
        if any((args.list, args.left, args.right, args.output, args.install, args.replace_existing)):
            parser.error('向导不需要其他参数，只需 sudo python3 ' + str(Path(__file__).name))
        try:
            run_wizard()
        except KeyboardInterrupt:
            parser.exit(130, '\n已退出绑定向导。\n')
        except (ValueError, OSError, EOFError, subprocess.SubprocessError) as exc:
            parser.exit(1, str(exc) + '\n')
        return
    devices = inventory()
    if args.list or not (args.left or args.right):
        for device in devices:
            print('{node}  USB={interface}  VID:PID={vid}:{pid}  serial={serial}'.format(**device))
        if not devices:
            print('未发现 USB 串口；映射规则无法修复 USB 过流或未枚举的问题。')
        if not (args.left or args.right):
            return
    if not args.left or not args.right:
        parser.error('--left 和 --right 必须同时指定')
    if args.output and args.install:
        parser.error('--output 与 --install 只能选一个')
    if args.replace_existing and not args.install:
        parser.error('--replace-existing 仅用于 --install')
    try:
        content = render(devices, args.left, args.right)
        print(content, end='')
        if args.install:
            if os.geteuid() != 0:
                raise ValueError('--install 需要 sudo；不加该参数可预览')
            target = install(content, Path('/etc/udev/rules.d'), args.replace_existing)
            subprocess.run(['udevadm', 'control', '--reload-rules'], check=True)
            print('已安装：', target)
            print('规则在设备下次插入时生效。请先停止示教并承托双臂，再重新插拔 USB。')
        elif args.output:
            args.output.write_text(content)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, str(exc) + '\n')


if __name__ == '__main__':
    main()
