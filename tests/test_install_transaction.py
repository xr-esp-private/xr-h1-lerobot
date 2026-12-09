import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import time

import pytest

ROOT=Path(__file__).resolve().parents[1]


def module():
    spec=importlib.util.spec_from_file_location('installer',ROOT/'tools/install_release.py')
    value=importlib.util.module_from_spec(spec);spec.loader.exec_module(value);return value


class Service:
    def __init__(self,root,active=True):
        self.unit=root/'user.service';self.unit.write_text('old unit')
        self.live=active;self.events=[]
    def active(self):return self.live
    def stop(self):self.events.append('stop');self.live=False
    def start(self):self.events.append('restore-start');self.live=True
    def command(self,*args,**kwargs):
        self.events.append(args[0]);return subprocess.CompletedProcess(args,0,'enabled','')


@pytest.fixture
def scenario(tmp_path,monkeypatch):
    m=module();dest=tmp_path/'installed';package=tmp_path/'package'
    for root,version in [(dest,'old'),(package,'new')]:
        (root/'tools').mkdir(parents=True);(root/'tools/setup.py').write_text(version)
        (root/'tools/service.py').write_text(version+' --skip-usb-helper')
        (root/'src/xr_lerobot').mkdir(parents=True);(root/'src/xr_lerobot/core.py').write_text(version)
        (root/'config').mkdir();(root/'config/default.json').write_text('{}')
        (root/'release.json').write_text(json.dumps({'version':version,'build_id':version}))
    (dest/'var/db').mkdir(parents=True);(dest/'var/db/state').write_text('old database')
    (dest/'var/datasets').mkdir();(dest/'var/datasets/video').write_bytes(b'original video')
    (dest/'var/identity').mkdir();(dest/'var/identity/identity.json').write_text('{"device_id":"keep"}')
    (dest/'config/local.json').write_text('{"ml_device":"cpu","private_setting":17}')
    (dest/'config/customer.json').write_text('{"custom":true}')
    (dest/'src/retired.py').write_text('removed by upgrade')
    venv=tmp_path/'official';(venv/'bin').mkdir(parents=True);(venv/'bin/python').write_text('python')
    (venv/'pyvenv.cfg').write_text('home=/usr/bin');(venv/'dependency').write_text('old dependency')
    service=Service(tmp_path);original=m.run;mode={'fail':None};events=[]
    def run(args,**kwargs):
        args=list(map(str,args))
        if args[0]=='cp':return original(args,**kwargs)
        if args[0]=='sudo':events.append(args[-2]);return subprocess.CompletedProcess(args,0)
        if '-c' in args:return subprocess.CompletedProcess(args,0,'2.8.0|0.23.0|0.6.1\n','')
        assert not service.live,'Environment changed while service still running'
        if args[1].endswith('setup.py'):
            events.append('setup');(venv/'dependency').write_text('new dependency')
            (dest/'var/db').mkdir(parents=True,exist_ok=True)
            (dest/'config/local.json').write_text('{"changed":true}')
            (dest/'var/db/state').write_text('new database')
            if mode['fail']=='setup':raise RuntimeError('setup failed')
        elif args[1].endswith('service.py'):
            events.append('configure');service.unit.write_text('new unit');service.live=True
            if mode['fail']=='start':raise RuntimeError('start failed')
        return subprocess.CompletedProcess(args,0)
    monkeypatch.setattr(m,'run',run)
    def health(*args):
        events.append('health')
        assert args[2]=='keep'
        if mode['fail']=='health':raise RuntimeError('wrong build')
    return m,dest,package,venv,service,mode,events,health


def test_upgrade_same_path_preserves_data_and_config_and_removes_old_code(scenario):
    m,dest,pkg,venv,service,mode,events,health=scenario
    backup=m.install(pkg,dest,venv/'bin/python',service=service,health=health)
    assert (dest/'tools/setup.py').read_text()=='new'
    assert not (dest/'src/retired.py').exists()
    assert (dest/'var/datasets/video').read_bytes()==b'original video'
    assert json.loads((dest/'config/local.json').read_text())=={'ml_device':'cpu','private_setting':17}
    assert (dest/'config/customer.json').exists()
    assert (backup/'root/var/db/state').read_text()=='old database'
    assert service.live and events.index('setup')<events.index('health')


