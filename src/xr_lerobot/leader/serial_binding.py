"""Stepwise USB identification for the workbench; no serial port is opened."""
import json
from pathlib import Path
import runpy
import shlex
import socket
import time
import uuid

SOCKET = '/run/xr-leader-usb.sock'


def helper_call(request):
    try:
        if request.get('action') == 'apply':
            request = dict(request, deadline=time.monotonic() + 12)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(25)
            client.connect(SOCKET)
            client.sendall((json.dumps(request) + '\n').encode())
            with client.makefile('rb') as stream:
                raw = stream.readline(16385)
        if len(raw) > 16384 or not raw.endswith(b'\n'):
            raise ValueError('USB 绑定服务返回不完整，请重试')
        response = json.loads(raw)
        if not response.get('ok'):
            raise ValueError(response.get('error') or 'USB 绑定失败')
        return response['result']
    except (OSError, ValueError) as exc:
        if isinstance(exc, ValueError):
            raise
        raise ValueError('USB 绑定服务尚未启用或暂时不可用，请先完成一次初始化') from exc


class SerialBinding:
    def __init__(self, p, leader, *, scan=None, helper=helper_call, clock=time.monotonic,
                 available=lambda: Path(SOCKET).is_socket()):
        self.p, self.leader = p, leader
        self.helper, self.clock = helper, clock
        self.scan = scan
        self.available = available
        self.session = None

    def devices(self):
        if self.scan is None:
            module = runpy.run_path(str(self.p.root / 'tools/map_leader_serial.py'))
            self.scan = module['inventory']
        return [d for d in self.scan() if (d['vid'], d['pid']) == ('2e88', '4603')]

    @staticmethod
    def identity(device):
        return tuple(device.get(k, '') for k in ('interface', 'vid', 'pid', 'serial'))

    def idle(self, *, disconnected=True):
        self.leader.busy()
        capture = getattr(self.p, 'handheld_capture', None)
        if capture and capture.enabled:
            raise ValueError('请先结束跟随调姿或采集，再绑定 USB')
        if disconnected and self.leader.arms:
            raise ValueError('网页仍连接着示教臂，请先断开左右连接再继续')

    def status(self):
        with self.leader.lock:
            if self.session and self.session['step'] not in ('DONE', 'CANCELLED'):
                if self.clock() - self.session['updated'] > 600:
                    self.session['step'] = 'EXPIRED'
            ready = self.available()
            session = self.session or {}
            return {'ready':ready, 'session_id':session.get('id'), 'step':session.get('step', 'IDLE'),
                    'init_command':'python3 ' + shlex.quote(str(self.p.root / 'tools/service.py')) + ' install',
                    'left_detected':bool(session.get('left')), 'expires_in_s':max(0, int(
                        600 - (self.clock() - session.get('updated', self.clock()))))}

    def start(self, body: dict):
        if body.get('supported') is not True:
            raise ValueError('请先承托双臂并结束示教/采集')
        with self.leader.lock:
            self.idle(disconnected=False)
        self.helper({'action':'probe'})
        # disconnect joins reader threads, which need the leader lock themselves.
        self.leader.disconnect()
        with self.leader.lock:
            self.idle()
            self.session = {'id':uuid.uuid4().hex, 'step':'UNPLUG', 'updated':self.clock()}
        return self.status()

    def next(self, body: dict):
        with self.leader.lock, self.p.lock:
            self.idle()
            session = self.session
            if (not session or body.get('session_id') != session['id']
                    or self.clock() - session['updated'] > 600):
                raise ValueError('绑定步骤已过期，请重新开始')
            step = session['step']
            if body.get('step') != step or step not in ('UNPLUG', 'LEFT', 'RIGHT'):
                raise ValueError('绑定步骤已变化，请刷新后重试')
            devices = self.devices()
            if step == 'UNPLUG':
                if devices:
                    raise ValueError('仍检测到示教 USB，请拔掉两侧 USB 后再点下一步，Hub 可以保留')
                session['step'] = 'LEFT'
            elif step == 'LEFT':
                if len(devices) != 1:
                    raise ValueError('未检测到左臂，请检查连接后重试' if not devices else
                                     '检测到多个示教 USB，请只插左臂，右臂保持拔出')
                session['left'] = self.identity(devices[0])
                session['step'] = 'RIGHT'
            else:
                left = [d for d in devices if self.identity(d) == session['left']]
                new = [d for d in devices if self.identity(d) != session['left']]
                if len(left) != 1:
                    raise ValueError('左臂连接已消失或插口改变，请恢复原连接，或重新开始')
                if len(devices) != 2 or len(new) != 1:
                    raise ValueError('请保持左臂连接，再插入右臂；只保留这两个示教 USB')
                self.helper({'action':'apply', 'left':list(session['left']),
                             'right':list(self.identity(new[0]))})
                session['step'] = 'DONE'
            session['updated'] = self.clock()
        return self.status()

    def cancel(self, body: dict):
        with self.leader.lock:
            if self.session and body.get('session_id') == self.session['id']:
                self.session['step'] = 'CANCELLED'
        return self.status()
