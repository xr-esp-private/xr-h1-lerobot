import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

from fastapi.testclient import TestClient
import pytest

from xr_lerobot.app import create_app
from xr_lerobot.core import Platform


def device(node, interface):
    return {'node':node, 'interface':interface, 'vid':'2e88', 'pid':'4603', 'serial':'same'}


@pytest.fixture
def setup(tmp_path):
    p = Platform(tmp_path, {'name':'test', 'host':'127.0.0.1', 'port':8092, 'min_free_bytes':0})
    app = create_app(p, discovery=False)
    binding = p.leader.serial_binding
    current, requests = [], []
    binding.scan = lambda: list(current)
    binding.available = lambda: True
    binding.helper = lambda request: requests.append(request) or {'ready':True}
    binding.clock = lambda: 100
    yield p, binding, current, requests, TestClient(app, base_url='http://testserver:8092')
    p.closing.set()


def start(client):
    response = client.post('/api/v1/leader/serial-binding/start', json={'supported':True})
    assert response.status_code == 200, response.text
    return response.json()


def advance(client, state):
    return client.post('/api/v1/leader/serial-binding/next', json={
        'session_id':state['session_id'], 'step':state['step']})


def test_web_wizard_assigns_by_insertion_and_does_not_rewrite_calibration(setup):
    p, binding, current, requests, client = setup
    p.db.put('leader', 'active', {'id':'keep-calibration'})
    p.db.put('leader', 'capture-start-pose', {'id':'keep-pose'})
    left = device('/dev/ttyACM7', '3-1.2:1.0')
    right = device('/dev/ttyACM0', '3-1.1:1.0')
    current.extend([left, right])
    state = start(client)
    assert advance(client, state).status_code == 409  # must first unplug both
    current.clear()
    state = advance(client, state).json()
    assert state['step'] == 'LEFT'
    assert advance(client, state).status_code == 409  # no device yet
    current.extend([left, right])
    assert advance(client, state).status_code == 409  # not guess from two devices
    current[:] = [left]
    state = advance(client, state).json()
    assert state['step'] == 'RIGHT'
    current[:] = [right]
    assert advance(client, state).status_code == 409  # lost left
    left['node'] = '/dev/ttyACM1'  # Linux tty numbering is not identity
    current[:] = [right, left]
    done = advance(client, state)
    assert done.status_code == 200 and done.json()['step'] == 'DONE'
    assert requests == [{'action':'probe'}, {'action':'apply',
        'left':['3-1.2:1.0','2e88','4603','same'],
        'right':['3-1.1:1.0','2e88','4603','same']}]
    assert p.db.get('leader', 'active') == {'id':'keep-calibration'}
    assert p.db.get('leader', 'capture-start-pose') == {'id':'keep-pose'}
    assert not p.leader.arms
    assert advance(client, state).status_code == 409  # stale click cannot reapply


def test_web_wizard_guards_operator_confirmation_activity_and_expiry(setup):
    p, binding, current, requests, client = setup
    assert client.post('/api/v1/leader/serial-binding/start', json={}).status_code == 409
    p.leader.following = 'active-follow'
    assert client.post('/api/v1/leader/serial-binding/start', json={'supported':True}).status_code == 409
    p.leader.following = None
    p.handheld_capture.enabled = True
    assert client.post('/api/v1/leader/serial-binding/start', json={'supported':True}).status_code == 409
    p.handheld_capture.enabled = False
    state = start(client)
    binding.clock = lambda: 701
    assert advance(client, state).status_code == 409
    assert client.get('/api/v1/leader/serial-binding').json()['step'] == 'EXPIRED'
    assert not any(r['action'] == 'apply' for r in requests)


def test_cancel_and_other_client_token_never_apply(setup):
    p, binding, current, requests, client = setup
    state = start(client)
    assert advance(client, dict(state, session_id='wrong')).status_code == 409
    result = client.post('/api/v1/leader/serial-binding/cancel', json={'session_id':state['session_id']})
    assert result.json()['step'] == 'CANCELLED'
    assert advance(client, state).status_code == 409
    assert requests == [{'action':'probe'}]


def tool(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).parents[1]/'tools'/(name+'.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_helper_accepts_no_rules_text_paths_or_other_usb_ids():
    helper = tool('leader_usb_helper')
    mapping = {'LEADER_USB':('2e88','4603')}
    assert helper.handle({'action':'probe'}, mapping) == {'ready':True,'protocol':1}
    for request in [
        {'action':'exec','command':'true'},
        {'action':'apply','left':[],'right':[],'rules':'arbitrary'},
        {'action':'apply','left':['3-1:1.0','1234','5678','same'],
         'right':['3-2:1.0','2e88','4603','same'], 'deadline':time.monotonic()+12},
    ]:
        with pytest.raises(ValueError):
            helper.handle(request, mapping)


def test_helper_installed_code_is_root_owned_and_user_service_needs_no_sudo():
    installer = tool('install_usb_mapping')
    sock, service = installer.units('wlab', 1000)
    assert 'SocketMode=0600' in sock and 'SocketUser=wlab' in sock
    assert 'User=root' in service and '--uid 1000' in service
    assert '-I /usr/local/lib/xr-leader-usb/' in service
    assert 'ProtectHome=true' in service
    assert 'RuntimeMaxSec=18' in service and 'TimeoutStopSec=1' in service
    with pytest.raises(ValueError):
        installer.units('root', 0)


def test_socket_activated_helper_probe_and_uid_rejection_without_hardware():
    helper = Path(__file__).parents[1]/'tools/leader_usb_helper.py'
    for uid, allowed in [(os.getuid(), True), (os.getuid()+1, False)]:
        client, server = socket.socketpair()
        try:
            with subprocess.Popen([sys.executable, '-I', str(helper), '--uid', str(uid)],
                                  stdin=server, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
                server.close()
                client.settimeout(5)
                client.sendall(b'{"action":"probe"}\n')
                with client.makefile('rb') as stream:
                    result = json.loads(stream.readline())
                stdout, stderr = process.communicate(timeout=5)
                assert process.returncode == 0, stderr
                # Root is always permitted; normal test runs verify peer UID too.
                if allowed or os.getuid() == 0:
                    assert result == {'ok':True, 'result':{'ready':True, 'protocol':1}}
                else:
                    assert result['ok'] is False and '无权' in result['error']
        finally:
            client.close()
            server.close()


def test_root_operation_rejects_queued_expired_request_and_stops_at_deadline(tmp_path, monkeypatch):
    helper = tool('leader_usb_helper')
    request = {'action':'apply', 'left':['3-1:1.0','2e88','4603','same'],
               'right':['3-2:1.0','2e88','4603','same'], 'deadline':time.monotonic()-1}
    mapping = {'LEADER_USB':('2e88','4603'),
               'apply_selected':lambda *a: pytest.fail('expired request must never apply')}
    with pytest.raises(ValueError, match='过期'):
        helper.handle(request, mapping)
    monkeypatch.setattr(helper, 'open', lambda *a: (tmp_path/'lock').open('a'), raising=False)
    mapping['apply_selected'] = lambda *a: time.sleep(.5)
    request['deadline'] = time.monotonic()+.03
    started = time.monotonic()
    with pytest.raises(TimeoutError, match='超时'):
        helper.handle(request, mapping)
    assert time.monotonic()-started < .4