@pytest.mark.parametrize('phase',['setup','start','health'])
def test_failure_restores_code_database_config_environment_and_active_service(scenario,phase):
    m,dest,pkg,venv,service,mode,events,health=scenario;mode['fail']=phase
    with pytest.raises(RuntimeError,match='已恢复升级前状态'):
        m.install(pkg,dest,venv/'bin/python',service=service,health=health)
    assert (dest/'tools/setup.py').read_text()=='old'
    assert (dest/'var/db/state').read_text()=='old database'
    assert (dest/'var/datasets/video').read_bytes()==b'original video'
    assert json.loads((dest/'config/local.json').read_text())['ml_device']=='cpu'
    assert (venv/'dependency').read_text()=='old dependency'
    assert service.unit.read_text()=='old unit' and service.live
    if phase!='setup':assert '--helper-restore' in events


def test_no_service_stops_existing_service_but_does_not_restart(scenario):
    m,dest,pkg,venv,service,mode,events,health=scenario
    m.install(pkg,dest,venv/'bin/python',no_service=True,service=service,health=health)
    assert not service.live and 'configure' not in events and 'health' not in events


def test_rejects_unrelated_existing_directory_without_stopping_service(scenario):
    m,dest,pkg,venv,service,mode,events,health=scenario
    (dest/'tools/setup.py').unlink()
    with pytest.raises(ValueError,match='不是已有'):
        m.install(pkg,dest,venv/'bin/python',service=service,health=health)
    assert service.live and not service.events


def test_external_state_link_rejected_before_service_stop(scenario,tmp_path):
    m,dest,pkg,venv,service,mode,events,health=scenario
    outside=tmp_path/'outside';outside.write_text('untouched')
    (dest/'var/db/link').symlink_to(outside)
    with pytest.raises(ValueError,match='外链'):
        m.install(pkg,dest,venv/'bin/python',service=service,health=health)
    assert service.live and not service.events and outside.read_text()=='untouched'


def test_relative_internal_cache_links_survive_upgrade(scenario):
    m,dest,pkg,venv,service,mode,events,health=scenario
    (dest/'var/cache').mkdir();(dest/'var/cache/link').symlink_to('../datasets/video')
    m.install(pkg,dest,venv/'bin/python',service=service,health=health)
    assert (dest/'var/cache/link').read_bytes()==b'original video'


def test_failed_upgrade_does_not_start_previously_inactive_service(scenario):
    m,dest,pkg,venv,service,mode,events,health=scenario;service.live=False;mode['fail']='health'
    with pytest.raises(RuntimeError):m.install(pkg,dest,venv/'bin/python',service=service,health=health)
    assert not service.live and 'restore-start' not in service.events


def test_shutdown_changes_are_included_in_rollback_snapshot(scenario):
    m,dest,pkg,venv,service,mode,events,health=scenario;mode['fail']='setup'
    stop=service.stop;count=[]
    def shutdown():
        stop()
        if not count:(dest/'var/db/state').write_text('shutdown saved');count.append(True)
    service.stop=shutdown
    with pytest.raises(RuntimeError):m.install(pkg,dest,venv/'bin/python',service=service,health=health)
    assert (dest/'var/db/state').read_text()=='shutdown saved'


def test_timeout_terminates_build_descendants_before_rollback(tmp_path):
    m=module();marker=tmp_path/'late-write'
    child='import time;from pathlib import Path;time.sleep(.5);Path('+repr(str(marker))+').write_text("bad")'
    parent='import subprocess,sys,time;subprocess.Popen([sys.executable,"-c",'+repr(child)+']);time.sleep(5)'
    with pytest.raises(subprocess.TimeoutExpired):m.run([sys.executable,'-c',parent],timeout=.1)
    time.sleep(.6)
    assert not marker.exists()


