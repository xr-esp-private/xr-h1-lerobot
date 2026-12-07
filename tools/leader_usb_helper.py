"""Root-owned, socket-activated helper for two fixed teaching USB aliases."""
import argparse
import fcntl
import json
import math
from pathlib import Path
import runpy
import signal
import socket
import struct
import time


def handle(request, mapping):
    if request == {'action':'probe'}:
        return {'ready':True, 'protocol':1}
    if not isinstance(request, dict) or set(request) != {'action', 'left', 'right', 'deadline'} or request['action'] != 'apply':
        raise ValueError('不支持的 USB 绑定请求')
    deadline = request['deadline']
    if (isinstance(deadline, bool) or not isinstance(deadline, (int, float))
            or not math.isfinite(deadline) or not 0 < deadline - time.monotonic() <= 15):
        raise ValueError('USB 绑定请求已过期，请重试')
    for side in ('left', 'right'):
        key = request[side]
        if (not isinstance(key, list) or len(key) != 4
                or any(not isinstance(v, str) or len(v) > 256 for v in key)
                or tuple(key[1:3]) != mapping['LEADER_USB']):
            raise ValueError('无效的示教 USB 身份')
    def expired(signum, frame):
        raise TimeoutError('USB 绑定操作超时，请检查设备后重试')
    previous = signal.signal(signal.SIGALRM, expired)
    try:
        signal.setitimer(signal.ITIMER_REAL, max(.001, deadline - time.monotonic()))
        with open('/run/xr-leader-usb.lock', 'a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return mapping['apply_selected'](request['left'], request['right'])
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--uid', type=int, required=True)
    args = parser.parse_args()
    connection = socket.socket(fileno=0)
    connection.settimeout(30)
    try:
        _, uid, _ = struct.unpack('3i', connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid not in (0, args.uid):
            raise ValueError('无权修改示教 USB 绑定')
        with connection.makefile('rb') as stream:
            raw = stream.readline(16385)
        if len(raw) > 16384 or not raw.endswith(b'\n'):
            raise ValueError('USB 绑定请求过长或不完整')
        # Both files are installed root-owned; never import from the user repo.
        mapping = runpy.run_path(str(Path(__file__).with_name('map_leader_serial.py')))
        result = handle(json.loads(raw), mapping)
        response = {'ok':True, 'result':result}
    except Exception as exc:
        response = {'ok':False, 'error':str(exc)[:400]}
    connection.sendall((json.dumps(response, ensure_ascii=False) + '\n').encode())


if __name__ == '__main__':
    main()
