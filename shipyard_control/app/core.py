# -*- coding: utf-8 -*-
"""
관제 핵심 로직
  운송 오더 흐름:  대기 → 출발지 이동 → 적치 중 → (작업자: 적치 완료) → 출발 승인 대기
                  → (관리자: 출발) → 운송 중 → 하역 중 → (작업자: 하역 완료) → 완료
  - 로봇(가상/실제)에 이동 지시, 도착/실패 처리
  - 관리자 알림(바로 실행할 버튼 포함), 이벤트 기록, KPI, 예상 일정
"""
from __future__ import division

import math
import os
import re
import threading
import time
import traceback

from .db import DB
from .mapdata import MapData, make_demo_map, DEMO_NAME, DEMO_STATIONS, path_length, remaining_along
from .sim_robot import SimRobot
from .ros_robot import RosRobot

STATUS_LABEL = {
    'queued': u'대기', 'to_pickup': u'출발지 이동', 'loading': u'적치 중', 'wait_depart': u'출발 승인 대기',
    'to_dropoff': u'운송 중', 'unloading': u'하역 중', 'done': u'완료', 'cancelled': u'취소',
}
ACTIVE = ('to_pickup', 'loading', 'wait_depart', 'to_dropoff', 'unloading')
STEP_INDEX = {'to_pickup': 0, 'loading': 1, 'wait_depart': 2, 'to_dropoff': 3, 'unloading': 4, 'done': 5}
KIND_LABEL = {
    'warehouse': u'자재창고', 'cutting': u'절단장', 'assembly': u'블록 조립장',
    'painting': u'도장장', 'shipping': u'출하장', 'home': u'대기 장소', 'etc': u'기타',
}
PRIORITY_LABEL = {1: u'긴급', 2: u'보통', 3: u'낮음'}
POINT_NAME = u'지정 위치'
ACTOR_LABEL = {'admin': u'관리자', 'worker': u'작업자', 'robot': u'로봇', 'system': u'시스템'}


def _ro(word):
    """조사 '(으)로': 절단장→절단장으로, 자재창고 B→자재창고 B로"""
    if not word:
        return word
    c = word[-1]
    if u'가' <= c <= u'힣':
        return word + (u'로' if (ord(c) - 0xAC00) % 28 in (0, 8) else u'으로')
    if c.isdigit():
        return word + (u'으로' if c in '036' else u'로')
    if c.upper() in 'MN':
        return word + u'으로'
    return word + u'로'


class ApiError(Exception):
    def __init__(self, message, code=409):
        Exception.__init__(self, message)
        self.message = message
        self.code = code


PHASE_TS = (('to_pickup', 'started_ts', 'pickup_ts'), ('loading', 'pickup_ts', 'loaded_ts'),
            ('wait_depart', 'loaded_ts', 'departed_ts'), ('to_dropoff', 'departed_ts', 'dropoff_ts'),
            ('unloading', 'dropoff_ts', 'done_ts'))


def _actual_segs(o, now=None):
    """기록된 시각으로 만든 실제 구간. 진행 중인 단계는 now 까지(live), 취소된 오더는 취소 시각까지"""
    segs = []
    for k, a, b in PHASE_TS:
        s, e = o[a], o[b]
        if s is None:
            continue
        if e is None:
            if o['status'] == k and now is not None:
                segs.append({'k': k, 's': s, 'e': max(s, now), 'live': True})
            elif o['status'] == 'cancelled' and o['done_ts'] and o['done_ts'] >= s:
                segs.append({'k': k, 's': s, 'e': o['done_ts']})
                break
            continue
        if e >= s:
            segs.append({'k': k, 's': s, 'e': e})
    return segs


class Hub(object):
    """상태가 바뀌면 대기 중인 SSE 연결들을 깨움"""

    def __init__(self):
        self.cond = threading.Condition()
        self.version = 0

    def bump(self):
        with self.cond:
            self.version += 1
            self.cond.notify_all()

    def wait(self, seen, timeout):
        with self.cond:
            if self.version == seen:
                self.cond.wait(timeout)
            return self.version