def test_root_helper_snapshot_restores_files_and_socket_state(tmp_path,monkeypatch):
    m=module();files=tuple(str(tmp_path/('file'+str(i))) for i in range(4))
    for name in files[:3]:Path(name).write_text('original '+name)
    monkeypatch.setattr(m,'HELPER_FILES',files)
    monkeypatch.setattr(m,'serial_permissions_snapshot',lambda: {'fixture':True})
    monkeypatch.setattr(m,'audio_permissions_snapshot',lambda: {'audio_fixture':True})
    audio_restored=[]
    monkeypatch.setattr(m,'restore_audio_permissions',lambda saved: audio_restored.append(saved))
    restored=[]
    monkeypatch.setattr(m,'restore_serial_permissions',lambda saved: restored.append(saved))
    monkeypatch.setattr(m.os,'geteuid',lambda:0)
    monkeypatch.setattr(m.os,'chown',lambda *args:None)
    calls=[]
    def command(args,**kwargs):
        calls.append(list(args));return subprocess.CompletedProcess(args,0,b'',b'')
    monkeypatch.setattr(m.subprocess,'run',command)
    # run() itself is also replaced: no system systemctl or privilege changes.
    monkeypatch.setattr(m,'run',command)
    token='a'*32;backup=tmp_path/'root-backups'
    m.helper_state(token,backup_root=backup)
    for name in files:Path(name).write_text('new')
    m.helper_state(token,True,backup_root=backup)
    assert restored == [{'fixture':True}]
    assert audio_restored == [{'audio_fixture':True}]
    for name in files[:3]:assert Path(name).read_text()=='original '+name
    assert not Path(files[3]).exists()
    assert ['systemctl','start','xr-leader-usb.socket'] in calls


def test_config_failure_rolls_back_without_losing_newly_generated_failure_evidence(scenario):
    m,dest,pkg,venv,service,mode,events,health=scenario;mode['fail']='health'
    with pytest.raises(RuntimeError):m.install(pkg,dest,venv/'bin/python',service=service,health=health)
    backups=list((dest.parent/'.xr-h1-backups'/dest.name).iterdir())
    assert (backups[0]/'failed-root/var/db/state').read_text()=='new database'


def test_legacy_unit_update_preserves_customer_environment_and_settings():
    m=module()
    old='[Unit]\nAfter=network.target\n[Service]\nExecStart=/old/python run\nWorkingDirectory=/old\nEnvironment="CUSTOM=keep"\nEnvironmentFile=/customer.env\nRestart=always\nTimeoutStopSec=90\n[Install]\nWantedBy=default.target\n'
    new=m.legacy_unit(old,Path('/new path'),Path('/official/bin/python'))
    for line in ['Environment="CUSTOM=keep"','EnvironmentFile=/customer.env','Restart=always','TimeoutStopSec=90','After=network.target']:
        assert line in new
    assert '/old' not in new and 'WorkingDirectory=/new path' in new


def test_fresh_install_failure_restores_environment_and_leaves_no_partial_target(scenario):
    import shutil
    m,dest,pkg,venv,service,mode,events,health=scenario
    shutil.rmtree(dest);mode['fail']='setup'
    with pytest.raises(RuntimeError,match='已恢复升级前状态'):
        m.install(pkg,dest,venv/'bin/python',service=service,health=lambda *args:None)
    assert not dest.exists() and (venv/'dependency').read_text()=='old dependency'


def test_new_install_no_service_has_no_root_helper_or_health_operations(scenario):
    import shutil
    m,dest,pkg,venv,service,mode,events,health=scenario
    shutil.rmtree(dest)
    m.install(pkg,dest,venv/'bin/python',no_service=True,service=service,health=lambda *args:pytest.fail('no health call'))
    assert dest.exists() and not service.live and events==['setup']


@pytest.mark.parametrize('state,allowed', [
    ('ActiveState=inactive\nMainPID=0\nControlPID=0\nControlGroup=\n', True),
    ('ActiveState=active\nMainPID=123\nControlPID=0\nControlGroup=/running\n', False),
    ('ActiveState=failed\nMainPID=0\nControlPID=0\nControlGroup=/leftover\n', False),
    ('', False),
])
def test_bad_unit_stop_only_accepted_when_no_service_processes(tmp_path, monkeypatch, state, allowed):
    m=module()
    monkeypatch.setattr(m.Path, 'home', lambda: tmp_path)
    service=m.Service()
    def command(*args, **kwargs):
        if args[0]=='stop':return subprocess.CompletedProcess(args,5,'','bad unit')
        if args[0]=='is-active':return subprocess.CompletedProcess(args,3,'inactive','')
        if 'LoadState' in args:return subprocess.CompletedProcess(args,0,'bad-setting','')
        return subprocess.CompletedProcess(args,0,state,'')
    monkeypatch.setattr(service,'command',command)
    if allowed:service.stop()
    else:
        with pytest.raises(RuntimeError,match='无法确认'):service.stop()


