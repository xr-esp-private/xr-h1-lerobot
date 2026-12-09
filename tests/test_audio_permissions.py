import importlib.util
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest


def tool(name):
    spec=importlib.util.spec_from_file_location(name,Path(__file__).parents[1]/'tools'/f'{name}.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module


@pytest.fixture
def audio(tmp_path,monkeypatch):
    installer=tool('install_usb_mapping');engine=tool('install_release')
    user=SimpleNamespace(pw_name='xrrobot',pw_uid=1000,pw_gid=1000)
    group=SimpleNamespace(gr_gid=29,gr_mem=[])
    monkeypatch.setattr(installer.grp,'getgrnam',lambda _:group)
    monkeypatch.setattr(engine.pwd,'getpwnam',lambda _:user)
    sys=tmp_path/'sys';dev=tmp_path/'dev';sys.mkdir();dev.mkdir()
    names=['controlC2','pcmC2D0p','pcmC2D0c','controlC1']
    for name in names:
        usb=tmp_path/('unrelated' if name=='controlC1' else 'xr')
        usb.mkdir(exist_ok=True);(usb/'idVendor').write_text('1234' if name=='controlC1' else '5852');(usb/'idProduct').write_text('7103')
        target=usb/name;target.mkdir();(sys/name).symlink_to(target)
        (dev/name).touch()
    real_lstat=Path.lstat
    monkeypatch.setattr(Path,'lstat',lambda p,*a,**kw:SimpleNamespace(st_mode=stat.S_IFCHR|0o660,
        st_uid=0,st_gid=29,st_ino=11,st_rdev=116) if p.parent==dev else real_lstat(p,*a,**kw))
    calls=[];owners=[];modes=[]
    monkeypatch.setattr(installer.subprocess,'run',lambda args,**kw:calls.append(args))
    monkeypatch.setattr(installer.os,'chown',lambda *a,**kw:owners.append((a,kw)))
    monkeypatch.setattr(installer.os,'chmod',lambda *a,**kw:modes.append((a,kw)))
    return SimpleNamespace(installer=installer,engine=engine,user=user,group=group,sys=sys,dev=dev,
                           rules=tmp_path/'rules',calls=calls,owners=owners,modes=modes)


@pytest.mark.parametrize('member',[False,True])
def test_audio_install_grants_only_xr_card_immediately_and_persistently(audio,member):
    a=audio
    if member:a.group.gr_mem.append('xrrobot')
    for _ in range(2):a.installer.configure_audio_permissions(a.user,a.rules,a.sys,a.dev)
    rule=(a.rules/a.installer.AUDIO_PERMISSIONS_RULE).read_text()
    assert 'SUBSYSTEM=="sound"' in rule and 'ATTRS{idVendor}=="5852"' in rule and 'ATTRS{idProduct}=="7103"' in rule
    assert 'OWNER="xrrobot", GROUP="audio", MODE="0660"' in rule
    assert (['usermod','-a','-G','audio','xrrobot'] in a.calls) is not member
    assert a.calls.count(['udevadm','control','--reload-rules'])==2
    assert all(c[0] in ['usermod','udevadm'] for c in a.calls)
    for name in ['controlC2','pcmC2D0p','pcmC2D0c']:
        assert ((a.dev/name,1000,29),{'follow_symlinks':False}) in a.owners
        assert ((a.dev/name,0o660),{'follow_symlinks':False}) in a.modes
    assert not any(args[0]==a.dev/'controlC1' for args,kw in a.owners+a.modes)


def test_missing_audio_device_still_configures_future_plug_in(audio):
    a=audio
    for p in a.sys.iterdir():p.unlink()
    a.installer.configure_audio_permissions(a.user,a.rules,a.sys,a.dev)
    assert (a.rules/a.installer.AUDIO_PERMISSIONS_RULE).exists()
    assert ['usermod','-a','-G','audio','xrrobot'] in a.calls
    assert not any(args[0].parent==a.dev for args,kw in a.owners)


def test_audio_rule_symlink_and_root_account_are_rejected(audio):
    a=audio;a.rules.mkdir();outside=a.rules.parent/'keep';outside.write_text('keep')
    (a.rules/a.installer.AUDIO_PERMISSIONS_RULE).symlink_to(outside)
    with pytest.raises(ValueError,match='符号链接'):
        a.installer.configure_audio_permissions(a.user,a.rules,a.sys,a.dev)
    assert outside.read_text()=='keep'
    with pytest.raises(ValueError,match='普通'):
        a.installer.configure_audio_permissions(SimpleNamespace(pw_name='root',pw_uid=0),a.rules,a.sys,a.dev)


def test_audio_snapshot_and_rollback_restore_new_group_and_original_nodes(audio,monkeypatch):
    a=audio;m=a.engine
    saved=m.audio_permissions_snapshot('xrrobot',a.sys,a.dev)
    assert saved['audio_member'] is False and {n['name'] for n in saved['nodes']}=={'controlC2','pcmC2D0p','pcmC2D0c'}
    a.group.gr_mem.append('xrrobot');calls=[];monkeypatch.setattr(m,'run',lambda cmd:calls.append(cmd))
    m.restore_audio_permissions(saved,a.dev)
    assert calls==[['gpasswd','-d','xrrobot','audio']]
    assert all(args[1:]==(0,29) for args,kw in a.owners)
    assert '/etc/udev/rules.d/99-z-xr-audio-permissions.rules' in m.HELPER_FILES


def test_audio_rollback_preserves_preexisting_group_membership(audio,monkeypatch):
    a=audio;a.group.gr_mem.append('xrrobot')
    saved=a.engine.audio_permissions_snapshot('xrrobot',a.sys,a.dev)
    monkeypatch.setattr(a.engine,'run',lambda cmd:pytest.fail('must preserve prior audio membership'))
    a.engine.restore_audio_permissions(saved,a.dev)
