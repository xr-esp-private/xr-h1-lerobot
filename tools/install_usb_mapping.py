"""Install the narrow USB-mapping helper and workstation device permissions."""
import argparse
import grp
import os
from pathlib import Path
import pwd
import re
import runpy
import stat
import shutil
import subprocess


def units(user, uid):
    if not re.fullmatch(r'[a-z_][a-z0-9_-]*[$]?', user) or uid <= 0:
        raise ValueError('请指定运行示教网页的普通 Linux 用户')
    socket_unit = f'''[Unit]
Description=XR teaching USB mapping socket
[Socket]
ListenStream=/run/xr-leader-usb.sock
SocketUser={user}
SocketMode=0600
Accept=yes
MaxConnections=4
[Install]
WantedBy=sockets.target
'''
    service_unit = f'''[Unit]
Description=XR teaching USB mapping helper
[Service]
Type=exec
ExecStart=/usr/bin/python3 -I /usr/local/lib/xr-leader-usb/leader_usb_helper.py --uid {uid}
StandardInput=socket
StandardOutput=journal
StandardError=journal
User=root
UMask=0077
Environment=PATH=/usr/sbin:/usr/bin:/sbin:/bin
NoNewPrivileges=true
ProtectHome=true
ProtectSystem=full
ReadWritePaths=/etc/udev/rules.d
PrivateTmp=true
TimeoutStartSec=18
RuntimeMaxSec=18
TimeoutStopSec=1
KillMode=control-group
'''
    return socket_unit, service_unit



# One workbench user owns these specific teaching adapters. This also grants
# existing systemd user managers access immediately, without restarting sessions.
PERMISSIONS_RULE = '99-z-xr-leader-permissions.rules'


def configure_serial_permissions(user, rules_dir=Path('/etc/udev/rules.d'),
                                 sys_tty=Path('/sys/class/tty'), dev_root=Path('/dev')):
    # Reuse the same account validation as the socket installer before root edits.
    units(user.pw_name, user.pw_uid)
    group = grp.getgrnam('dialout')
    if user.pw_gid != group.gr_gid and user.pw_name not in group.gr_mem:
        subprocess.run(['usermod', '-a', '-G', 'dialout', user.pw_name], check=True)
    rules_dir.mkdir(parents=True, exist_ok=True)
    rule = rules_dir / PERMISSIONS_RULE
    if rule.is_symlink():
        raise ValueError('串口权限规则不得是符号链接')
    rule.write_text('# XR teaching adapters: access for the configured workbench user.\n'
                    'SUBSYSTEM=="tty", ATTRS{idVendor}=="2e88", ATTRS{idProduct}=="4603", '
                    f'OWNER="{user.pw_name}", GROUP="dialout", MODE="0660"\n')
    os.chown(rule, 0, 0)
    rule.chmod(0o644)
    subprocess.run(['udevadm', 'control', '--reload-rules'], check=True)
    mapping = runpy.run_path(str(Path(__file__).with_name('map_leader_serial.py')))
    for device in mapping['inventory'](sys_tty, dev_root):
        if (device['vid'], device['pid']) != ('2e88', '4603'):
            continue
        node = Path(device['node'])
        if node.parent != dev_root or not re.fullmatch(r'tty(?:ACM|USB)\d+', node.name):
            raise ValueError('无效示教串口节点')
        try:
            # Do not open a serial device or trigger any protocol exchange.
            if not stat.S_ISCHR(node.lstat().st_mode):
                raise ValueError('示教串口节点不是字符设备')
            os.chown(node, user.pw_uid, group.gr_gid, follow_symlinks=False)
            os.chmod(node, 0o660, follow_symlinks=False)
        except FileNotFoundError:
            pass  # Unplugged while scanning; the rule applies on next insertion.
    print('示教串口权限已配置；已有用户服务无需注销或重启电脑。', flush=True)



AUDIO_PERMISSIONS_RULE = '99-z-xr-audio-permissions.rules'
AUDIO_NODE = r'(?:controlC\d+|pcmC\d+D\d+[pc]|hwC\d+D\d+|midiC\d+D\d+)'


