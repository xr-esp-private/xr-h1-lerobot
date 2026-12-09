"""Transactional in-place installer. Standard library only; never drives hardware."""
import argparse
import fcntl
import getpass
import grp
import json
import os
import pwd
from pathlib import Path
import shutil
import signal
import stat
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid

_sudo_password = None


def run(args, **kwargs):
    global _sudo_password
    args=[str(a) for a in args]
    secret=None
    if args[0]=='sudo':
        probe=subprocess.run(['sudo','-n','true'],start_new_session=True,capture_output=True)
        if probe.returncode==0:args=['sudo','-n',*args[1:]]
        else:
            if _sudo_password is None:_sudo_password=getpass.getpass('请输入本机 sudo 密码：')
            secret=(_sudo_password+'\n').encode()
            args=['sudo','-S','-p','',*args[1:]]
    capture=kwargs.pop('capture_output',False);timeout=kwargs.pop('timeout',None)
    if capture:kwargs.update(stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    if secret is not None:kwargs['stdin']=subprocess.PIPE
    process=subprocess.Popen(args,start_new_session=True,**kwargs)
    try:
        stdout,stderr=process.communicate(input=secret,timeout=timeout)
        if process.returncode:raise subprocess.CalledProcessError(process.returncode,args,stdout,stderr)
        return subprocess.CompletedProcess(args,process.returncode,stdout,stderr)
    except BaseException:
        try:os.killpg(process.pid,signal.SIGTERM)
        except ProcessLookupError:pass
        try:process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid,signal.SIGKILL);process.wait()
        # A failed parent must not leave pip/build descendants mutating snapshots.
        try:os.killpg(process.pid,signal.SIGKILL)
        except ProcessLookupError:pass
        raise


def clone(source, target):
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    run(['cp', '-a', '--reflink=auto', '--', source, target])


def size(path):
    return sum(p.stat().st_size for p in path.rglob('*') if p.is_file() and not p.is_symlink())


class Service:
    def __init__(self):
        self.unit = Path.home()/'.config/systemd/user/xr-lerobot.service'

    def command(self, *args, check=True):
        return subprocess.run(['systemctl','--user',*args], check=check, capture_output=True, text=True)

    def active(self):
        return self.command('is-active','xr-lerobot',check=False).returncode == 0

    def stop(self):
        loaded = self.command('show','xr-lerobot','-p','LoadState','--value',check=False)
        if loaded.stdout.strip() not in ('', 'not-found'):
            result = self.command('stop','xr-lerobot',check=False)
            if result.returncode:
                # A bad unit cannot be stopped, even when it has no processes.
                state = self.command('show','xr-lerobot','-p','ActiveState','-p','MainPID',
                                     '-p','ControlPID','-p','ControlGroup').stdout
                fields = dict(line.split('=',1) for line in state.splitlines() if '=' in line)
                if (fields.get('ActiveState') not in ('inactive','failed')
                        or fields.get('MainPID') != '0' or fields.get('ControlPID') != '0'
                        or fields.get('ControlGroup') != ''):
                    raise RuntimeError('无法确认网页服务进程已停止：'+state)
        if self.active():
            raise RuntimeError('网页服务未停止，未修改安装目录')

    def start(self):
        self.command('start','xr-lerobot')


def legacy_unit(original, dest, python):
    def quote(value):return '"'+str(value).replace('\\','\\\\').replace('"','\\"').replace('%','%%')+'"'
    directory=str(dest).replace('%','%%').replace('\\','\\\\').replace('\n',r'\n').replace('\r',r'\r').replace('\t',r'\t')
    replacement=[f'WorkingDirectory={directory}',
        f'ExecStart={quote(python)} -m xr_lerobot.cli serve --root {quote(dest)}',
        'Environment='+quote('H1_LEROBOT_VENV='+str(python.parent.parent))]
    if '[Service]' not in original:
        original='[Unit]\nDescription=XR H1\n[Service]\nRestart=on-failure\nTimeoutStopSec=30\nKillMode=control-group\nNoNewPrivileges=true\n[Install]\nWantedBy=default.target\n'
    lines=[];section='';skip=False
    for line in original.splitlines():
        if skip:skip=line.rstrip().endswith('\\');continue
        if line.startswith('['):
            if section=='[Service]':lines.extend(replacement)
            section=line.strip()
        if section=='[Service]' and line.split('=',1)[0].strip() in ('WorkingDirectory','ExecStart'):
            skip=line.rstrip().endswith('\\');continue
        lines.append(line)
    if section=='[Service]':lines.extend(replacement)
    return '\n'.join(lines)+'\n'


