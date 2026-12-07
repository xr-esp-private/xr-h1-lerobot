"""One-time root installation of the narrow web USB-mapping helper."""
import argparse
import os
from pathlib import Path
import pwd
import re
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
    print('网页 USB 绑定服务已启用；刷新示教工作台后按提示操作。未更改当前 USB 规则。')


if __name__ == '__main__':
    main()