def configure_audio_permissions(user, rules_dir=Path('/etc/udev/rules.d'),
                                sys_sound=Path('/sys/class/sound'), dev_root=Path('/dev/snd')):
    units(user.pw_name, user.pw_uid)
    group = grp.getgrnam('audio')
    if user.pw_gid != group.gr_gid and user.pw_name not in group.gr_mem:
        subprocess.run(['usermod', '-a', '-G', 'audio', user.pw_name], check=True)
    rules_dir.mkdir(parents=True, exist_ok=True)
    rule = rules_dir / AUDIO_PERMISSIONS_RULE
    if rule.is_symlink():
        raise ValueError('声卡权限规则不得是符号链接')
    rule.write_text('# XR USB audio: access for the configured workbench user.\n'
                    'SUBSYSTEM=="sound", ATTRS{idVendor}=="5852", ATTRS{idProduct}=="7103", '
                    f'OWNER="{user.pw_name}", GROUP="audio", MODE="0660"\n')
    os.chown(rule, 0, 0)
    rule.chmod(0o644)
    subprocess.run(['udevadm', 'control', '--reload-rules'], check=True)
    for entry in sys_sound.glob('*'):
        if not re.fullmatch(AUDIO_NODE, entry.name):
            continue
        device = entry.resolve()
        try:
            usb = next((p for p in (device, *device.parents) if (p/'idVendor').is_file()), None)
            if usb is None or ((usb/'idVendor').read_text().strip(),
                               (usb/'idProduct').read_text().strip()) != ('5852','7103'):
                continue
            node = dev_root / entry.name
            if not stat.S_ISCHR(node.lstat().st_mode):
                raise ValueError('声卡节点不是字符设备')
            # Permissions only: never open PCM streams, play or record audio.
            os.chown(node, user.pw_uid, group.gr_gid, follow_symlinks=False)
            os.chmod(node, 0o660, follow_symlinks=False)
        except FileNotFoundError:
            pass
    print('声卡权限已配置；XR USB 声卡无需注销或重启电脑即可使用。', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--user', default=os.environ.get('SUDO_USER'), help='网页服务所属用户')
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('请用 sudo 运行；只需初始化一次，随后在网页操作')
    if not args.user:
        parser.error('需要 --user 指定网页服务用户')
    user = pwd.getpwnam(args.user)
    socket_unit, service_unit = units(user.pw_name, user.pw_uid)
    configure_serial_permissions(user)
    configure_audio_permissions(user)
    dest = Path('/usr/local/lib/xr-leader-usb')
    if dest.resolve() != dest:
        parser.error('安装目录不得是符号链接')
    dest.mkdir(parents=True, exist_ok=True)
    os.chown(dest, 0, 0)
    dest.chmod(0o755)
    for name in ('leader_usb_helper.py', 'map_leader_serial.py'):
        path = dest / name
        if path.is_symlink():
            parser.error('安装文件不得是符号链接：' + str(path))
        temp = dest / (name + '.tmp')
        if temp.is_symlink():
            parser.error('临时安装文件不得是符号链接')
        shutil.copyfile(Path(__file__).with_name(name), temp)
        os.chown(temp, 0, 0)
        temp.chmod(0o644)
        temp.replace(path)
    for name, content in [('xr-leader-usb.socket', socket_unit),
                          ('xr-leader-usb@.service', service_unit)]:
        path = Path('/etc/systemd/system') / name
        if path.is_symlink():
            parser.error('服务文件不得是符号链接：' + str(path))
        path.write_text(content)
        os.chown(path, 0, 0)
        path.chmod(0o644)
    subprocess.run(['systemctl', 'daemon-reload'], check=True)
    subprocess.run(['systemctl', 'enable', '--now', 'xr-leader-usb.socket'], check=True)
    subprocess.run(['systemctl', 'restart', 'xr-leader-usb.socket'], check=True)
    print('网页 USB 绑定服务已启用；刷新示教工作台后按提示操作。已更新串口及声卡权限，未更改左右 USB 绑定。')


if __name__ == '__main__':
    main()