class Core(object):
    def __init__(self, cfg, data_dir):
        self.cfg = cfg
        self.data_dir = data_dir
        self.lock = threading.RLock()
        self.hub = Hub()
        self.db = DB(os.path.join(data_dir, 'control.db'))
        self.port = cfg.get('port', 8080)
        self.robot = None
        self.mode = None
        self.robot_host = self.db.get('robot_host', cfg.get('robot_host'))
        self.map = None
        self.map_version = 0
        self._dist_cache = {}
        self.leg = None            # 진행 중인 이동 {kind: pickup|dropoff|home|move, order_id, station_id, gid, ...}
        self.stopped = False       # 비상정지/모드 전환으로 이동이 멈춘 상태 (leg 유지, 재개 가능)
        self.nav_error = None      # 주행 실패 사유 (leg 유지, 재시도 가능)
        self.at_station = None     # 마지막으로 도착한 스테이션
        self.alerts = []
        self._alert_seq = 0
        self._gid_seq = 0
        self._was_connected = None
        self.auto_mode = bool(self.db.get('auto_mode', False))
        self.clients = {}          # 접속한 작업자 휴대폰 {id: {kind, station, addr, since, seen}}
        self._seed_stations()
        self.home_id = self._valid_home(self.db.get('home_id'))
        self._recover()
        self._running = True
        th = threading.Thread(target=self._watch, name='watch')
        th.daemon = True
        th.start()

    # ═════════════════════════ 초기화 ═════════════════════════
    def _seed_stations(self):
        if self.db.one('SELECT id FROM stations LIMIT 1'):
            return
        for i, (name, kind, x, y, deg) in enumerate(DEMO_STATIONS):
            self.db.run('INSERT INTO stations(name, kind, x, y, yaw, sort) VALUES(?,?,?,?,?,?)',
                        (name, kind, x, y, math.radians(deg), i))
        self.db.set('stations_map', DEMO_NAME)

    def _valid_home(self, sid):
        if sid and self.db.one('SELECT id FROM stations WHERE id=?', (sid,)):
            return sid
        r = self.db.one("SELECT id FROM stations WHERE kind='home' ORDER BY sort, id LIMIT 1")
        return r['id'] if r else None

    def _recover(self):
        """서버 재시작 시 진행 중이던 오더 복구"""
        o = self._active_order()
        if not o:
            return
        s = o['status']
        if s in ('to_pickup', 'to_dropoff'):
            sid = o['src'] if s == 'to_pickup' else o['dst']
            self.leg = {'kind': 'pickup' if s == 'to_pickup' else 'dropoff', 'order_id': o['id'],
                        'station_id': sid, 'gid': None, 'total': None, 'started': time.time()}
            self.stopped = True
            self._alert('warn', 'stopped', u'서버가 다시 시작되었습니다 — [%s] 이동을 이어가려면 재개를 누르세요' % o['code'],
                        [(u'▶ 재개', '/api/robot/resume')], key='stopped')
        elif s in ('loading', 'wait_depart'):
            self.at_station = o['src']
            if s == 'wait_depart':
                self._alert_depart(o)
        elif s == 'unloading':
            self.at_station = o['dst']

    # ═════════════════════════ 모드 / 맵 ═════════════════════════
    def set_mode(self, mode, host=None):
        if mode not in ('sim', 'real'):
            raise ApiError(u'알 수 없는 모드입니다', 400)
        with self.lock:
            if host:
                host = host.strip()
                if not re.match(r'^[A-Za-z0-9.\-]+$', host):
                    raise ApiError(u'로봇 주소 형식이 잘못되었습니다', 400)
                self.robot_host = host
                self.db.set('robot_host', host)
            old = self.robot
            prev_pose = None
            if old:
                prev_pose = old.status().get('pose')
                if self.leg and not self.stopped:
                    self.stopped = True
                    self._alert('warn', 'stopped', u'모드 전환으로 이동이 멈췄습니다 — 재개를 누르면 이어서 이동합니다',
                                [(u'▶ 재개', '/api/robot/resume')], key='stopped')
                old.on_result = old.on_change = None
                old.cancel()
                old.shutdown()
            self.mode = mode
            self.db.set('mode', mode)
            self._was_connected = None
            self._resolve('conn')
            if mode == 'sim':
                if not self._is_real_map():  # 실제 맵을 받아 둔 적이 있으면 그 맵으로 (시연 대체용)
                    self._load_map(self.db.get('last_map') or None)
                r = SimRobot(self.cfg, self._plan)
                p = prev_pose or self._home_pose()
                if p:
                    r.set_initial_pose(p['x'], p['y'], p.get('yaw', 0.0))
            else:
                if self.map is None:
                    self._load_map(self.db.get('last_map') or None)
                r = RosRobot(self.cfg, self.data_dir, self.robot_host)
                r.on_map = self._on_map_file
            r.on_result = self._on_nav_result
            r.on_change = self.hub.bump
            self.robot = r
            self._event(None, 'system', 'mode', u'모드 전환: %s' % (
                u'가상 로봇' if mode == 'sim' else u'실제 로봇 (%s)' % self.robot_host))
        self.hub.bump()

    def _is_real_map(self):
        return self.map is not None and self.map.name != DEMO_NAME

    def _load_map(self, yaml_path):
        """맵 로드. 경로가 없거나 실패하면 가상 조선소 맵"""
        m = None
        if yaml_path and os.path.exists(yaml_path):
            try:
                m = MapData(yaml_path)
            except Exception:
                traceback.print_exc()
        if m is None:
            m = MapData(make_demo_map(os.path.join(self.data_dir, 'maps')))
        self._set_map(m)

    def _set_map(self, m):
        old_name = self.map.name if self.map else None
        self.map = m
        self.map_version += 1
        self._dist_cache = {}
        if m.name != DEMO_NAME:
            self.db.set('last_map', m.yaml_path)
        st_map = self.db.get('stations_map')
        if st_map and st_map != m.name:
            self._alert('warn', 'map', u"스테이션 좌표는 '%s' 맵 기준입니다. 지금 맵('%s')에서 스테이션 위치를 다시 지정하세요"
                        % (st_map, m.name), [], key='map')
        else:
            self._resolve('map')
        if old_name and old_name != m.name:
            self._event(None, 'system', 'map', u"맵 변경: '%s'" % m.name)

    def _on_map_file(self, yaml_path):
        try:
            m = MapData(yaml_path)
        except Exception:
            traceback.print_exc()
            return
        with self.lock:
            self._set_map(m)
        self.hub.bump()

    def _plan(self, sx, sy, gx, gy):
        m = self.map
        if m is None:
            return None
        return m.plan(sx, sy, gx, gy, float(self.cfg.get('planner_cell_m', 0.1)),
                      float(self.cfg.get('planner_inflate_m', 0.15)))

    def map_png(self):
        with self.lock:
            m = self.map
        return m.png() if m else None

    def _home_pose(self):
        if self.home_id:
            st = self._station_or_none(self.home_id)
            if st:
                return {'x': st['x'], 'y': st['y'], 'yaw': st['yaw']}
        if self.map:
            c = self.map.center()
            return {'x': c[0], 'y': c[1], 'yaw': 0.0}
        return None

    def shutdown(self):
        self._running = False
        with self.lock:
            if self.robot:
                self.robot.on_result = self.robot.on_change = None
                self.robot.shutdown()

    # ═════════════════════════ 조회 도우미 ═════════════════════════
    def _order(self, oid):
        try:
            oid = int(oid)
        except (TypeError, ValueError):
            raise ApiError(u'오더 번호가 잘못되었습니다', 400)
        o = self.db.one('SELECT * FROM orders WHERE id=?', (oid,))
        if not o:
            raise ApiError(u'오더를 찾을 수 없습니다', 404)
        return o

    def _active_order(self):
        return self.db.one('SELECT * FROM orders WHERE status IN (%s) ORDER BY id LIMIT 1'
                           % ','.join('?' * len(ACTIVE)), ACTIVE)

    def _queue(self):
        return self.db.all("SELECT * FROM orders WHERE status='queued' ORDER BY priority, "
                           "CASE WHEN due_ts IS NULL THEN 1 ELSE 0 END, due_ts, id")

    def _station(self, sid):
        st = self._station_or_none(sid)
        if not st:
            raise ApiError(u'스테이션을 찾을 수 없습니다', 404)
        return st

    def _station_or_none(self, sid):
        try:
            return self.db.one('SELECT * FROM stations WHERE id=?', (int(sid),))
        except (TypeError, ValueError):
            return None

    def _sname(self, sid):
        st = self._station_or_none(sid)
        return st['name'] if st else u'?'

    def _leg_target(self, leg):
        """이동 목표: 스테이션, 또는 지도에서 고른 지점(station_id 없음)"""
        if leg.get('point'):
            return dict(leg['point'], id=None, name=POINT_NAME)
        return self._station_or_none(leg['station_id'])

    def _leg_name(self, leg):
        st = self._leg_target(leg)
        return st['name'] if st else u'?'

    def _set_order(self, oid, **fields):
        fields['updated_ts'] = time.time()
        keys = list(fields.keys())
        self.db.run('UPDATE orders SET %s WHERE id=?' % ','.join('%s=?' % k for k in keys),
                    [fields[k] for k in keys] + [oid])

    def _event(self, oid, actor, kind, message):
        self.db.run('INSERT INTO events(ts, order_id, actor, kind, message) VALUES(?,?,?,?,?)',
                    (time.time(), oid, actor, kind, message))

    def _robot_connected(self):
        return bool(self.robot and self.robot.status().get('connected'))

    def _require_robot(self):
        if self.robot and self.robot.status().get('nav_ready') is False:
            raise ApiError(u'LIMO의 자율주행(move_base)이 응답하지 않습니다. LIMO에서 web_navigation_diff 바로가기를 실행했는지 확인하세요')
        self._require_robot_conn()

    def _require_robot_conn(self):
        if not self._robot_connected():
            raise ApiError(u'로봇이 연결되어 있지 않습니다')

    # ═════════════════════════ 알림 ═════════════════════════
    def _alert(self, level, kind, message, actions, key=None, sound=False):
        if key:
            self._resolve(key)
        self._alert_seq += 1
        self.alerts.insert(0, {'id': self._alert_seq, 'ts': time.time(), 'level': level, 'kind': kind,
                               'key': key, 'message': message, 'sound': bool(sound),
                               'actions': [{'label': l, 'api': u} for l, u in actions],
                               'resolved': False, 'resolved_ts': None})
        del self.alerts[50:]

    def _resolve(self, key):
        for a in self.alerts:
            if a['key'] == key and not a['resolved']:
                a['resolved'] = True
                a['resolved_ts'] = time.time()

    def _has_alert(self, key):
        return any(a['key'] == key and not a['resolved'] for a in self.alerts)

    def _alert_depart(self, o):
        self._alert('warn', 'depart', u'[%s] 적치 완료 — %s 출발 승인이 필요합니다' % (o['code'], _ro(self._sname(o['dst']))),
                    [(u'▶ %s 출발' % _ro(self._sname(o['dst'])), '/api/orders/%d/depart' % o['id'])],
                    key='depart:%d' % o['id'], sound=True)

    def _alert_next(self, message):
        actions = []
        q = self._queue()
        if q:
            actions.append((u'▶ 다음 오더 %s 시작' % q[0]['code'], '/api/orders/%d/start' % q[0]['id']))
        if self.home_id and self.at_station != self.home_id:
            actions.append((u'🏠 대기 장소로 복귀', '/api/robot/home'))
        self._alert('warn', 'next', message, actions, key='next', sound=True)

    def ack_alert(self, aid):
        with self.lock:
            for a in self.alerts:
                if a['id'] == int(aid):
                    a['resolved'] = True
                    a['resolved_ts'] = time.time()
        self.hub.bump()

    # ═════════════════════════ 이동 ═════════════════════════
    def _dispatch(self, kind, st, oid):
        self._gid_seq += 1
        gid = 'yc-%s-%s-%d-%d' % (kind, oid or 0, int(time.time()), self._gid_seq)
        p = self.robot.status().get('pose')
        dist = math.hypot(st['x'] - p['x'], st['y'] - p['y']) if p else None
        self.leg = {'kind': kind, 'order_id': oid, 'station_id': st['id'], 'gid': gid,
                    'total': dist, 'pv': None, 'started': time.time(),
                    'point': None if st['id'] else {'x': st['x'], 'y': st['y'], 'yaw': st['yaw']}}
        self.stopped = False
        self.nav_error = None
        self.at_station = None
        self._resolve('nav')
        self._resolve('stopped')
        self._resolve('slow')
        if dist is not None and dist <= float(self.cfg.get('arrive_tolerance_m', 0.3)):
            self._arrived()  # 이미 그 자리에 있음
            return
        self.robot.go_to(st['x'], st['y'], st['yaw'], gid)

    def _drop_leg(self):
        if self.leg:
            self.leg = None
            if self.robot:
                self.robot.cancel()
        self.stopped = False
        self.nav_error = None
        self._resolve('nav')
        self._resolve('stopped')
        self._resolve('slow')

    def _on_nav_result(self, gid, result):
        with self.lock:
            leg = self.leg
            if not leg or leg['gid'] != gid:
                return
            if result == 'succeeded':
                self._arrived()
            elif not self.stopped:
                reason = (u'목표 지점까지 갈 수 없습니다 (경로 막힘 또는 실패)' if result == 'aborted'
                          else u'다른 곳에서 주행 목표가 바뀌었습니다')
                self.nav_error = reason
                name = self._leg_name(leg)
                if leg['order_id']:
                    self._set_order(leg['order_id'], issue=reason)
                self._event(leg['order_id'], 'robot', 'nav_fail', u'주행 실패: %s — %s' % (name, reason))
                actions = [(u'↻ 재시도', '/api/robot/retry'), (u'✔ 도착 처리', '/api/robot/arrived')]
                if leg['order_id']:
                    actions.append((u'✕ 오더 취소', '/api/orders/%d/cancel' % leg['order_id']))
                self._alert('error', 'nav', u'주행 실패: %s — %s' % (name, reason), actions, key='nav', sound=True)
        self.hub.bump()

    def _arrived(self):
        leg = self.leg
        self.leg = None
        self.stopped = False
        self.nav_error = None
        self.at_station = leg['station_id']
        self._resolve('nav')
        self._resolve('stopped')
        self._resolve('slow')
        name = self._leg_name(leg)
        now = time.time()
        if leg['kind'] == 'pickup':
            o = self._order(leg['order_id'])
            self._set_order(o['id'], status='loading', pickup_ts=now, issue=None)
            self._event(o['id'], 'robot', 'arrived', u'[%s] %s 도착 — 적치 시작 (작업자 확인 대기)' % (o['code'], name))
        elif leg['kind'] == 'dropoff':
            o = self._order(leg['order_id'])
            self._set_order(o['id'], status='unloading', dropoff_ts=now, issue=None)
            self._event(o['id'], 'robot', 'arrived', u'[%s] %s 도착 — 하역 시작 (작업자 확인 대기)' % (o['code'], name))
        else:
            self._event(None, 'robot', 'arrived', u'%s 도착' % name)

    # ═════════════════════════ 오더 ═════════════════════════
    def create_order(self, d):
        with self.lock:
            material = (d.get('material') or u'').strip()[:60]
            if not material:
                raise ApiError(u'자재명을 입력하세요', 400)
            try:
                src = self._station(int(d.get('src')))
                dst = self._station(int(d.get('dst')))
            except (TypeError, ValueError):
                raise ApiError(u'출발지와 도착지를 선택하세요', 400)
            if src['id'] == dst['id']:
                raise ApiError(u'출발지와 도착지가 같습니다', 400)
            try:
                pr = int(d.get('priority') or 2)
            except (TypeError, ValueError):
                pr = 2
            pr = min(3, max(1, pr))
            due_ts = self._parse_due(d.get('due'))
            now = time.time()
            code = self._next_code(now)
            oid = self.db.run(
                'INSERT INTO orders(code, material, qty, src, dst, priority, due_ts, note, status, created_ts, updated_ts) '
                'VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                (code, material, (d.get('qty') or u'').strip()[:20], src['id'], dst['id'], pr, due_ts,
                 (d.get('note') or u'').strip()[:200], 'queued', now, now))
            self._event(oid, 'admin', 'created', u'[%s] 오더 등록: %s · %s → %s' % (code, material, src['name'], dst['name']))
            if self.auto_mode:
                self._auto_next()
        self.hub.bump()
        return {'id': oid, 'code': code}

    @staticmethod
    def _parse_due(s):
        if not s:
            return None
        m = re.match(r'^\s*(\d{1,2}):(\d{2})\s*$', str(s))
        if not m:
            raise ApiError(u'마감 시각은 HH:MM 형식으로 입력하세요', 400)
        lt = time.localtime()
        return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, int(m.group(1)), int(m.group(2)), 0, 0, 0, -1))

    def _next_code(self, now):
        lt = time.localtime(now)
        day0 = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
        n = self.db.one('SELECT COUNT(*) AS n FROM orders WHERE created_ts >= ?', (day0,))['n']
        return 'TO-%s-%02d' % (time.strftime('%m%d', lt), n + 1)

    def start_order(self, oid, actor='admin'):
        with self.lock:
            self._start(self._order(oid), actor)
        self.hub.bump()

    def _start(self, o, actor):
        if o['status'] != 'queued':
            raise ApiError(u'대기 중인 오더만 시작할 수 있습니다')
        act = self._active_order()
        if act:
            raise ApiError(u'진행 중인 오더 [%s]가 있습니다' % act['code'])
        self._require_robot()
        if self.leg:
            self._drop_leg()  # 복귀/이동 중이면 취소하고 바로 출발
        src = self._station(o['src'])
        self._set_order(o['id'], status='to_pickup', started_ts=time.time(), issue=None)
        self._resolve('next')
        self._event(o['id'], actor, 'start', u'[%s] 운송 시작 — %s 이동 (%s)' % (
            o['code'], _ro(src['name']), u'자동' if actor == 'system' else ACTOR_LABEL.get(actor, actor)))
        self._dispatch('pickup', src, o['id'])

    def depart(self, oid, actor='admin'):
        with self.lock:
            o = self._order(oid)
            if o['status'] != 'wait_depart':
                raise ApiError(u'출발 승인 대기 중인 오더가 아닙니다 (현재: %s)' % STATUS_LABEL.get(o['status']))
            self._require_robot()
            self._depart(o, actor)
        self.hub.bump()

    def _depart(self, o, actor):
        dst = self._station(o['dst'])
        self._set_order(o['id'], status='to_dropoff', departed_ts=time.time())
        self._resolve('depart:%d' % o['id'])
        self._event(o['id'], actor, 'depart', u'[%s] %s 출발 (%s)' % (
            o['code'], _ro(dst['name']), u'자동 승인' if actor == 'system' else u'관리자 승인'))
        self._dispatch('dropoff', dst, o['id'])

    def worker_done(self, sid, oid, what, actor='worker'):
        """작업자(또는 관리자 대리)의 적치/하역 완료 보고"""
        with self.lock:
            if oid is None:   # 오더 번호 없이 보고하면 진행 중인 오더로
                act = self._active_order()
                if not act:
                    raise ApiError(u'진행 중인 오더가 없습니다')
                oid = act['id']
            o = self._order(oid)
            now = time.time()
            who = u'작업자' if actor == 'worker' else u'관리자 대리'
            if what == 'loading':
                if o['status'] != 'loading':
                    raise ApiError(u'지금은 적치 완료를 보고할 수 없습니다 (현재: %s)' % STATUS_LABEL.get(o['status']))
                if sid is not None and int(sid) != o['src']:
                    raise ApiError(u'이 스테이션의 작업이 아닙니다')
                self._set_order(o['id'], status='wait_depart', loaded_ts=now, issue=None)
                self._event(o['id'], actor, 'loaded', u'[%s] 적치 완료 보고 (%s)' % (o['code'], who))
                o = self._order(oid)
                if self.auto_mode and self._robot_connected():
                    self._depart(o, 'system')
                else:
                    self._alert_depart(o)
            elif what == 'unloading':
                if o['status'] != 'unloading':
                    raise ApiError(u'지금은 하역 완료를 보고할 수 없습니다 (현재: %s)' % STATUS_LABEL.get(o['status']))
                if sid is not None and int(sid) != o['dst']:
                    raise ApiError(u'이 스테이션의 작업이 아닙니다')
                self._set_order(o['id'], status='done', done_ts=now, issue=None)
                self.at_station = o['dst']
                self._event(o['id'], actor, 'done', u'[%s] 하역 완료 보고 (%s) — 운송 완료' % (o['code'], who))
                if self.auto_mode:
                    self._auto_next()
                else:
                    self._alert_next(u'[%s] 하역 완료 — 로봇에 다음 지시를 내려 주세요' % o['code'])
            else:
                raise ApiError(u'알 수 없는 보고입니다', 400)
        self.hub.bump()

    def report_issue(self, sid, message):
        with self.lock:
            st = self._station(sid)
            msg = (message or u'').strip()[:200] or u'문제 발생'
            o = self._active_order()
            oid = o['id'] if o and st['id'] in (o['src'], o['dst']) else None
            if oid:
                self._set_order(oid, issue=msg)
            self._event(oid, 'worker', 'issue', u'%s 작업자 문제 보고: %s' % (st['name'], msg))
            self._alert('error', 'issue', u'%s 작업자 문제 보고: %s' % (st['name'], msg), [], sound=True)
        self.hub.bump()

    def cancel_order(self, oid):
        with self.lock:
            o = self._order(oid)
            if o['status'] in ('done', 'cancelled'):
                raise ApiError(u'이미 끝난 오더입니다')
            was_active = o['status'] in ACTIVE
            if was_active:
                if self.leg and self.leg.get('order_id') == o['id']:
                    self._drop_leg()
                self._resolve('depart:%d' % o['id'])
                self._resolve('nav')
            self._set_order(o['id'], status='cancelled', done_ts=time.time())
            self._event(o['id'], 'admin', 'cancelled', u'[%s] 오더 취소' % o['code'])
            if was_active:
                if self.auto_mode:
                    self._auto_next()
                else:
                    self._alert_next(u'[%s] 오더 취소됨 — 로봇에 다음 지시를 내려 주세요' % o['code'])
        self.hub.bump()

    def set_priority(self, oid, pr):
        with self.lock:
            o = self._order(oid)
            if o['status'] != 'queued':
                raise ApiError(u'대기 중인 오더만 우선순위를 바꿀 수 있습니다')
            pr = min(3, max(1, int(pr)))
            self._set_order(o['id'], priority=pr)
            self._event(o['id'], 'admin', 'priority', u'[%s] 우선순위 변경: %s' % (o['code'], PRIORITY_LABEL[pr]))
        self.hub.bump()

    def _auto_next(self):
        """자동 모드: 진행 중인 오더가 없으면 다음 오더 시작, 없으면 대기 장소로 복귀"""
        if self._active_order() or not self._robot_connected():
            return
        try:
            q = self._queue()
            if q:
                self._start(q[0], 'system')
            elif self.home_id and self.at_station != self.home_id and not self.leg:
                st = self._station_or_none(self.home_id)
                if st:
                    self._event(None, 'system', 'home', u'대기 중인 오더 없음 — %s 복귀 (자동)' % _ro(st['name']))
                    self._dispatch('home', st, None)
        except ApiError as e:
            self._event(None, 'system', 'auto_fail', u'자동 진행 실패: %s' % e.message)

    # ═════════════════════════ 로봇 제어 ═════════════════════════
    def robot_home(self):
        if not self.home_id:
            raise ApiError(u'대기 장소가 지정되지 않았습니다', 400)
        self.robot_move(self.home_id, kind='home')

    def robot_move(self, sid, kind='move'):
        with self.lock:
            act = self._active_order()
            if act:
                raise ApiError(u'진행 중인 오더 [%s]가 있어 이동할 수 없습니다. 먼저 완료하거나 취소하세요' % act['code'])
            self._require_robot()
            st = self._station(sid)
            if self.leg:
                self._drop_leg()
            self._resolve('next')
            self._event(None, 'admin', kind, u'%s 이동 지시' % _ro(st['name']))
            self._dispatch(kind, st, None)
        self.hub.bump()

    def robot_goto(self, x, y, yaw):
        """지도에서 고른 지점으로 이동 (실제 맵에서 스테이션 자리를 잡을 때)"""
        if not all(math.isfinite(v) for v in (x, y, yaw)):
            raise ApiError(u'위치 값이 잘못되었습니다', 400)
        with self.lock:
            act = self._active_order()
            if act:
                raise ApiError(u'진행 중인 오더 [%s]가 있어 이동할 수 없습니다. 먼저 완료하거나 취소하세요' % act['code'])
            self._require_robot()
            if self.leg:
                self._drop_leg()
            self._resolve('next')
            self._event(None, 'admin', 'move', u'지정 위치 (%.2f, %.2f) 이동 지시' % (x, y))
            self._dispatch('move', {'id': None, 'name': POINT_NAME, 'x': x, 'y': y, 'yaw': yaw}, None)
        self.hub.bump()

    def estop(self, actor='admin', sid=None):
        """비상정지. 작업자 화면에서 누르면 actor='worker', sid=그 스테이션"""
        with self.lock:
            st = self._station_or_none(sid) if actor == 'worker' else None   # 스테이션이 이상해도 정지는 반드시
            who = (u'%s 작업자' % (st['name'] if st else u'현장')) if actor == 'worker' else None
            if self.robot:
                self.stopped = bool(self.leg)
                self.robot.estop()
            self._event(self.leg['order_id'] if self.leg else None, actor, 'estop',
                        u'비상정지 (%s)' % who if who else u'비상정지')
            if self.leg:
                msg = (u'%s가 비상정지를 눌렀습니다 — 안전을 확인한 뒤 재개하세요' % who) if who \
                    else u'비상정지됨 — 안전을 확인한 뒤 재개하세요'
                self._alert('error', 'stopped', msg, [(u'▶ 재개', '/api/robot/resume')], key='stopped', sound=bool(who))
            elif who:
                self._alert('error', 'stopped', u'%s가 비상정지를 눌렀습니다 (로봇은 멈춰 있던 상태)' % who, [],
                            key='stopped', sound=True)
        self.hub.bump()

    def resume(self):
        with self.lock:
            if not self.leg:
                raise ApiError(u'재개할 이동이 없습니다')
            self._require_robot()
            leg = self.leg
            st = self._leg_target(leg)
            if not st:
                raise ApiError(u'이동하던 스테이션이 삭제되었습니다')
            self._event(leg['order_id'], 'admin', 'resume', u'이동 재개 — %s' % st['name'])
            self._dispatch(leg['kind'], st, leg['order_id'])
        self.hub.bump()

    def mark_arrived(self):
        with self.lock:
            if not self.leg:
                raise ApiError(u'이동 중인 작업이 없습니다')
            if self.robot:
                self.robot.cancel()
            self._event(self.leg['order_id'], 'admin', 'manual', u'관리자가 도착 처리함 — %s' % self._leg_name(self.leg))
            self._arrived()
        self.hub.bump()

    def set_initial_pose(self, x, y, yaw):
        with self.lock:
            self._require_robot_conn()   # 위치 지정은 move_base 없이도 됨 (amcl)
            self.robot.set_initial_pose(float(x), float(y), float(yaw))
            self._event(None, 'admin', 'initpose', u'로봇 초기 위치 설정 (%.2f, %.2f)' % (float(x), float(y)))
        self.hub.bump()

    def inject_fault(self):
        with self.lock:
            if self.mode != 'sim':
                raise ApiError(u'가상 로봇 모드에서만 쓸 수 있습니다')
            if not self.leg or self.stopped:
                raise ApiError(u'이동 중일 때만 쓸 수 있습니다')
            robot = self.robot
        robot.inject_fault()

    # ═════════════════════════ 설정 / 스테이션 ═════════════════════════
    def update_settings(self, d):
        with self.lock:
            if 'auto_mode' in d:
                self.auto_mode = bool(d['auto_mode'])
                self.db.set('auto_mode', self.auto_mode)
                self._event(None, 'admin', 'auto', u'자동 모드 %s' % (u'켬' if self.auto_mode else u'끔'))
                if self.auto_mode:  # 밀려 있던 승인도 바로 처리
                    o = self._active_order()
                    if o and o['status'] == 'wait_depart' and self._robot_connected():
                        self._depart(o, 'system')
                    elif not o:
                        self._auto_next()
            if 'home_id' in d:
                self.home_id = self._valid_home(d['home_id'])
                self.db.set('home_id', self.home_id)
            if 'sim_time_scale' in d:
                self.cfg['sim_time_scale'] = min(10.0, max(0.25, float(d['sim_time_scale'])))
        self.hub.bump()

    def add_station(self, d):
        with self.lock:
            name = (d.get('name') or u'').strip()[:30]
            if not name:
                raise ApiError(u'스테이션 이름을 입력하세요', 400)
            kind = d.get('kind') if d.get('kind') in KIND_LABEL else 'etc'
            p = (self.robot.status().get('pose') if self.robot else None) or self._home_pose() or {'x': 0, 'y': 0, 'yaw': 0}
            x = float(d.get('x', p['x']))
            y = float(d.get('y', p['y']))
            yaw = float(d.get('yaw', p.get('yaw', 0.0)))
            n = self.db.one('SELECT COALESCE(MAX(sort), 0) + 1 AS n FROM stations')['n']
            sid = self.db.run('INSERT INTO stations(name, kind, x, y, yaw, sort) VALUES(?,?,?,?,?,?)', (name, kind, x, y, yaw, n))
            self._event(None, 'admin', 'station', u'스테이션 추가: %s' % name)
            if not self.home_id and kind == 'home':
                self.home_id = sid
        self.hub.bump()
        return {'id': sid}

    def update_station(self, sid, d):
        with self.lock:
            st = self._station(sid)
            fields = {}
            if 'name' in d:
                name = (d.get('name') or u'').strip()[:30]
                if not name:
                    raise ApiError(u'스테이션 이름을 입력하세요', 400)
                fields['name'] = name
            if 'kind' in d and d['kind'] in KIND_LABEL:
                fields['kind'] = d['kind']
            moved = False
            for k in ('x', 'y', 'yaw'):
                if k in d:
                    fields[k] = float(d[k])
                    moved = True
            if not fields:
                return
            keys = list(fields.keys())
            self.db.run('UPDATE stations SET %s WHERE id=?' % ','.join('%s=?' % k for k in keys),
                        [fields[k] for k in keys] + [st['id']])
            if moved:
                self._dist_cache = {}
                if self.map:
                    self.db.set('stations_map', self.map.name)
                    self._resolve('map')
                self._event(None, 'admin', 'station', u'%s 위치 지정 (%.2f, %.2f)' % (
                    fields.get('name', st['name']), fields.get('x', st['x']), fields.get('y', st['y'])))
        self.hub.bump()

    def station_from_robot(self, sid):
        with self.lock:
            p = self.robot.status().get('pose') if self.robot else None
            if not p:
                raise ApiError(u'로봇 위치를 알 수 없습니다')
            self.update_station(sid, {'x': p['x'], 'y': p['y'], 'yaw': p['yaw']})

    def delete_station(self, sid):
        with self.lock:
            st = self._station(sid)
            used = self.db.one("SELECT code FROM orders WHERE status NOT IN ('done','cancelled') AND (src=? OR dst=?) LIMIT 1",
                               (st['id'], st['id']))
            if used:
                raise ApiError(u'오더 [%s]에서 쓰는 스테이션이라 지울 수 없습니다' % used['code'])
            if self.leg and self.leg['station_id'] == st['id']:
                raise ApiError(u'로봇이 이 스테이션으로 이동 중입니다')
            self.db.run('DELETE FROM stations WHERE id=?', (st['id'],))
            if self.home_id == st['id']:
                self.home_id = self._valid_home(None)
            self._event(None, 'admin', 'station', u'스테이션 삭제: %s' % st['name'])
        self.hub.bump()

    # ═════════════════════════ 시연 도우미 ═════════════════════════
    def seed_orders(self):
        with self.lock:
            sts = self.db.all('SELECT * FROM stations ORDER BY sort, id')
            by_kind = {}
            for s in sts:
                by_kind.setdefault(s['kind'], []).append(s)
            non_home = [s for s in sts if s['kind'] != 'home']
            if len(non_home) < 2:
                raise ApiError(u'스테이션이 2개 이상 있어야 합니다')

            def pick(kind, i=0):
                lst = by_kind.get(kind) or non_home
                return lst[min(i, len(lst) - 1)]
            plan = [
                (u'강판 P-102', pick('warehouse', 0), pick('cutting'), 1, 15),
                (u'형강 H-300', pick('warehouse', 1), pick('assembly'), 2, None),
                (u'도료 C-12', pick('warehouse', 1), pick('painting'), 2, None),
                (u'블록 부재 B-07', pick('assembly'), pick('shipping'), 3, None),
            ]
            created = 0
            for mat, a, b, pr, due_min in plan:
                if a['id'] == b['id']:
                    continue
                due = None
                if due_min:
                    due = time.strftime('%H:%M', time.localtime(time.time() + due_min * 60))
                self.create_order({'material': mat, 'src': a['id'], 'dst': b['id'], 'priority': pr, 'due': due})
                created += 1
        self.hub.bump()
        return {'created': created}

    def reset(self):
        with self.lock:
            self._drop_leg()
            self.db.run('DELETE FROM orders')
            self.db.run('DELETE FROM events')
            self.db.run("DELETE FROM sqlite_sequence WHERE name IN ('orders','events')")
            self.alerts = []
            self.at_station = None
            self._event(None, 'system', 'reset', u'운송 기록 초기화')
        self.hub.bump()

    def demo_prepare(self):
        """시연 준비: 기록 초기화 → 샘플 오더 → 로봇 대기 장소로"""
        self.reset()
        created = self.seed_orders()['created']
        home = u''
        with self.lock:
            st = self._station_or_none(self.home_id) if self.home_id else None
            rs = self.robot.status() if self.robot else {}
            p = rs.get('pose')
            near = bool(st and p and math.hypot(p['x'] - st['x'], p['y'] - st['y']) < 0.4)
        if not st:
            home = u'대기 장소가 지정되지 않아 로봇은 그대로 둡니다'
        elif near:
            home = u'로봇은 이미 대기 장소에 있습니다'
        else:
            try:
                self.robot_home()
                home = u'로봇을 %s 보냈습니다' % _ro(st['name'])
            except ApiError as e:
                home = u'로봇을 보내지 못했습니다: %s' % e.message
        with self.lock:
            self._event(None, 'admin', 'prepare', u'시연 준비: 샘플 오더 %d건' % created)
        self.hub.bump()
        return {'created': created, 'home': home}

    # ═════════════════════════ 작업자 휴대폰 접속 ═════════════════════════
    CLIENT_TTL = 25.0

    def client_hello(self, cid, kind, station, addr):
        if not isinstance(cid, str) or not re.match(r'^[A-Za-z0-9_-]{6,40}$', cid):
            raise ApiError(u'잘못된 요청입니다', 400)
        if kind not in ('worker',):
            raise ApiError(u'잘못된 요청입니다', 400)
        if station is not None:
            try:
                station = int(station)
            except (TypeError, ValueError):
                station = None
        now = time.time()
        with self.lock:
            c = self.clients.get(cid)
            changed = c is None or c['station'] != station
            if c is None:
                if len(self.clients) >= 200:
                    oldest = min(self.clients, key=lambda k: self.clients[k]['seen'])
                    del self.clients[oldest]
                c = self.clients[cid] = {'since': now}
            c.update(kind=kind, station=station, addr=addr, seen=now)
        if changed:
            self.hub.bump()

    def client_bye(self, cid):
        with self.lock:
            gone = self.clients.pop(cid, None) if isinstance(cid, str) else None
        if gone:
            self.hub.bump()

    def _expire_clients(self):
        now = time.time()
        dead = [k for k, c in self.clients.items() if now - c['seen'] > self.CLIENT_TTL]
        for k in dead:
            del self.clients[k]
        return bool(dead)

    def _phones(self):
        return sorted(({'station': c['station'], 'addr': c['addr'], 'since': c['since']}
                       for c in self.clients.values() if c['kind'] == 'worker'),
                      key=lambda c: c['since'])

    # ═════════════════════════ 시연 전 점검 ═════════════════════════
    def preflight(self, ips=()):
        """시연 직전 확인 항목. level: ok | warn | bad | wait | info"""
        items = []

        def add(key, level, title, detail=u'', act=None):
            items.append({'key': key, 'level': level, 'title': title, 'detail': detail, 'act': act})
        with self.lock:
            rs = self.robot.status() if self.robot else {'connected': False}
            real = self.mode == 'real'
            conn = bool(rs.get('connected'))
            stations = self.db.all('SELECT * FROM stations ORDER BY sort, id')
            st_by = dict((s['id'], s) for s in stations)
            work = [s for s in stations if s['kind'] != 'home']
            m = self.map

            # 네트워크
            lan = [ip for ip in ips if not ip.startswith('127.') and not ip.startswith('169.254.')]
            if lan:
                add('net', 'ok', u'노트북 네트워크 연결됨', u'작업자 접속 주소: http://%s:%s/worker' % (lan[0], self.port))
            else:
                add('net', 'bad', u'노트북이 Wi-Fi(LAN)에 연결되지 않았습니다',
                    u'작업자 휴대폰과 LIMO가 이 노트북에 접속할 수 없습니다. 시연장 Wi-Fi에 연결하세요')

            # 로봇
            if real:
                add('mode', 'ok', u'실제 로봇 모드 (LIMO %s)' % (self.robot_host or u'?'))
            else:
                add('mode', 'warn', u'가상 로봇으로 연습 중입니다',
                    u'실제 시연에서는 설정 → 로봇 연결에서 「실제 로봇 (LIMO)」을 고르세요', 'settings')
            if conn:
                add('conn', 'ok', u'로봇 연결됨')
            else:
                add('conn', 'bad', u'로봇과 연결되지 않았습니다',
                    rs.get('info') or u'LIMO 전원, 같은 Wi-Fi인지, 설정의 LIMO IP 주소를 확인하세요', 'settings')
            if real and conn:
                nr = rs.get('nav_ready')
                if nr is None:
                    add('nav', 'wait', u'자율주행(move_base) 확인 중…')
                elif nr:
                    add('nav', 'ok', u'자율주행(move_base) 응답함')
                else:
                    add('nav', 'bad', u'자율주행(move_base)이 응답하지 않습니다',
                        u'LIMO 바탕화면 web_dashboard 폴더에서 2번 web_navigation_diff 를 실행하세요')
                po = rs.get('pose_ok')
                if po is None:
                    add('pose', 'wait', u'로봇 위치 정보 확인 중…')
                elif po:
                    add('pose', 'ok', u'로봇 위치 정보 수신 중',
                        u'지도의 로봇 위치가 실제와 다르면 [초기 위치]로 맞추세요')
                else:
                    add('pose', 'bad', u'로봇 위치 정보가 들어오지 않습니다',
                        u'LIMO에서 1번 limo_bringup_without_tf 와 2번 web_navigation_diff 가 실행 중인지 확인하세요')
                v = rs.get('battery')
                warn_v = float(self.cfg.get('battery_warn_v', 10.5) or 10.5)
                if v is None:
                    add('battery', 'wait', u'배터리 전압 확인 중…')
                elif v < warn_v:
                    add('battery', 'bad', u'배터리 부족 %.1f V' % v, u'시연 전에 충전하세요 (경고 기준 %.1f V)' % warn_v)
                elif v < warn_v + 0.7:
                    add('battery', 'warn', u'배터리 낮음 %.1f V' % v, u'시연 도중 부족해질 수 있습니다. 충전을 권장합니다')
                else:
                    add('battery', 'ok', u'배터리 %.1f V' % v)

            # 맵
            if not m:
                add('map', 'bad', u'맵이 없습니다')
            elif real and m.name == DEMO_NAME:
                add('map', 'bad', u'LIMO 맵을 받지 못해 가상 조선소 맵을 보여주고 있습니다',
                    getattr(self.robot, 'map_error', None) or u'LIMO에서 web_navigation_diff 를 실행하면 맵을 자동으로 받습니다')
            elif real and getattr(self.robot, 'map_error', None):
                add('map', 'warn', u"맵 '%s' (최신 맵을 받지 못함)" % m.name, self.robot.map_error)
            else:
                x0, y0, cw, ch = m.crop
                add('map', 'ok', u"맵 '%s'" % (u'가상 조선소 맵' if m.name == DEMO_NAME else m.name),
                    u'작업 영역 약 %.0f × %.0f m' % (cw * m.res, ch * m.res))

            # 스테이션
            st_map = self.db.get('stations_map')
            if len(work) < 2:
                add('stations', 'bad', u'운송할 스테이션이 %d곳뿐입니다' % len(work),
                    u'적치·하역 스테이션을 2곳 이상 등록하세요', 'stations')
            elif m and st_map and st_map != m.name:
                add('stations', 'bad', u"스테이션 좌표가 다른 맵('%s') 기준입니다" % st_map,
                    u'지금 맵에서 스테이션 위치를 다시 지정하세요', 'stations')
            else:
                bad = []
                if m:
                    why = {'outside': u'지도 밖', 'occupied': u'벽·장애물 위', 'unknown': u'탐색 안 된 영역',
                           'tight': u'벽과 %s m — 너무 가까움'}
                    for s in stations:
                        k, d = m.spot(s['x'], s['y'])
                        if k != 'ok':
                            bad.append(u'%s(%s)' % (s['name'], why[k] % d if k == 'tight' else why[k]))
                if bad:
                    add('stations', 'warn', u'로봇이 가기 어려운 스테이션 %d곳' % len(bad),
                        u', '.join(bad) + u' — 위치를 빈 공간 쪽으로 옮기세요', 'stations')
                else:
                    add('stations', 'ok', u'스테이션 %d곳 (대기 장소 제외 %d곳)' % (len(stations), len(work)),
                        u'모두 지도 위 빈 공간에 있습니다' if m else u'')

            # 대기 장소
            home = st_by.get(self.home_id) if self.home_id else None
            hn = u'' if not home or home['name'] == KIND_LABEL['home'] else u'(%s)' % home['name']
            p = rs.get('pose')
            if not home:
                add('home', 'warn', u'대기 장소가 지정되지 않았습니다', u'설정 → 대기 장소에서 고르세요', 'settings')
            elif p and math.hypot(p['x'] - home['x'], p['y'] - home['y']) < 0.4:
                add('home', 'ok', u'로봇이 대기 장소%s에 있습니다' % hn)
            elif p and conn:
                add('home', 'warn', u'로봇이 대기 장소%s에 있지 않습니다' % hn,
                    u'시연 시작 전에 대기 장소로 보내 두세요', None if self._active_order() or self.leg else 'home')
            else:
                add('home', 'wait', u'대기 장소%s 확인 중…' % hn, u'로봇 위치를 기다리는 중')

            # 로봇 상태 / 경고
            if self.stopped:
                add('state', 'warn', u'로봇이 비상정지 상태입니다', u'안전을 확인한 뒤 재개하거나 대기 장소로 보내세요')
            elif self.nav_error:
                add('state', 'warn', u'주행 실패 상태입니다', self.nav_error)
            errs = [a for a in self.alerts if not a.get('resolved') and a.get('level') == 'error']
            if errs:
                add('alerts', 'warn', u'해결되지 않은 경고 %d건' % len(errs), errs[0].get('message', u''))

            # 작업자 휴대폰
            live = self.db.all("SELECT src, dst FROM orders WHERE status NOT IN ('done','cancelled')")
            need_ids = set()
            for o in live:
                need_ids.update((o['src'], o['dst']))
            need = [s for s in work if s['id'] in need_ids] or work
            on = set(c['station'] for c in self.clients.values() if c['kind'] == 'worker')
            n_ph = len([c for c in self.clients.values() if c['kind'] == 'worker'])
            missing = [s['name'] for s in need if s['id'] not in on]
            scope = u'오더에 쓰이는 스테이션' if need_ids and len(need) < len(work) else u'스테이션'
            if not need:
                pass
            elif not missing:
                add('phones', 'ok', u'%s %d곳 모두 작업자 휴대폰 접속' % (scope, len(need)), u'접속한 휴대폰 %d대' % n_ph)
            else:
                add('phones', 'warn', u'작업자 휴대폰 접속 %d/%d곳' % (len(need) - len(missing), len(need)),
                    u'접속 안 됨: %s — QR 코드로 접속하고 화면을 켜 두세요' % u', '.join(missing), 'qr')

            # 오더
            act = self._active_order()
            nq = len(self._queue())
            if act:
                add('orders', 'info', u'진행 중인 오더 [%s]' % act['code'], u'대기 오더 %d건' % nq)
            elif nq:
                add('orders', 'ok', u'대기 오더 %d건' % nq, u'▶ 시작을 누르면 첫 오더부터 운송합니다')
            else:
                add('orders', 'warn', u'대기 오더가 없습니다', u'[시연 준비] 또는 [샘플 오더 만들기]로 오더를 만드세요', 'seed')
        return {'ts': time.time(), 'items': items}

    # ═════════════════════════ 감시 ═════════════════════════
    def _watch(self):
        while self._running:
            time.sleep(1.0)
            try:
                with self.lock:
                    changed = self._check()
                    changed = self._expire_clients() or changed
                if changed:
                    self.hub.bump()
            except Exception:
                traceback.print_exc()

    def _check(self):
        if not self.robot:
            return False
        rs = self.robot.status()
        changed = False
        conn = bool(rs.get('connected'))
        if conn != self._was_connected:
            if self.mode == 'real':
                if conn:
                    self._event(None, 'robot', 'connect', u'로봇 연결됨 (%s)' % self.robot_host)
                    self._resolve('conn')
                elif self._was_connected:
                    self._event(None, 'robot', 'disconnect', u'로봇 연결 끊김')
                    self._alert('error', 'conn', u'로봇 연결이 끊겼습니다 — 자동으로 다시 연결합니다', [], key='conn', sound=True)
            self._was_connected = conn
            changed = True
        b, warn = rs.get('battery'), self.cfg.get('battery_warn_v')
        if b and warn and b < float(warn) and not self._has_alert('battery'):
            self._alert('warn', 'battery', u'배터리 전압 낮음: %.1f V — 충전이 필요합니다' % b, [], key='battery', sound=True)
            changed = True
        nav_down = self.mode == 'real' and rs.get('nav_ready') is False
        if nav_down and not self._has_alert('navdown'):
            self._alert('error', 'navdown', u'LIMO의 자율주행(move_base)이 응답하지 않습니다 — LIMO에서 web_navigation_diff 바로가기를 실행했는지 확인하세요',
                        [], key='navdown', sound=True)
            changed = True
        elif not nav_down and self._has_alert('navdown'):
            self._resolve('navdown')
            changed = True
        pose_bad = self.mode == 'real' and rs.get('pose_ok') is False
        if pose_bad and not self._has_alert('nopose'):
            self._alert('error', 'nopose', u'로봇 위치 정보가 들어오지 않습니다 (지도의 로봇 위치가 멈춰 있음) — LIMO에서 1번 limo_bringup_without_tf, 2번 web_navigation_diff 바로가기가 실행 중인지 확인하세요',
                        [], key='nopose', sound=True)
            changed = True
        elif not pose_bad and self._has_alert('nopose'):
            self._resolve('nopose')
            changed = True
        merr = rs.get('map_error') if self.mode == 'real' else None
        if merr and not self._has_alert('mapfetch'):
            self._alert('warn', 'mapfetch', merr + u'. 지도는 이전 맵으로 표시됩니다 — LIMO에서 web_navigation_diff 바로가기가 실행 중인지 확인하세요 (자동으로 다시 시도)',
                        [], key='mapfetch')
            changed = True
        elif not merr and self._has_alert('mapfetch'):
            self._resolve('mapfetch')
            changed = True
        if self._sync_at_station(rs):
            changed = True
        if (self.leg and not self.stopped and not self.nav_error and not self._has_alert('slow') and
                time.time() - self.leg['started'] > float(self.cfg.get('leg_timeout_s', 300))):
            self._alert('warn', 'slow', u'%s 이동이 예상보다 오래 걸리고 있습니다' % _ro(self._leg_name(self.leg)),
                        [(u'✔ 도착 처리', '/api/robot/arrived'), (u'↻ 재시도', '/api/robot/retry')], key='slow')
            changed = True
        return changed

    def _sync_at_station(self, rs):
        """멈춰 있을 때 실제 위치로 '어느 스테이션에 있는지' 갱신 (시작 직후, 수동 이동 후 등)"""
        p = rs.get('pose')
        if self.leg or not p:
            return False
        tol = float(self.cfg.get('arrive_tolerance_m', 0.3)) + 0.2
        best, bd = None, tol
        for st in self.db.all('SELECT id, x, y FROM stations'):
            d = math.hypot(st['x'] - p['x'], st['y'] - p['y'])
            if d <= bd:
                best, bd = st['id'], d
        if best is not None and best != self.at_station:
            self.at_station = best
            return True
        if best is None and self.at_station is not None:
            st = self._station_or_none(self.at_station)
            if not st or math.hypot(st['x'] - p['x'], st['y'] - p['y']) > 1.0:
                self.at_station = None
                return True
        return False

    # ═════════════════════════ 화면용 상태 ═════════════════════════
    def _speed(self):
        if self.mode == 'sim':
            return max(0.05, float(self.cfg.get('sim_speed_mps', 0.3)) * float(self.cfg.get('sim_time_scale', 1.0) or 1.0))
        return max(0.05, float(self.cfg.get('real_speed_est_mps', 0.2)))

    def _dist(self, a, b, use_map=True):
        """예상 주행 거리 [m] — 스테이션끼리는 맵 경로, 그 외는 직선×1.3"""
        if a is None or b is None:
            return 0.0
        key = (self.map_version, round(a[0], 1), round(a[1], 1), round(b[0], 1), round(b[1], 1), use_map)
        d = self._dist_cache.get(key)
        if d is None:
            d = math.hypot(b[0] - a[0], b[1] - a[1]) * 1.3
            if use_map:
                try:
                    pts = self._plan(a[0], a[1], b[0], b[1])
                    if pts:
                        d = path_length([a] + pts)
                except Exception:
                    traceback.print_exc()
            if len(self._dist_cache) > 500:
                self._dist_cache = {}
            self._dist_cache[key] = d
        return d

    def _remaining(self, rs):
        """(남은 거리, 전체 거리) — 이동 중일 때만"""
        leg = self.leg
        p = rs.get('pose') if rs else None
        if not leg or not p or self.stopped:
            return None, None
        path = rs.get('path') or []
        rem = remaining_along(path, p['x'], p['y']) if len(path) >= 1 else None
        if rem is None:
            st = self._leg_target(leg)
            if not st:
                return None, None
            rem = math.hypot(st['x'] - p['x'], st['y'] - p['y'])
        if path and leg.get('pv') != rs.get('path_version'):
            leg['pv'] = rs.get('path_version')
            if leg.get('total_path') is None or rem > leg['total_path']:
                leg['total_path'] = rem
        total = leg.get('total_path') or leg.get('total') or rem
        return rem, max(total, rem)

    def pose_view(self):
        """SSE 로 0.2초마다 보내는 가벼운 상태"""
        with self.lock:
            rs = self.robot.status() if self.robot else {}
            rem, total = self._remaining(rs)
            out = {'pose': rs.get('pose'), 'connected': bool(rs.get('connected')), 'battery': rs.get('battery'),
                   'path_version': rs.get('path_version'), 'remaining': None, 'eta': None, 'progress': None}
            if rem is not None:
                out['remaining'] = round(rem, 2)
                out['eta'] = round(rem / self._speed(), 1)
                out['progress'] = round(max(0.0, min(1.0, 1.0 - rem / total)) if total else 0.0, 3)
            return out

    def _kpi(self):
        lt = time.localtime()
        day0 = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
        rows = self.db.all('SELECT * FROM orders WHERE created_ts >= ?', (day0,))
        done = [o for o in rows if o['status'] == 'done']

        def avg(vals):
            vals = [v for v in vals if v is not None and v >= 0]
            return round(sum(vals) / len(vals), 1) if vals else None
        with_due = [o for o in done if o['due_ts']]
        return {
            'done': len(done),
            'cancelled': len([o for o in rows if o['status'] == 'cancelled']),
            'queued': self.db.one("SELECT COUNT(*) AS n FROM orders WHERE status='queued'")['n'],
            'active': 1 if self._active_order() else 0,
            'avg_cycle': avg([o['done_ts'] - o['started_ts'] for o in done if o['started_ts'] and o['done_ts']]),
            'avg_load': avg([o['loaded_ts'] - o['pickup_ts'] for o in done if o['loaded_ts'] and o['pickup_ts']]),
            'avg_unload': avg([o['done_ts'] - o['dropoff_ts'] for o in done if o['done_ts'] and o['dropoff_ts']]),
            'ontime': (round(len([o for o in with_due if o['done_ts'] <= o['due_ts']]) / len(with_due), 3)
                       if with_due else None),
            'ontime_n': len(with_due),
        }

    def _schedule(self, act, queue, rs, st_by, kpi):
        """진행 중 + 대기 오더의 예상 시작/완료 시각과 단계별 구간(일정표용)
        구간: {'k': 단계, 's': 시작, 'e': 끝, 'est': 예상인지, 'live': 지금 진행 중인 실제 구간, 'cont': 진행 중 단계의 남은 예상}"""
        now = time.time()
        speed = self._speed()
        scale = float(self.cfg.get('sim_time_scale', 1.0) or 1.0) if self.mode == 'sim' else 1.0
        # 실측 평균이 있으면 그것을, 없으면 설정값. 시험 중 몇 초 만에 끝낸 기록이 예상을 왜곡하지 않게 하한 5초
        load = max(5.0, kpi.get('avg_load') or float(self.cfg.get('load_time_est_s', 40)) / scale)
        unload = max(5.0, kpi.get('avg_unload') or float(self.cfg.get('unload_time_est_s', 40)) / scale)
        appr = 0.0 if self.auto_mode else float(self.cfg.get('approve_time_est_s', 10))

        def xy(sid):
            s = st_by.get(sid)
            return (s['x'], s['y']) if s else None

        def travel(a, b, use_map=True):
            return self._dist(a, b, use_map) / speed

        def lay(t, phases, segs):
            """[(단계, 걸리는 시간, 진행 중 단계의 남은 시간인지)] 를 t 부터 이어 붙임"""
            for k, d, cont in phases:
                if k == 'wait_depart' and d <= 0 and not cont:
                    continue
                seg = {'k': k, 's': t, 'e': t + d, 'est': True}
                if cont:
                    seg['cont'] = True
                segs.append(seg)
                t += d
            return t

        out = {}
        t = now
        p = rs.get('pose') if rs else None
        pos = (p['x'], p['y']) if p else None
        if act:
            s, src, dst = act['status'], xy(act['src']), xy(act['dst'])
            rem, _ = self._remaining(rs)
            segs = _actual_segs(act, now)
            if s == 'to_pickup':
                ph = [('to_pickup', rem / speed if rem is not None else travel(pos, src, False), True),
                      ('loading', load, False), ('wait_depart', appr, False),
                      ('to_dropoff', travel(src, dst), False), ('unloading', unload, False)]
            elif s == 'loading':
                ph = [('loading', max(5.0, load - (now - (act['pickup_ts'] or now))), True),
                      ('wait_depart', appr, False), ('to_dropoff', travel(src, dst), False), ('unloading', unload, False)]
            elif s == 'wait_depart':
                ph = [('wait_depart', appr, True), ('to_dropoff', travel(src, dst), False), ('unloading', unload, False)]
            elif s == 'to_dropoff':
                ph = [('to_dropoff', rem / speed if rem is not None else travel(pos, dst, False), True),
                      ('unloading', unload, False)]
            elif s == 'unloading':
                ph = [('unloading', max(5.0, unload - (now - (act['dropoff_ts'] or now))), True)]
            else:
                ph = []
            t = lay(t, ph, segs)
            out[act['id']] = {'start': act['started_ts'], 'end': t, 'late': bool(act['due_ts'] and t > act['due_ts']),
                              'segs': segs}
            pos = dst
        pos_is_station = bool(act)
        for o in queue:
            src, dst = xy(o['src']), xy(o['dst'])
            start = t + appr
            segs = []
            t = lay(start, [('to_pickup', travel(pos, src, pos_is_station), False), ('loading', load, False),
                            ('wait_depart', appr, False), ('to_dropoff', travel(src, dst), False),
                            ('unloading', unload, False)], segs)
            out[o['id']] = {'start': start, 'end': t, 'late': bool(o['due_ts'] and t > o['due_ts']), 'segs': segs}
            pos, pos_is_station = dst, True
        return out

    def _banner(self, act, rs, st_by):
        def nm(sid):
            s = st_by.get(sid)
            return s['name'] if s else u'?'
        if not rs.get('connected'):
            return {'level': 'bad', 'icon': u'📡', 'title': u'로봇 연결 안 됨',
                    'detail': rs.get('info') or u'로봇 연결을 확인하세요', 'step': None}
        leg = self.leg
        step = STEP_INDEX.get(act['status']) if act else None
        if leg and self.stopped:
            return {'level': 'bad', 'icon': u'⛔', 'title': u'정지됨 — %s 이동 중단' % _ro(self._leg_name(leg)),
                    'detail': u'안전을 확인한 뒤 ▶ 재개를 누르면 다시 이동합니다', 'step': step}
        if leg and self.nav_error:
            return {'level': 'bad', 'icon': u'⚠️', 'title': u'주행 실패 — %s' % self._leg_name(leg),
                    'detail': self.nav_error, 'step': step}
        if act:
            code, mat, s = act['code'], act['material'], act['status']
            src, dst = nm(act['src']), nm(act['dst'])
            if s == 'to_pickup':
                return {'level': 'move', 'icon': u'🚚', 'title': u'%s 이동 중' % _ro(src),
                        'detail': u'[%s] %s 적치하러 가는 중 · 이후 %s 운송' % (code, mat, _ro(dst)), 'step': step}
            if s == 'loading':
                return {'level': 'work', 'icon': u'📦', 'title': u'%s에서 적치 중' % src,
                        'detail': u'[%s] %s · 작업자의 적치 완료 보고를 기다리는 중' % (code, mat), 'step': step}
            if s == 'wait_depart':
                return {'level': 'warn', 'icon': u'⏸', 'title': u'출발 승인 대기',
                        'detail': u'[%s] %s 적치 완료 · %s 출발하려면 승인하세요' % (code, mat, _ro(dst)), 'step': step}
            if s == 'to_dropoff':
                return {'level': 'move', 'icon': u'🚚', 'title': u'%s 운송 중' % _ro(dst),
                        'detail': u'[%s] %s · %s → %s' % (code, mat, src, dst), 'step': step}
            if s == 'unloading':
                return {'level': 'work', 'icon': u'📤', 'title': u'%s에서 하역 중' % dst,
                        'detail': u'[%s] %s · 작업자의 하역 완료 보고를 기다리는 중' % (code, mat), 'step': step}
        if leg:
            icon = u'🏠' if leg['kind'] == 'home' else u'🚚'
            return {'level': 'move', 'icon': icon, 'title': u'%s 이동 중' % _ro(self._leg_name(leg)),
                    'detail': u'대기 장소로 돌아가는 중' if leg['kind'] == 'home' else u'관리자 이동 지시', 'step': None}
        n = len(self._queue())
        where = (u' · %s' % nm(self.at_station)) if self.at_station else u''
        return {'level': 'idle', 'icon': u'✅', 'title': u'대기 중%s' % where,
                'detail': (u'대기 중인 오더 %d건 — ▶ 시작을 눌러 운송을 시작하세요' % n) if n else u'대기 중인 오더가 없습니다',
                'step': None}

    def snapshot(self):
        with self.lock:
            rs = self.robot.status() if self.robot else {'connected': False}
            stations = self.db.all('SELECT * FROM stations ORDER BY sort, id')
            st_by = dict((s['id'], s) for s in stations)
            act = self._active_order()
            queue = self._queue()
            kpi = self._kpi()
            sched = self._schedule(act, queue, rs, st_by, kpi)
            live = self.db.all("SELECT * FROM orders WHERE status NOT IN ('done','cancelled') ORDER BY id")
            hist = self.db.all("SELECT * FROM orders WHERE status IN ('done','cancelled') "
                               "ORDER BY COALESCE(done_ts, updated_ts) DESC LIMIT 30")
            qpos = dict((o['id'], i) for i, o in enumerate(queue))
            orders = []
            for o in live + hist:
                v = dict(o)
                v['status_label'] = STATUS_LABEL.get(o['status'], o['status'])
                v['src_name'] = st_by.get(o['src'], {}).get('name', u'?')
                v['dst_name'] = st_by.get(o['dst'], {}).get('name', u'?')
                v['queue_pos'] = qpos.get(o['id'])
                s = sched.get(o['id'])
                if s:
                    v['est_start'], v['est_end'], v['late'] = s['start'], s['end'], s['late']
                    v['segs'] = s['segs']
                else:
                    if o['status'] == 'done' and o['due_ts']:
                        v['late'] = o['done_ts'] > o['due_ts']
                    v['segs'] = _actual_segs(o)
                orders.append(v)
            leg = None
            if self.leg:
                leg = {'kind': self.leg['kind'], 'order_id': self.leg['order_id'],
                       'station_id': self.leg['station_id'], 'started': self.leg['started'],
                       'point': self.leg.get('point'), 'target_name': self._leg_name(self.leg)}
            m = self.map
            return {
                'ts': time.time(),
                'mode': self.mode,
                'robot_host': self.robot_host,
                'auto_mode': self.auto_mode,
                'home_id': self.home_id,
                'sim_time_scale': float(self.cfg.get('sim_time_scale', 1.0) or 1.0),
                'battery_warn_v': self.cfg.get('battery_warn_v'),
                'robot': {'connected': bool(rs.get('connected')), 'pose': rs.get('pose'), 'pose_src': rs.get('pose_src'),
                          'battery': rs.get('battery'), 'info': rs.get('info'), 'moving': bool(rs.get('moving')), 'nav_ready': rs.get('nav_ready'), 'pose_ok': rs.get('pose_ok'),
                          'odom': rs.get('odom'), 'at_station': self.at_station,
                          'stopped': self.stopped, 'nav_error': self.nav_error},
                'path': rs.get('path') or [],
                'path_version': rs.get('path_version'),
                'leg': leg,
                'banner': self._banner(act, rs, st_by),
                'active_id': act['id'] if act else None,
                'orders': orders,
                'stations': stations,
                'alerts': [dict(a) for a in self.alerts[:30]],
                'events': self.db.all('SELECT * FROM events ORDER BY id DESC LIMIT 60'),
                'kpi': kpi,
                'phones': self._phones(),
                'map': dict(m.meta(), version=self.map_version) if m else None,
                'stations_map': self.db.get('stations_map'),
                'labels': {'status': STATUS_LABEL, 'kind': KIND_LABEL, 'priority': PRIORITY_LABEL, 'actor': ACTOR_LABEL},
            }
