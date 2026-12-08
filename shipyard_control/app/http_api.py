# -*- coding: utf-8 -*-
"""
HTTP 서버
  GET  /                관리자 대시보드          GET /worker   작업자 화면     GET /qr  QR 인쇄
  GET  /api/state       전체 상태(JSON)          GET /api/stream  실시간 상태(SSE)
  GET  /api/map.png     맵 이미지                GET /api/info    접속 주소
  GET  /api/preflight   시연 전 점검 항목        POST /api/hello  작업자 휴대폰 접속 알림
  POST /api/...         명령 (아래 ROUTES)
"""
import json
import os
import re
import socket
import time
import traceback

from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
from urllib.parse import urlparse

from .core import ApiError

CTYPES = {
    '.html': 'text/html; charset=utf-8', '.js': 'application/javascript; charset=utf-8',
    '.css': 'text/css; charset=utf-8', '.png': 'image/png', '.svg': 'image/svg+xml',
    '.json': 'application/json; charset=utf-8', '.ico': 'image/x-icon', '.txt': 'text/plain; charset=utf-8',
}
PAGES = {'/': '/admin.html', '/admin': '/admin.html', '/worker': '/worker.html', '/qr': '/qr.html'}


def _num(b, k):
    try:
        return float(b[k])
    except (KeyError, TypeError, ValueError):
        raise ApiError(u'%s 값이 필요합니다' % k, 400)


ROUTES = [  # (정규식, 처리 함수(core, id, body))
    (r'/api/orders', lambda c, i, b: c.create_order(b)),
    (r'/api/orders/(\d+)/start', lambda c, i, b: c.start_order(i)),
    (r'/api/orders/(\d+)/depart', lambda c, i, b: c.depart(i)),
    (r'/api/orders/(\d+)/cancel', lambda c, i, b: c.cancel_order(i)),
    (r'/api/orders/(\d+)/priority', lambda c, i, b: c.set_priority(i, b.get('priority', 2))),
    (r'/api/orders/(\d+)/loaded', lambda c, i, b: c.worker_done(None, i, 'loading', 'admin')),
    (r'/api/orders/(\d+)/unloaded', lambda c, i, b: c.worker_done(None, i, 'unloading', 'admin')),
    (r'/api/worker/(\d+)/loaded', lambda c, i, b: c.worker_done(i, b.get('order_id'), 'loading', 'worker')),
    (r'/api/worker/(\d+)/unloaded', lambda c, i, b: c.worker_done(i, b.get('order_id'), 'unloading', 'worker')),
    (r'/api/worker/(\d+)/issue', lambda c, i, b: c.report_issue(i, b.get('message'))),
    (r'/api/worker/(\d+)/estop', lambda c, i, b: c.estop('worker', i)),
    (r'/api/robot/estop', lambda c, i, b: c.estop()),
    (r'/api/robot/resume', lambda c, i, b: c.resume()),
    (r'/api/robot/retry', lambda c, i, b: c.resume()),
    (r'/api/robot/arrived', lambda c, i, b: c.mark_arrived()),
    (r'/api/robot/home', lambda c, i, b: c.robot_home()),
    (r'/api/robot/move', lambda c, i, b: c.robot_move(b.get('station_id'))),
    (r'/api/robot/goto', lambda c, i, b: c.robot_goto(_num(b, 'x'), _num(b, 'y'), _num(b, 'yaw'))),
    (r'/api/robot/initialpose', lambda c, i, b: c.set_initial_pose(_num(b, 'x'), _num(b, 'y'), _num(b, 'yaw'))),
    (r'/api/robot/fault', lambda c, i, b: c.inject_fault()),
    (r'/api/alerts/(\d+)/ack', lambda c, i, b: c.ack_alert(i)),
    (r'/api/settings', lambda c, i, b: c.update_settings(b)),
    (r'/api/mode', lambda c, i, b: c.set_mode(b.get('mode'), b.get('robot_host'))),
    (r'/api/stations', lambda c, i, b: c.add_station(b)),
    (r'/api/stations/(\d+)', lambda c, i, b: c.update_station(i, b)),
    (r'/api/stations/(\d+)/delete', lambda c, i, b: c.delete_station(i)),
    (r'/api/stations/(\d+)/from_robot', lambda c, i, b: c.station_from_robot(i)),
    (r'/api/demo/seed', lambda c, i, b: c.seed_orders()),
    (r'/api/demo/reset', lambda c, i, b: c.reset()),
    (r'/api/demo/prepare', lambda c, i, b: c.demo_prepare()),
    (r'/api/bye', lambda c, i, b: c.client_bye(b.get('id'))),
]
ROUTES = [(re.compile('^' + p + '$'), f) for p, f in ROUTES]