def wait_health(dest, receipt, device_id, timeout=40):
    working = subprocess.check_output(['systemctl','--user','show','xr-lerobot',
                                      '-p','WorkingDirectory','--value'],text=True).strip()
    if Path(working).resolve() != dest:
        raise RuntimeError('服务运行目录不是本次安装目录')
    config = json.loads((dest/'config/local.json').read_text())
    url = 'http://127.0.0.1:%s/api/v1/health' % config.get('port',8092)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        try:
            value = json.load(opener.open(url,timeout=2))
            if (value.get('ok') and value.get('release_version') == receipt['version']
                    and value.get('build_id') == receipt['build_id']
                    and (not device_id or value.get('device_id') == device_id)
                    and (value.get('source_root') == str(dest) or
                         receipt['version']=='v0.2.0' and value.get('source_root') is None)):
                return
        except (OSError, ValueError):
            pass
        time.sleep(1)
    raise RuntimeError('新版版本、身份或健康检查失败')


def install(package, dest, python, no_service=False, service=None, health=wait_health):
    package, dest = package.resolve(), dest.expanduser().absolute()
    python = python.expanduser().absolute()
    if dest.is_symlink() or dest == Path('/') or dest == Path.home():
        raise ValueError('安装目标不能是根目录、家目录或符号链接')
    dest = dest.parent.resolve()/dest.name
    dest.parent.mkdir(parents=True,exist_ok=True)
    existing = dest.exists()
    if existing and not (dest/'tools/setup.py').is_file():
        raise ValueError('目标不是已有 xr-h1-lerobot 安装，未覆盖')
    if existing and ((dest/'var').is_symlink() or os.path.ismount(dest/'var')):
        raise ValueError('var为外部链接或挂载点，请使用手动迁移；未停止服务')
    if existing:
        var=dest/'var'
        for p in var.rglob('*'):
            if p.is_symlink() and (os.path.isabs(os.readlink(p)) or not p.resolve().is_relative_to(var.resolve())):
                raise ValueError('var包含不能隔离回滚的外链：'+str(p))
            if p.is_dir() and os.path.ismount(p):
                raise ValueError('var包含外部挂载点：'+str(p))
        if (dest/'config').is_symlink() or (dest/'config/local.json').is_symlink():
            raise ValueError('本机配置为符号链接，请先改为普通文件')
    venv = python.parent.parent.resolve()
    if not (venv/'pyvenv.cfg').is_file() or dest.is_relative_to(venv) or venv.is_relative_to(dest):
        raise ValueError('官方虚拟环境路径无效或与安装目录嵌套')
    receipt = json.loads((package/'release.json').read_text())
    for name in ('tools/setup.py','tools/service.py','src/xr_lerobot/core.py'):
        if not (package/name).is_file():
            raise ValueError('安装包缺少 '+name)
    if (package/'var').exists() or (package/'config/local.json').exists():
        raise ValueError('安装包不应携带本机状态')
    token = uuid.uuid4().hex
    backup = dest.parent/'.xr-h1-backups'/dest.name/token
    env_backup = venv.parent/'.xr-h1-env-backups'/token/'environment'
    prepared = dest.parent/('.xr-h1-stage-'+token)
    service = service or Service()
    was_active = service.active()
    enabled = service.command('is-enabled','xr-lerobot',check=False).returncode == 0
    # Full snapshots include SQLite WAL, identity, calibration, and dependency files.
    required = (size(dest) if existing else 0)+size(package)
    if dest.parent.stat().st_dev == venv.parent.stat().st_dev:
        required += size(venv)
    if shutil.disk_usage(dest.parent).free < required+64*1024*1024:
        raise RuntimeError('磁盘空间不足以保存可回滚快照，未停止服务')
    if shutil.disk_usage(venv.parent).free < size(venv)+64*1024*1024:
        raise RuntimeError('官方环境所在磁盘不足以备份，未停止服务')
    backup.mkdir(parents=True,mode=0o700)
    unit_existed = service.unit.exists() or service.unit.is_symlink()
    if unit_existed:
        clone(service.unit,backup/'user.service')
    clone(package,prepared)
    moved = env_saved = switched = service_installed = False
    helper_saved = False
    helper = Path(__file__).resolve()
    try:
        print('停止已有网页服务…',flush=True)
        service.stop()
        print('备份官方环境和本机数据（支持时使用写时复制）…',flush=True)
        clone(venv,env_backup)
        env_saved = True
        if existing:
            # Keep every byte of the old tree for rollback; the new tree gets its own data copy.
            dest.rename(backup/'root')
            moved = True
            old = backup/'root'
            if (old/'var').exists():
                clone(old/'var',prepared/'var')
            for p in (old/'config').iterdir() if (old/'config').exists() else []:
                if p.name in {'locks','collector.json','trainer.json','source.json','ml-collector.txt','ml-trainer.txt','dataset-arm64.txt'}:
                    continue
                target = prepared/'config'/p.name
                if p.name == 'local.json' or not target.exists():
                    if target.exists(): target.unlink()
                    clone(p,target)
            for p in old.iterdir():
                if p.name not in {'var','config','src','tools','frontend','vendor','assets','docs','course','.github','release.json','install.sh','pyproject.toml','README.md','DEPLOY.md'} and not (prepared/p.name).exists():
                    clone(p,prepared/p.name)
        prepared.rename(dest)
        switched = True
        config_bytes = (dest/'config/local.json').read_bytes() if (dest/'config/local.json').exists() else None
        identity = dest/'var/identity/identity.json'
        device_id = json.loads(identity.read_text()).get('device_id') if identity.exists() else None
        print('在原路径安装新版…',flush=True)
        versions_code = "import importlib.metadata as m;print('|'.join(m.version(n) for n in ('torch','torchvision','lerobot')))"
        before = run([python,'-c',versions_code],capture_output=True,text=True).stdout.strip()
        run([python,dest/'tools/setup.py','--skip-ui'],cwd=dest)
        after = run([python,'-c',versions_code],capture_output=True,text=True).stdout.strip()
        if before != after:
            raise RuntimeError('官方torch/torchvision/lerobot版本发生变化')
        if config_bytes is not None:
            (dest/'config/local.json').write_bytes(config_bytes)
        if not no_service:
            run(['sudo','/usr/bin/python3',helper,'--helper-snapshot',token])
            helper_saved = True
            run(['sudo','/usr/bin/python3',dest/'tools/install_usb_mapping.py',
                 '--user',pwd.getpwuid(os.getuid()).pw_name])
            service_installed = True
            service_script=dest/'tools/service.py'
            if '--skip-usb-helper' in service_script.read_text():
                run([python,service_script,'install','--skip-usb-helper'],cwd=dest)
            else:
                # Legacy packages predate the split helper/configuration entry.
                service.unit.parent.mkdir(parents=True,exist_ok=True)
                old_unit=service.unit.read_text() if service.unit.exists() else ''
                with tempfile.TemporaryDirectory(prefix='.xr-unit-',dir=service.unit.parent) as folder:
                    temporary=Path(folder)/service.unit.name
                    temporary.write_text(legacy_unit(old_unit,dest,python))
                    run(['systemd-analyze','--user','verify','--man=no',temporary])
                    temporary.replace(service.unit)
                service.command('daemon-reload');service.command('enable','xr-lerobot');service.start()
            health(dest,receipt,device_id)
        (backup/'result.json').write_text(json.dumps({'state':'SUCCEEDED','root':str(dest),'environment_backup':str(env_backup),'release':receipt}))
        print('安装/升级完成：%s；回滚备份：%s' % (receipt['version'],backup),flush=True)
        return backup
    except BaseException as original:
        errors = []
        def attempt(fn):
            try: fn()
            except Exception as exc: errors.append(str(exc))
        attempt(service.stop)
        if helper_saved:
            attempt(lambda: run(['sudo','/usr/bin/python3',helper,'--helper-restore',token]))
        if switched:
            attempt(lambda: dest.rename(backup/'failed-root'))
        if moved:
            attempt(lambda: (backup/'root').rename(dest))
        if env_saved:
            failed = env_backup.parent/'failed-environment'
            attempt(lambda: venv.rename(failed))
            attempt(lambda: env_backup.rename(venv))
        if service_installed:
            attempt(lambda: service.command('disable','xr-lerobot',check=False))
            if unit_existed:
                def restore_unit():
                    if service.unit.exists() or service.unit.is_symlink():service.unit.unlink()
                    clone(backup/'user.service',service.unit)
                attempt(restore_unit)
            elif service.unit.exists():
                attempt(service.unit.unlink)
            attempt(lambda: service.command('daemon-reload'))
            if enabled: attempt(lambda: service.command('enable','xr-lerobot'))
        if was_active and not errors: attempt(service.start)
        if prepared.exists(): attempt(lambda: prepared.rename(backup/'failed-stage'))
        (backup/'result.json').write_text(json.dumps({'state':'ROLLBACK_FAILED' if errors else 'ROLLED_BACK','error':str(original),'rollback_errors':errors,'environment_backup':str(env_backup),'root':str(dest)}))
        raise RuntimeError('升级失败：%s；%s；备份：%s' % (original,'回滚失败 '+str(errors) if errors else '已恢复升级前状态',backup)) from original


HELPER_FILES = ('/usr/local/lib/xr-leader-usb/leader_usb_helper.py',
                '/usr/local/lib/xr-leader-usb/map_leader_serial.py',
                '/etc/systemd/system/xr-leader-usb.socket',
                '/etc/systemd/system/xr-leader-usb@.service',
                '/etc/udev/rules.d/99-z-xr-leader-permissions.rules',
                '/etc/udev/rules.d/99-z-xr-audio-permissions.rules')



def _permissions_snapshot(user_name, sys_root, dev_root, group_name, pattern, usb_ids):
    user = pwd.getpwnam(user_name or os.environ['SUDO_USER'])
    if user.pw_uid <= 0:
        raise ValueError('权限快照需要普通网页用户')
    group = grp.getgrnam(group_name)
    nodes = []
    for entry in sys_root.glob('*'):
        if not re.fullmatch(pattern, entry.name):
            continue
        device = (entry/'device').resolve() if group_name=='dialout' else entry.resolve()
        try:
            usb = next((p for p in (device, *device.parents) if (p/'idVendor').is_file()), None)
            if usb is None or ((usb/'idVendor').read_text().strip(),
                               (usb/'idProduct').read_text().strip()) != usb_ids:
                continue
            node = (dev_root/entry.name).lstat()
            if stat.S_ISCHR(node.st_mode):
                nodes.append(dict(name=entry.name, inode=node.st_ino, rdev=node.st_rdev,
                                  uid=node.st_uid, gid=node.st_gid, mode=stat.S_IMODE(node.st_mode)))
        except FileNotFoundError:
            continue
    return dict(user=user.pw_name, uid=user.pw_uid,
                **{group_name+'_member':user.pw_gid==group.gr_gid or user.pw_name in group.gr_mem}, nodes=nodes)


