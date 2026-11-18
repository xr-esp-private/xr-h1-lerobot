"""Bounded HTTPS identification and proof of an existing pairing."""

import hashlib
import http.client
import io
import json
import re
import secrets
import socket
import ssl
import time

WEB_PORT = 8092
PEER_PORT = 8094
MAX_REPLY = 8192
# The leaf is pinned explicitly on the connection carrying a credential. Public
# identity probes on unknown devices carry no credential and establish no trust.
IDENTIFICATION_TLS = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
IDENTIFICATION_TLS.check_hostname = False
IDENTIFICATION_TLS.verify_mode = ssl.CERT_NONE


class DeadlineReader(io.RawIOBase):
    def __init__(self, tls, deadline):
        self.tls = tls
        self.deadline = deadline
        self.budget = MAX_REPLY + 8192

    def readable(self):
        return True

    def readinto(self, buffer):
        self.tls.settimeout(remaining(self.deadline))
        if self.budget <= 0:
            raise ValueError("设备身份响应过大")
        count = self.tls.recv_into(memoryview(buffer)[:self.budget])
        self.budget -= count
        return count

    def makefile(self, _mode):
        return io.BufferedReader(self)


def remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError("设备探测超时")
    return seconds


def probe(lan, host, path, deadline, *, fingerprint=None, token=None):
    if token is not None and (fingerprint is None or not re.fullmatch(r"[A-Za-z0-9_-]+", token)):
        raise ValueError("设备令牌格式或固定证书无效")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as conn:
        if lan is not None:
            if hasattr(socket, "SO_BINDTODEVICE"):
                try:
                    conn.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, lan.name.encode() + b"\0")
                except PermissionError:
                    # Older Linux kernels restrict interface binding for unprivileged services.
                    pass
            conn.bind((lan.host, 0))
        conn.settimeout(remaining(deadline))
        conn.connect((host, PEER_PORT))
        conn.settimeout(remaining(deadline))
        with IDENTIFICATION_TLS.wrap_socket(conn, server_hostname=host) as tls:
            actual = hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest()
            if fingerprint is not None and not secrets.compare_digest(actual, fingerprint):
                raise ValueError("对端证书指纹变化")
            authorization = f"Authorization: Bearer {token}\r\n" if token is not None else ""
            request = f"GET /api/v1/{path} HTTP/1.1\r\nHost: {host}:{PEER_PORT}\r\n{authorization}Connection: close\r\n\r\n"
            tls.settimeout(remaining(deadline))
            tls.sendall(request.encode("ascii"))
            with http.client.HTTPResponse(DeadlineReader(tls, deadline)) as reply:
                reply.begin()
                if reply.status != 200:
                    raise ValueError(f"设备身份接口返回 HTTP {reply.status}")
                body = reply.read(MAX_REPLY + 1)
    if len(body) > MAX_REPLY:
        raise ValueError("设备身份响应过大")
    try:
        identity = json.loads(body)
    except RecursionError as exc:
        raise ValueError("设备身份响应嵌套过深") from exc
    if not isinstance(identity, dict):
        raise ValueError("设备身份响应无效")
    return identity, actual