def lan_ips():
    """다른 기기(폰)에서 접속할 이 PC 의 주소 후보"""
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('10.255.255.255', 1))  # 실제로 보내지 않음, 기본 경로의 내 IP 확인용
        ips.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips and not ip.startswith('127.'):
                ips.append(ip)
    except OSError:
        pass
    return ips or ['127.0.0.1']


class Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = (os.name != 'nt')  # Windows 에선 같은 포트 중복 실행 방지


def make_server(core, port, web_dir):
    class Handler(BaseHTTPRequestHandler):
        server_version = 'YardControl/1.0'

        def log_message(self, fmt, *args):
            pass

        def _send(self, code, body, ctype='application/json; charset=utf-8'):
            if isinstance(body, (dict, list)):
                body = json.dumps(body, ensure_ascii=False).encode('utf-8')
            elif isinstance(body, str):
                body = body.encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlparse(self.path).path
            try:
                if path == '/api/state':
                    return self._send(200, core.snapshot())
                if path == '/api/stream':
                    return self._stream()
                if path == '/api/map.png':
                    png = core.map_png()
                    return self._send(200, png, 'image/png') if png else self._send(404, {'error': u'맵이 없습니다'})
                if path == '/api/preflight':
                    return self._send(200, core.preflight(lan_ips()))
                if path == '/api/info':
                    return self._send(200, {'ips': lan_ips(), 'port': core.port})
                return self._static(PAGES.get(path, path))
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
            except Exception:
                traceback.print_exc()
                try:
                    self._send(500, {'error': u'서버 오류'})
                except Exception:
                    pass

        def do_POST(self):
            path = urlparse(self.path).path
            try:
                n = int(self.headers.get('Content-Length') or 0)
                body = json.loads(self.rfile.read(n).decode('utf-8') or '{}') if n else {}
                if not isinstance(body, dict):
                    raise ApiError(u'잘못된 요청입니다', 400)
            except (ValueError, UnicodeDecodeError):
                return self._send(400, {'error': u'잘못된 요청입니다'})
            except ApiError as e:
                return self._send(e.code, {'error': e.message})
            if path == '/api/hello':   # 작업자 휴대폰 접속 알림 (10초마다)
                try:
                    core.client_hello(body.get('id'), body.get('kind'), body.get('station'), self.client_address[0])
                    return self._send(200, {'ok': True})
                except ApiError as e:
                    return self._send(e.code, {'error': e.message})
            for rx, fn in ROUTES:
                m = rx.match(path)
                if m:
                    try:
                        res = fn(core, int(m.group(1)) if m.groups() else None, body)
                        out = {'ok': True}
                        if isinstance(res, dict):
                            out.update(res)
                        return self._send(200, out)
                    except ApiError as e:
                        return self._send(e.code, {'error': e.message})
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        return
                    except Exception as e:
                        traceback.print_exc()
                        return self._send(500, {'error': u'서버 오류: %s' % e})
            self._send(404, {'error': u'없는 기능입니다'})

        def _static(self, path):
            rel = os.path.normpath(path.lstrip('/')).replace('\\', '/')
            if rel.startswith('..') or os.path.isabs(rel) or rel in ('.', ''):
                return self._send(404, {'error': 'not found'})
            fp = os.path.join(web_dir, rel)
            if not os.path.isfile(fp):
                return self._send(404, {'error': 'not found'})
            with open(fp, 'rb') as f:
                data = f.read()
            self._send(200, data, CTYPES.get(os.path.splitext(fp)[1].lower(), 'application/octet-stream'))

        def _sse(self, name, obj):
            self.wfile.write(('event: %s\ndata: %s\n\n' % (name, json.dumps(obj, ensure_ascii=False))).encode('utf-8'))

        def _stream(self):
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Connection', 'keep-alive')
            self.end_headers()
            seen, last_pose, last_ping = -1, 0.0, time.time()
            try:
                self.wfile.write(b'retry: 2000\n\n')
                while True:
                    v = core.hub.wait(seen, 0.2)
                    if v != seen:
                        seen = v
                        self._sse('state', core.snapshot())
                    now = time.time()
                    if now - last_pose >= 0.18:
                        self._sse('pose', core.pose_view())
                        last_pose = now
                    if now - last_ping > 15:
                        self.wfile.write(b': ping\n\n')
                        last_ping = now
                    self.wfile.flush()
            except (OSError, ValueError):
                return

    return Server(('0.0.0.0', port), Handler)