def _restore_permissions(saved, dev_root, group_name, pattern):
    user = pwd.getpwnam(saved['user'])
    if user.pw_uid != saved['uid'] or user.pw_uid <= 0:
        raise ValueError('网页用户身份已变化，未回滚设备权限')
    group = grp.getgrnam(group_name)
    if not saved[group_name+'_member'] and user.pw_name in group.gr_mem:
        run(['gpasswd','-d',user.pw_name,group_name])
    for old in saved['nodes']:
        if not re.fullmatch(pattern, old['name']):
            raise ValueError('无效设备权限快照')
        node = dev_root/old['name']
        try:
            current = node.lstat()
            # Never apply a stale snapshot to a device replugged or replaced later.
            if (stat.S_ISCHR(current.st_mode) and current.st_ino==old['inode']
                    and current.st_rdev==old['rdev']):
                os.chown(node,old['uid'],old['gid'],follow_symlinks=False)
                os.chmod(node,old['mode'],follow_symlinks=False)
        except FileNotFoundError:
            pass



AUDIO_NODE = r'(?:controlC\d+|pcmC\d+D\d+[pc]|hwC\d+D\d+|midiC\d+D\d+)'


def serial_permissions_snapshot(user_name=None, sys_tty=Path('/sys/class/tty'), dev_root=Path('/dev')):
    return _permissions_snapshot(user_name, sys_tty, dev_root, 'dialout', r'tty(?:ACM|USB)\d+', ('2e88','4603'))


def audio_permissions_snapshot(user_name=None, sys_sound=Path('/sys/class/sound'), dev_root=Path('/dev/snd')):
    return _permissions_snapshot(user_name, sys_sound, dev_root, 'audio', AUDIO_NODE, ('5852','7103'))


def restore_serial_permissions(saved, dev_root=Path('/dev')):
    _restore_permissions(saved, dev_root, 'dialout', r'tty(?:ACM|USB)\d+')


def restore_audio_permissions(saved, dev_root=Path('/dev/snd')):
    _restore_permissions(saved, dev_root, 'audio', AUDIO_NODE)


def helper_state(token, restore=False, backup_root=Path('/var/lib/xr-leader-usb-backups')):
    if os.geteuid()!=0 or len(token)!=32 or any(c not in '0123456789abcdef' for c in token):
        raise ValueError('无效系统助手备份请求')
    folder = backup_root/token
    if not restore:
        folder.mkdir(parents=True,mode=0o700)
        states = {'serial_permissions':serial_permissions_snapshot(),
                  'audio_permissions':audio_permissions_snapshot()}
        for action in ('is-active','is-enabled'):
            states[action] = subprocess.run(['systemctl',action,'xr-leader-usb.socket'],capture_output=True).returncode==0
        for i,name in enumerate(HELPER_FILES):
            p=Path(name)
            states[name]=p.is_file()
            if p.is_file(): shutil.copy2(p,folder/str(i))
        (folder/'state.json').write_text(json.dumps(states))
    else:
        states=json.loads((folder/'state.json').read_text())
        subprocess.run(['systemctl','stop','xr-leader-usb.socket'],capture_output=True)
        subprocess.run(['systemctl','disable','xr-leader-usb.socket'],capture_output=True)
        for i,name in enumerate(HELPER_FILES):
            p=Path(name)
            if name not in states:
                continue  # Older snapshots predate newly introduced system files.
            if states[name]:
                p.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(folder/str(i),p);os.chown(p,0,0)
            elif p.exists(): p.unlink()
        if 'serial_permissions' in states:
            restore_serial_permissions(states['serial_permissions'])
        if 'audio_permissions' in states:
            restore_audio_permissions(states['audio_permissions'])
        run(['udevadm','control','--reload-rules'])
        run(['systemctl','daemon-reload'])
        if states['is-enabled']: run(['systemctl','enable','xr-leader-usb.socket'])
        if states['is-active']: run(['systemctl','start','xr-leader-usb.socket'])


def main():
    def interrupted(signum,frame):raise InterruptedError('安装被中断')
    signal.signal(signal.SIGTERM,interrupted)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package',type=Path)
    parser.add_argument('--dest',type=Path)
    parser.add_argument('--python',type=Path)
    parser.add_argument('--no-service',action='store_true')
    parser.add_argument('--helper-snapshot')
    parser.add_argument('--helper-restore')
    args=parser.parse_args()
    if args.helper_snapshot or args.helper_restore:
        helper_state(args.helper_snapshot or args.helper_restore,bool(args.helper_restore));return
    if not all((args.package,args.dest,args.python)): parser.error('缺少安装路径')
    lock=Path.home()/'.cache/xr-h1-lerobot/install.lock';lock.parent.mkdir(parents=True,exist_ok=True)
    with lock.open('a') as stream:
        fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        install(args.package,args.dest,args.python,args.no_service)


if __name__=='__main__':
    try: main()
    except Exception as exc: sys.exit(str(exc))
