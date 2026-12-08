# -*- coding: utf-8 -*-
"""
실제 LIMO 연결 (rosbridge WebSocket)
  보냄: /move_base/goal(목표, 고유 ID), /move_base/cancel, /initialpose, /cmd_vel(비상정지)
  받음: /nav_web_server/robot_pose(위치), /amcl_pose(대체), /move_base/result(도착/실패),
        /move_base/GlobalPlanner/plan(경로), /limo_status(배터리)
  맵:   LIMO 웹서버(http://LIMO:8000)에서 현재 주행 맵 파일을 받아 캐시
LIMO 쪽은 limo_navigation_diff_web.launch (또는 바탕화면 web_navigation 바로가기) 로 실행
"""
from __future__ import division

import io
import json
import math
import os
import re
import socket
import threading
import time
import traceback

try:
    from urllib.request import urlopen
    from urllib.parse import quote
except ImportError:  # pragma: no cover
    from urllib2 import urlopen
    from urllib import quote

from .wsclient import WebSocket, WSClosed

ADVERTISE = [
    ('/move_base/goal', 'move_base_msgs/MoveBaseActionGoal'),
    ('/move_base/cancel', 'actionlib_msgs/GoalID'),
    ('/initialpose', 'geometry_msgs/PoseWithCovarianceStamped'),
    ('/cmd_vel', 'geometry_msgs/Twist'),
]
SUBSCRIBE = [  # (토픽, 타입, throttle ms)
    ('/nav_web_server/robot_pose', 'geometry_msgs/PoseStamped', 100),
    ('/amcl_pose', 'geometry_msgs/PoseWithCovarianceStamped', 200),
    ('/move_base/result', 'move_base_msgs/MoveBaseActionResult', 0),
    ('/move_base/GlobalPlanner/plan', 'nav_msgs/Path', 1000),
    ('/limo_status', 'limo_base/LimoStatus', 1000),
    ('/move_base/status', 'actionlib_msgs/GoalStatusArray', 1000),   # move_base 가 살아 있는지
]
RESULT_MAP = {2: 'cancelled', 3: 'succeeded', 4: 'aborted', 5: 'aborted', 8: 'cancelled', 9: 'aborted'}


def _quat(yaw):
    return {'x': 0.0, 'y': 0.0, 'z': math.sin(yaw / 2.0), 'w': math.cos(yaw / 2.0)}


def _yaw(q):
    return math.atan2(2 * (q['w'] * q['z'] + q['x'] * q['y']), 1 - 2 * (q['y'] ** 2 + q['z'] ** 2))


