# -*- coding: utf-8 -*-
"""표준 라이브러리만 쓰는 최소 WebSocket 클라이언트 (LIMO rosbridge 연결용, RFC 6455)"""
import base64
import hashlib
import json
import os
import socket
import struct
import threading
import time

_GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'


class WSClosed(Exception):
    pass


def _mask(payload, key):
    n = len(payload)
    if n == 0:
        return b''
    k = (key * (n // 4 + 1))[:n]
    return (int.from_bytes(payload, 'big') ^ int.from_bytes(k, 'big')).to_bytes(n, 'big')


class WebSocket(object):
    def __init__(self, host, port, path='/', timeout=5.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.send_lock = threading.Lock()
        self._buf = b''
        self._frag = None
        self._frag_op = None
        self.last_rx = time.time()
        key = base64.b64encode(os.urandom(16)).decode('ascii')
        req = ('GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
               'Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n') % (path, host, port, key)
        self.sock.sendall(req.encode('ascii'))
        resp = b''
        while b'\r\n\r\n' not in resp:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise WSClosed('핸드셰이크 중 연결이 끊겼습니다')
            resp += chunk
            if len(resp) > 65536:
                raise WSClosed('핸드셰이크 응답이 너무 깁니다')
        head, self._buf = resp.split(b'\r\n\r\n', 1)
        lines = head.decode('latin-1').split('\r\n')
        parts = lines[0].split()
        if len(parts) < 2 or parts[1] != '101':
            raise WSClosed('WebSocket 연결 거부: ' + lines[0])
        headers = {}
        for line in lines[1:]:
            k, _, v = line.partition(':')
            headers[k.strip().lower()] = v.strip()
        expect = base64.b64encode(hashlib.sha1((key + _GUID).encode('ascii')).digest()).decode('ascii')
        if headers.get('sec-websocket-accept') != expect:
            raise WSClosed('WebSocket 핸드셰이크 키 불일치')

    # ── 보내기 ──
    def _send_frame(self, op, payload):
        n = len(payload)
        hdr = bytearray([0x80 | op])
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr += struct.pack('>H', n)
        else:
            hdr.append(0x80 | 127)
            hdr += struct.pack('>Q', n)
        key = os.urandom(4)
        with self.send_lock:
            self.sock.sendall(bytes(hdr) + key + _mask(payload, key))

    def send_text(self, text):
        self._send_frame(0x1, text.encode('utf-8'))

    def send_json(self, obj):
        self.send_text(json.dumps(obj))

    def ping(self):
        self._send_frame(0x9, b'yc')

    # ── 받기 ──
    def _fill(self, n):
        """버퍼에 n 바이트가 찰 때까지 읽음 (소비하지 않음 → 타임아웃이 나도 상태 유지)"""
        while len(self._buf) < n:
            chunk = self.sock.recv(max(65536, n - len(self._buf)))
            if not chunk:
                raise WSClosed('연결이 끊겼습니다')
            self._buf += chunk

    def recv(self):
        """완성된 메시지 하나 → (opcode, bytes). 타임아웃이면 socket.timeout"""
        while True:
            self._fill(2)
            b1, b2 = self._buf[0], self._buf[1]
            fin, op = b1 & 0x80, b1 & 0x0F
            masked, ln = b2 & 0x80, b2 & 0x7F
            hl = 2
            if ln == 126:
                self._fill(4)
                ln = struct.unpack('>H', self._buf[2:4])[0]
                hl = 4
            elif ln == 127:
                self._fill(10)
                ln = struct.unpack('>Q', self._buf[2:10])[0]
                hl = 10
            if masked:
                hl += 4
            self._fill(hl + ln)
            payload = self._buf[hl:hl + ln]
            if masked:
                payload = _mask(payload, self._buf[hl - 4:hl])
            self._buf = self._buf[hl + ln:]
            self.last_rx = time.time()
            if op == 0x9:      # ping → pong
                self._send_frame(0xA, payload)
                continue
            if op == 0xA:      # pong
                continue
            if op == 0x8:      # close
                try:
                    self._send_frame(0x8, b'')
                except OSError:
                    pass
                raise WSClosed('서버가 연결을 닫았습니다')
            if op in (0x1, 0x2):
                if fin:
                    return op, payload
                self._frag_op, self._frag = op, [payload]
                continue
            if op == 0x0 and self._frag is not None:
                self._frag.append(payload)
                if fin:
                    data, op2 = b''.join(self._frag), self._frag_op
                    self._frag = self._frag_op = None
                    return op2, data

    def close(self):
        try:
            self._send_frame(0x8, b'')
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass
