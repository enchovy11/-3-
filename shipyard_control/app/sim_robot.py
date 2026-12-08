# -*- coding: utf-8 -*-
"""
가상 로봇 — 맵 위에서 A* 경로를 따라 움직이는 LIMO 대역
  로봇 없이 개발/리허설, 그리고 시연 당일 로봇·Wi-Fi 문제 시 대체용
"""
from __future__ import division

import math
import threading
import time
import traceback


def _wrap(a):
    return (a + math.pi) % (2 * math.pi) - math.pi


def _clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


class SimRobot(object):
    kind = 'sim'

    def __init__(self, cfg, planner=None):
        self.cfg = cfg
        self.planner = planner          # planner(sx, sy, gx, gy) -> [(x, y), ...] or None
        self.lock = threading.Lock()
        self.pose = [0.0, 0.0, 0.0]
        self.path = []                  # 이번 목표 경로 (시작점 포함, 표시용)
        self._idx = 0                   # 다음에 향할 경로점
        self.goal_yaw = None
        self.gid = None
        self.path_version = 0
        self.battery = 12.6
        self.odom = 0.0
        self.on_result = None           # on_result(goal_id, 'succeeded'|'aborted')
        self.on_change = None
        self._stop = False
        th = threading.Thread(target=self._loop, name='sim-robot')
        th.daemon = True
        th.start()

    # ── 상태 ──
    def status(self):
        with self.lock:
            x, y, yaw = self.pose
            return {'connected': True, 'pose': {'x': x, 'y': y, 'yaw': yaw}, 'pose_src': 'sim',
                    'path': list(self.path), 'path_version': self.path_version,
                    'battery': round(self.battery, 2), 'moving': self.gid is not None,
                    'odom': round(self.odom, 2), 'info': None}

    # ── 명령 ──
    def go_to(self, x, y, yaw, gid):
        with self.lock:
            sx, sy = self.pose[0], self.pose[1]
        pts = None
        if self.planner:
            try:
                pts = self.planner(sx, sy, x, y)
            except Exception:
                traceback.print_exc()
        if not pts:
            pts = [(x, y)]  # 경로를 못 찾으면 직선
        with self.lock:
            self.path = [(sx, sy)] + list(pts)
            self._idx = 1
            self.goal_yaw = yaw
            self.gid = gid
            self.path_version += 1
        self._changed()

    def cancel(self):
        """조용히 멈춤 (결과 콜백 없음)"""
        with self.lock:
            self.gid = None
            self.goal_yaw = None
            self.path = []
            self._idx = 0
            self.path_version += 1
        self._changed()

    def estop(self):
        self.cancel()

    def set_initial_pose(self, x, y, yaw):
        with self.lock:
            self.pose = [float(x), float(y), _wrap(float(yaw))]
        self._changed()

    def inject_fault(self):
        """시연용: 현재 이동을 '주행 실패'로 만듦"""
        with self.lock:
            gid = self.gid
            if gid is None:
                return False
            self.gid = None
            self.goal_yaw = None
            self.path = []
            self.path_version += 1
        self._changed()
        if self.on_result:
            self.on_result(gid, 'aborted')
        return True

    def shutdown(self):
        self._stop = True

    # ── 내부 ──
    def _changed(self):
        cb = self.on_change
        if cb:
            cb()

    def _loop(self):
        last = time.time()
        while not self._stop:
            time.sleep(0.05)
            now = time.time()
            dt = (now - last) * float(self.cfg.get('sim_time_scale', 1.0) or 1.0)
            last = now
            done = None
            with self.lock:
                if self.gid is not None:
                    done = self._step(dt)
            if done:
                self._changed()
                if self.on_result:
                    try:
                        self.on_result(*done)
                    except Exception:
                        traceback.print_exc()

    def _step(self, dt):
        v = float(self.cfg.get('sim_speed_mps', 0.3))
        w = 1.6  # 회전 속도 [rad/s]
        x, y, yaw = self.pose
        if self._idx < len(self.path):
            tx, ty = self.path[self._idx]
            dx, dy = tx - x, ty - y
            d = math.hypot(dx, dy)
            if d <= max(0.02, v * dt):
                self._idx += 1
                self.odom += d
                self.battery -= d * 0.002
                self.pose = [tx, ty, yaw]
                return None
            err = _wrap(math.atan2(dy, dx) - yaw)
            yaw = _wrap(yaw + _clamp(err, -w * dt, w * dt))
            if abs(err) < 0.6:  # 방향이 크게 다르면 제자리 회전 먼저
                step = min(v * dt * (1.0 - abs(err) / 1.2), d)
                x += step * math.cos(yaw)
                y += step * math.sin(yaw)
                self.odom += step
                self.battery -= step * 0.002
            self.pose = [x, y, yaw]
            return None
        if self.goal_yaw is not None:
            err = _wrap(self.goal_yaw - yaw)
            if abs(err) > 0.03:
                self.pose[2] = _wrap(yaw + _clamp(err, -w * dt, w * dt))
                return None
        gid = self.gid
        self.gid = None
        self.goal_yaw = None
        self.path = []
        self._idx = 0
        self.path_version += 1
        return (gid, 'succeeded')