class RosRobot(object):
    kind = 'real'

    def __init__(self, cfg, data_dir, host):
        self.cfg = cfg
        self.host = host
        self.port = int(cfg.get('rosbridge_port', 9090))
        self.web_port = int(cfg.get('robot_web_port', 8000))
        self.map_dir = os.path.join(data_dir, 'map_cache')
        self.lock = threading.Lock()
        self.connected = False
        self.info = '연결 중… (%s:%d)' % (host, self.port)
        self.pose = None
        self.pose_src = None
        self._tf_ts = 0.0
        self.path = []
        self.path_version = 0
        self.battery = None
        self.gid = None
        self.ws = None
        self.on_result = None
        self.on_change = None
        self.on_map = None
        self.map_error = None   # 맵을 못 받았을 때 이유 (받으면 None)
        self.map_name = None    # 받은 맵 이름
        self._nav_ts = 0.0      # 마지막 /move_base/status 받은 시각
        self._conn_ts = 0.0
        self._stop = False
        th = threading.Thread(target=self._run, name='ros-robot')
        th.daemon = True
        th.start()

    # ── 상태 ──
    def status(self):
        with self.lock:
            return {'connected': self.connected, 'pose': dict(self.pose) if self.pose else None,
                    'pose_src': self.pose_src, 'path': list(self.path), 'path_version': self.path_version,
                    'battery': self.battery, 'moving': self.gid is not None, 'odom': None, 'info': self.info,
                    'map_error': self.map_error if self.connected else None, 'nav_ready': self._nav_ready(),
                    'pose_ok': self._pose_ok()}

    def _pose_ok(self):
        """위치가 계속 들어오는지: True/False, 막 연결돼서 아직 모르면 None
        (LIMO 웹서버의 TF 위치는 5 Hz 로 계속 옴. 그게 없고 amcl 만 있으면 위치가 있기만 하면 됨)"""
        if not self.connected:
            return None
        now = time.time()
        if now - self._conn_ts < 5.0:
            return None
        if self._tf_ts:
            return now - self._tf_ts < 3.0
        return self.pose is not None

    def _nav_ready(self):
        """move_base 응답 여부: True/False, 막 연결돼서 아직 모르면 None"""
        if not self.connected:
            return None
        now = time.time()
        if now - self._nav_ts < 4.0:
            return True
        return None if now - self._conn_ts < 4.0 else False

    # ── 명령 ──
    def go_to(self, x, y, yaw, gid):
        with self.lock:
            self.gid = gid
            self.path = []
            self.path_version += 1
        ok = self._publish('/move_base/goal', {
            'header': {'frame_id': 'map'},
            'goal_id': {'id': gid},
            'goal': {'target_pose': {'header': {'frame_id': 'map'},
                                     'pose': {'position': {'x': float(x), 'y': float(y), 'z': 0.0},
                                              'orientation': _quat(float(yaw))}}}})
        self._changed()
        if not ok:
            t = threading.Timer(0.2, self._fail, args=(gid,))
            t.daemon = True
            t.start()

    def cancel(self):
        """조용히 멈춤 (결과 콜백 없음)"""
        with self.lock:
            gid = self.gid
            self.gid = None
            self.path = []
            self.path_version += 1
        if gid:
            self._publish('/move_base/cancel', {'id': gid})
        self._changed()

    def estop(self):
        self._publish('/move_base/cancel', {'id': ''})  # 모든 목표 취소
        with self.lock:
            self.gid = None
            self.path = []
            self.path_version += 1
        zero = {'linear': {'x': 0.0, 'y': 0.0, 'z': 0.0}, 'angular': {'x': 0.0, 'y': 0.0, 'z': 0.0}}

        def burst():
            for _ in range(5):
                self._publish('/cmd_vel', zero)
                time.sleep(0.1)
        th = threading.Thread(target=burst)
        th.daemon = True
        th.start()
        self._changed()

    def set_initial_pose(self, x, y, yaw):
        cov = [0.0] * 36
        cov[0], cov[7], cov[35] = 0.25, 0.25, 0.06853891945200942  # RViz 2D Pose Estimate 와 동일
        self._publish('/initialpose', {
            'header': {'frame_id': 'map'},
            'pose': {'pose': {'position': {'x': float(x), 'y': float(y), 'z': 0.0},
                              'orientation': _quat(float(yaw))}, 'covariance': cov}})

    def inject_fault(self):
        return False

    def shutdown(self):
        self._stop = True
        ws = self.ws
        if ws:
            ws.close()

    # ── 내부 ──
    def _changed(self):
        cb = self.on_change
        if cb:
            cb()

    def _fail(self, gid):
        with self.lock:
            mine = gid == self.gid
            if mine:
                self.gid = None
        if mine and self.on_result:
            self.on_result(gid, 'aborted')

    def _publish(self, topic, msg):
        ws = self.ws
        if ws is None:
            return False
        try:
            ws.send_json({'op': 'publish', 'topic': topic, 'msg': msg})
            return True
        except Exception:
            return False

    def _set_conn(self, ok, info):
        with self.lock:
            changed = self.connected != ok or self.info != info
            if ok and not self.connected:
                self._conn_ts = time.time()
            self.connected = ok
            self.info = info
            if not ok:
                self.pose = None
                self._tf_ts = 0.0
        if changed:
            self._changed()

    def _sleep(self, sec):
        end = time.time() + sec
        while not self._stop and time.time() < end:
            time.sleep(0.1)

    def _run(self):
        while not self._stop:
            try:
                ws = WebSocket(self.host, self.port, '/', timeout=3.0)
            except Exception as e:
                self._set_conn(False, 'rosbridge 연결 실패 (%s:%d) — %s' % (self.host, self.port, e))
                self._sleep(3)
                continue
            err = None
            try:
                ws.sock.settimeout(2.0)
                for t, typ in ADVERTISE:
                    ws.send_json({'op': 'advertise', 'topic': t, 'type': typ})
                for t, typ, thr in SUBSCRIBE:
                    d = {'op': 'subscribe', 'topic': t, 'type': typ}
                    if thr:
                        d['throttle_rate'] = thr
                        d['queue_length'] = 1
                    ws.send_json(d)
                self.ws = ws
                self._set_conn(True, None)
                th = threading.Thread(target=self._map_loop, args=(ws,), name='map-fetch')
                th.daemon = True
                th.start()
                while not self._stop:
                    try:
                        op, data = ws.recv()
                    except socket.timeout:
                        if time.time() - ws.last_rx > 7:
                            raise WSClosed('응답 없음')
                        ws.ping()
                        continue
                    if op == 0x1:
                        self._handle(data)
            except Exception as e:
                err = str(e) or e.__class__.__name__
            finally:
                self.ws = None
                ws.close()
            if not self._stop:
                self._set_conn(False, '연결 끊김 — 다시 연결 중 (%s)' % err)
                self._sleep(2)

    def _set_pose(self, p, src):
        if not p:
            return
        try:
            pose = {'x': p['position']['x'], 'y': p['position']['y'], 'yaw': _yaw(p['orientation'])}
        except (KeyError, TypeError):
            return
        with self.lock:
            self.pose = pose
            self.pose_src = src
            if src == 'tf':
                self._tf_ts = time.time()

    def _handle(self, raw):
        try:
            m = json.loads(raw.decode('utf-8'))
        except ValueError:
            return
        if m.get('op') != 'publish':
            return
        t = m.get('topic')
        msg = m.get('msg') or {}
        if t == '/nav_web_server/robot_pose':
            self._set_pose(msg.get('pose'), 'tf')
        elif t == '/amcl_pose':
            if time.time() - self._tf_ts > 2.0:
                self._set_pose((msg.get('pose') or {}).get('pose'), 'amcl')
        elif t == '/move_base/result':
            st = msg.get('status') or {}
            gid = (st.get('goal_id') or {}).get('id')
            res = RESULT_MAP.get(st.get('status'))
            with self.lock:
                mine = bool(res and gid and gid == self.gid)
                if mine:
                    self.gid = None
                    self.path = []
                    self.path_version += 1
            if mine:
                self._changed()
                if self.on_result:
                    self.on_result(gid, res)
        elif t == '/move_base/GlobalPlanner/plan':
            try:
                pts = [(p['pose']['position']['x'], p['pose']['position']['y']) for p in msg.get('poses') or []]
            except (KeyError, TypeError):
                return
            if len(pts) > 150:
                step = len(pts) / 150.0
                pts = [pts[int(i * step)] for i in range(150)] + [pts[-1]]
            with self.lock:
                if self.gid is None:
                    return
                self.path = pts
                self.path_version += 1
            self._changed()
        elif t == '/move_base/status':
            self._nav_ts = time.time()
        elif t == '/limo_status':
            v = msg.get('battery_voltage')
            with self.lock:
                self.battery = round(float(v), 2) if v else None

    def _map_loop(self, ws):
        """연결될 때마다 맵을 받음. LIMO 웹서버가 늦게 뜨는 경우를 위해 받을 때까지 다시 시도"""
        tries = 0
        while not self._stop and self.ws is ws:
            if self._fetch_map():
                return
            tries += 1
            self._sleep(3 if tries < 5 else 10)

    def _fetch_map(self):
        """LIMO 웹서버에서 현재 주행 맵(.yaml/.pgm)을 받아 data/map_cache 에 저장. 끝났으면 True"""
        base = 'http://%s:%d' % (self.host, self.web_port)
        try:
            info = json.loads(urlopen(base + '/api/maps', timeout=5).read().decode('utf-8'))
            name = info.get('active')
            if not name:
                with self.lock:
                    self.map_error = u'LIMO가 맵 작성 모드입니다 (주행 맵 없음)' if info.get('mode') == 'mapping' else None
                self._changed()
                return True
            safe = re.sub(r'[^A-Za-z0-9_\-]', '_', name)
            yaml_txt = urlopen(base + '/maps/%s.yaml' % quote(name), timeout=5).read().decode('utf-8')
            pgm = urlopen(base + '/maps/%s.pgm' % quote(name), timeout=30).read()
            if not os.path.isdir(self.map_dir):
                os.makedirs(self.map_dir)
            with open(os.path.join(self.map_dir, safe + '.pgm'), 'wb') as f:
                f.write(pgm)
            yaml_txt = re.sub(r'^image:.*$', 'image: %s.pgm' % safe, yaml_txt, flags=re.M)
            yaml_path = os.path.join(self.map_dir, safe + '.yaml')
            with io.open(yaml_path, 'w', encoding='utf-8') as f:
                f.write(yaml_txt)
            with self.lock:
                self.map_error = None
                self.map_name = name
            if self.on_map:
                self.on_map(yaml_path)
            self._changed()
            return True
        except Exception as e:
            with self.lock:
                self.map_error = u'LIMO 웹서버(%s)에서 맵을 받지 못했습니다 — %s' % (base, e)
            self._changed()
            return False