def test_legacy_unit_passes_real_systemd_verification(tmp_path, monkeypatch):
    import shutil
    if not shutil.which('systemd-analyze'):pytest.skip('systemd-analyze unavailable')
    runtime=tmp_path/'runtime';runtime.mkdir(mode=0o700)
    monkeypatch.setenv('XDG_RUNTIME_DIR',str(runtime))
    m=module();path=tmp_path/'xr-legacy.service'
    path.write_text(m.legacy_unit('',tmp_path/'app with spaces',Path(sys.executable)))
    subprocess.run(['systemd-analyze','--user','verify','--man=no',str(path)],check=True)


@pytest.mark.parametrize('was_member', [False, True])
def test_serial_permissions_rollback_restores_only_original_device_and_new_membership(tmp_path, monkeypatch, was_member):
    import stat
    from types import SimpleNamespace
    m = module()
    user = SimpleNamespace(pw_name='testuser', pw_uid=1000, pw_gid=1000)
    group = SimpleNamespace(gr_gid=20, gr_mem=['testuser'])
    monkeypatch.setattr(m.pwd, 'getpwnam', lambda _: user)
    monkeypatch.setattr(m.grp, 'getgrnam', lambda _: group)
    dev=tmp_path/'dev';dev.mkdir()
    original, replaced = dev/'ttyACM0', dev/'ttyACM1'
    saved=dict(user='testuser',uid=1000,dialout_member=was_member,nodes=[
        dict(name=node.name,inode=11,rdev=166,uid=0,gid=20,mode=0o660) for node in (original,replaced)])
    real_lstat=Path.lstat
    monkeypatch.setattr(Path,'lstat',lambda p,*a,**kw:
        SimpleNamespace(st_mode=stat.S_IFCHR,st_ino=11 if p==original else 12,st_rdev=166)
        if p in (original,replaced) else real_lstat(p,*a,**kw))
    calls, owners, modes = [], [], []
    monkeypatch.setattr(m,'run',lambda a: calls.append(a))
    monkeypatch.setattr(m.os,'chown',lambda *a,**kw: owners.append((a,kw)))
    monkeypatch.setattr(m.os,'chmod',lambda *a,**kw: modes.append((a,kw)))
    m.restore_serial_permissions(saved,dev)
    assert calls == ([] if was_member else [['gpasswd','-d','testuser','dialout']])
    assert owners == [((original,0,20),{'follow_symlinks':False})]
    assert modes == [((original,0o660),{'follow_symlinks':False})]


def test_serial_permissions_snapshot_filters_usb_and_captures_prior_access(tmp_path, monkeypatch):
    import stat
    from types import SimpleNamespace
    m = module()
    user=SimpleNamespace(pw_name='testuser',pw_uid=1000,pw_gid=1000)
    monkeypatch.setattr(m.pwd,'getpwnam',lambda _:user)
    monkeypatch.setattr(m.grp,'getgrnam',lambda _:SimpleNamespace(gr_gid=20,gr_mem=[]))
    sys_tty=tmp_path/'tty';dev=tmp_path/'dev';sys_tty.mkdir();dev.mkdir()
    for i,vid in enumerate(['2e88','1234']):
        usb=tmp_path/f'usb{i}';usb.mkdir();(usb/'idVendor').write_text(vid);(usb/'idProduct').write_text('4603')
        entry=sys_tty/f'ttyACM{i}';entry.mkdir();(entry/'device').symlink_to(usb)
    real_lstat=Path.lstat
    monkeypatch.setattr(Path,'lstat',lambda p,*a,**kw:
        SimpleNamespace(st_mode=stat.S_IFCHR|0o660,st_ino=11,st_rdev=166,st_uid=0,st_gid=20)
        if p.parent==dev else real_lstat(p,*a,**kw))
    saved=m.serial_permissions_snapshot('testuser',sys_tty,dev)
    assert saved==dict(user='testuser',uid=1000,dialout_member=False,nodes=[
        dict(name='ttyACM0',inode=11,rdev=166,uid=0,gid=20,mode=0o660)])
