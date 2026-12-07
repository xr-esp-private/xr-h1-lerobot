import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    'map_leader_serial', Path(__file__).resolve().parents[1] / 'tools/map_leader_serial.py')
mapping = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mapping)


def test_inventory_uses_interface_not_duplicate_serial(tmp_path):
    tty = tmp_path / 'tty'
    tty.mkdir()
    for index in (0, 1):
        usb = tmp_path / 'usb' / f'3-1.{index + 1}'
        interface = usb / f'3-1.{index + 1}:1.0'
        interface.mkdir(parents=True)
        for name, value in [('idVendor', '2e88'), ('idProduct', '4603'), ('serial', 'same')]:
            (usb / name).write_text(value)
        entry = tty / f'ttyACM{index}'
        entry.mkdir()
        (entry / 'device').symlink_to(interface, target_is_directory=True)
    devices = mapping.inventory(tty)
    rules = mapping.render(devices, '/dev/ttyACM1', '/dev/ttyACM0')
    assert 'KERNELS=="3-1.2:1.0"' in rules.splitlines()[1]
    assert 'SYMLINK+="ttyMasterCANL"' in rules.splitlines()[2]
    for line in rules.splitlines():
        assert not ('KERNELS==' in line and 'ATTRS{' in line)
    assert 'ATTRS{serial}' not in rules
    with pytest.raises(ValueError, match='同一个'):
        mapping.render(devices, '/dev/ttyACM0', '/dev/ttyACM0')
    with pytest.raises(ValueError, match='未识别'):
        mapping.render(devices, '/dev/ttyACM9', '/dev/ttyACM0')


def test_install_conflicts_fail_without_mutation_then_backup_and_preserve(tmp_path):
    legacy = tmp_path / 'usbcan.rules'
    original = ('# ttyMasterCANL documentation\n'
                'KERNELS=="3-9.1:1.0", SYMLINK+="ttyMasterCANL"\n'
                'KERNELS=="3-6.1:1.0", SYMLINK+="ttyCANR"\n')
    legacy.write_text(original)
    target = tmp_path / mapping.RULE_NAME
    target.write_text('old managed rules\n')
    with pytest.raises(ValueError, match='存在旧映射'):
        mapping.install('new rules\n', tmp_path)
    assert legacy.read_text() == original
    assert target.read_text() == 'old managed rules\n'
    assert not list(tmp_path.glob('*.bak'))
    mapping.install('new rules\n', tmp_path, replace_existing=True)
    assert target.read_text() == 'new rules\n'
    assert legacy.read_text() == ('# ttyMasterCANL documentation\n'
                                  'KERNELS=="3-6.1:1.0", SYMLINK+="ttyCANR"\n')
    assert next(tmp_path.glob('usbcan.rules.*.bak')).read_text() == original
    assert next(tmp_path.glob(mapping.RULE_NAME + '.*.bak')).read_text() == 'old managed rules\n'


def test_continued_alias_rule_refused_before_any_write(tmp_path):
    legacy = tmp_path / 'usbcan.rules'
    original = ('SUBSYSTEM=="tty", \\\n'
                'KERNELS=="3-9.1:1.0", \\\n'
                'SYMLINK+="ttyMasterCANL"\n'
                'KERNELS=="3-6.1:1.0", SYMLINK+="ttyCANR"\n')
    legacy.write_text(original)
    with pytest.raises(ValueError, match='续行'):
        mapping.install('new rules\n', tmp_path, replace_existing=True)
    assert legacy.read_text() == original
    assert list(tmp_path.iterdir()) == [legacy]


def leader(node, interface):
    return dict(node=node, interface=interface, vid='2e88', pid='4603', serial='same')


def test_wizard_identifies_insertion_order_even_with_duplicate_serial_and_renumber():
    left = leader('/dev/ttyACM7', '3-1.2:1.0')
    left_renumbered = leader('/dev/ttyACM1', '3-1.2:1.0')
    right = leader('/dev/ttyACM0', '3-1.1:1.0')
    unrelated = dict(node='/dev/ttyUSB0', interface='3-2:1.0', vid='1234', pid='5678')
    snapshots = iter([[unrelated], [left, unrelated], [right, left_renumbered, unrelated]])
    prompts = []
    devices, actual_left, actual_right = mapping.wizard(
        scan=lambda: next(snapshots), ask=lambda prompt: prompts.append(prompt))
    assert actual_left == left_renumbered
    assert actual_right == right
    assert len(prompts) == 3
    assert len(devices) == 2


def test_wizard_retries_ambiguity_missing_right_and_missing_left():
    left = leader('/dev/ttyACM0', '3-1.1:1.0')
    right = leader('/dev/ttyACM1', '3-1.2:1.0')
    extra = leader('/dev/ttyACM2', '3-1.3:1.0')
    snapshots = iter([[left, right], [], [], [left, right], [left],
                      [left], [right], [left, right, extra], [left, right]])
    prompts = []
    _, actual_left, actual_right = mapping.wizard(
        scan=lambda: next(snapshots), ask=lambda prompt: prompts.append(prompt))
    assert (actual_left, actual_right) == (left, right)
    assert len(prompts) == 9


def test_wizard_cancel_before_install(monkeypatch):
    monkeypatch.setattr(mapping.os, 'geteuid', lambda: 0)
    def cancel():
        raise KeyboardInterrupt
    monkeypatch.setattr(mapping, 'wizard', cancel)
    monkeypatch.setattr(mapping, 'install', lambda *a, **kw: pytest.fail('cancel must not write'))
    with pytest.raises(KeyboardInterrupt):
        mapping.run_wizard()


def test_wizard_changed_topology_refuses_before_install(monkeypatch):
    left = leader('/dev/ttyACM0', '3-1.1:1.0')
    right = leader('/dev/ttyACM1', '3-1.2:1.0')
    monkeypatch.setattr(mapping.os, 'geteuid', lambda: 0)
    monkeypatch.setattr(mapping, 'wizard', lambda: ([left, right], left, right))
    monkeypatch.setattr(mapping, 'inventory', lambda: [left])
    monkeypatch.setattr(mapping, 'install', lambda *a, **kw: pytest.fail('changed devices must not write'))
    with pytest.raises(ValueError, match='连接发生变化'):
        mapping.run_wizard()


def test_no_arguments_start_wizard(monkeypatch):
    monkeypatch.setattr(mapping.sys, 'argv', ['map_leader_serial.py'])
    monkeypatch.setattr(mapping.sys, 'platform', 'linux')
    calls = []
    monkeypatch.setattr(mapping, 'run_wizard', lambda: calls.append(True))
    mapping.main()
    assert calls == [True]
