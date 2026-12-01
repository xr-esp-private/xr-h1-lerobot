"""Probe policy tests mock imports; they never load ROS/Torch or touch hardware."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace as NS
import pytest


def module():
    path=Path(__file__).resolve().parents[1]/'tools/official_runtime_probe.py'
    spec=importlib.util.spec_from_file_location('official_probe_test_subject',path)
    result=importlib.util.module_from_spec(spec);spec.loader.exec_module(result)
    return result


@pytest.mark.parametrize('versions,revision,match',[
    ({'lerobot':'0.5.2'},'e93a71c1adcf74d96f2cacab12c74e955ac94346','version_mismatch'),
    ({'lerobot_robot_onero_h1':'0.2.4'},'e93a71c1adcf74d96f2cacab12c74e955ac94346','version_mismatch'),
    ({},None,'revision_unverified'),({},'different','revision_unverified')])
def test_probe_rejects_unverified_runtime_before_any_module_import(monkeypatch,versions,revision,match):
    probe=module();mapping={'lerobot':'0.6.1','lerobot_robot_onero_h1':'0.2.5','torch':'2.8.0','numpy':'2.2.0',**versions}
    monkeypatch.setattr(probe.metadata,'version',mapping.__getitem__)
    monkeypatch.setattr(probe.metadata,'distribution',lambda name:NS(read_text=lambda file:json.dumps({'vcs_info':{'commit_id':revision}})))
    imports=[];monkeypatch.setattr(probe.importlib,'import_module',lambda name:imports.append(name))
    with pytest.raises(ValueError,match=match):probe.probe()
    assert not imports


def test_probe_only_imports_dependencies_and_does_not_claim_ros_connectivity(monkeypatch):
    probe=module();mapping={'lerobot':'0.6.1','lerobot_robot_onero_h1':'0.2.5','torch':'2.8.0','numpy':'2.2.0'}
    monkeypatch.setattr(probe.metadata,'version',mapping.__getitem__)
    monkeypatch.setattr(probe.metadata,'distribution',lambda name:NS(read_text=lambda file:json.dumps({'vcs_info':{'commit_id':'e93a71c1adcf74d96f2cacab12c74e955ac94346'}})))
    imports=[]
    def imported(name):
        imports.append(name)
        return NS(connect=lambda:pytest.fail('connect'),init=lambda:pytest.fail('init'),OneroH1Robot=lambda *a:pytest.fail('robot'))
    monkeypatch.setattr(probe.importlib,'import_module',imported)
    result=probe.probe()
    assert imports==['rclpy','onero_h1_lerobot.robot']
    assert result['environment_verified'] and not result['ros_ready']
    assert result['motion_sent'] is False and result['ros_initialized'] is False
