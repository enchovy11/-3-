#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
가짜 LIMO: 실제 로봇 없이 주행 프로그램(move_base, amcl, SLAM, 관제 연동)을 시험하기 위한 노드

  실제 limo_base(바퀴) + ydlidar(라이다) 대신:
    받음  /cmd_vel                    → 저장된 맵 안에서 로봇을 움직임 (벽은 못 뚫음)
    보냄  /odom   (nav_msgs/Odometry)  바퀴 오도메트리 (출발 자리 = 0,0,0)
          /imu    (sensor_msgs/Imu)    yaw, yaw 속도
          /scan   (sensor_msgs/LaserScan) 맵에서 계산한 라이다 (앞쪽 -90~90°, 8 Hz, X2L 과 같음)
          /limo_status (limo_base/LimoStatus) 배터리 전압
  odom→base_link TF 는 내보내지 않음 (limo_bringup_without_tf 와 같음, EKF 또는 SLAM 이 담당)

실행:  python fake_limo.py <맵.yaml> [x y yaw_deg]     (맵 위 출발 위치, 기본 0 0 0)
       보통은 같은 폴더의 run_fake_nav.sh 로 실행
"""
import math
import os
import re
import sys

import rospy
from geometry_msgs.msg import Twist, Quaternion
from nav_msgs.msg import Odometry
from sensor_msgs.msg import Imu, LaserScan
from limo_base.msg import LimoStatus

ROBOT_R = 0.13          # [m] 벽 충돌 판정 반지름
LIDAR_X = 0.105         # [m] base_link → laser_link (limo_start.launch 와 같음)
SCAN_MIN, SCAN_MAX = math.radians(-90), math.radians(90)
SCAN_N = 181
RANGE_MIN, RANGE_MAX = 0.1, 8.0
CMD_TIMEOUT = 0.5       # [s] 명령이 끊기면 정지


def quat(yaw):
    return Quaternion(0.0, 0.0, math.sin(yaw / 2.0), math.cos(yaw / 2.0))


def load_map(yaml_path):
    meta = {}
    for line in open(yaml_path):
        if ':' in line:
            k, v = line.split(':', 1)
            meta[k.strip()] = v.strip()
    img = meta['image']
    if not os.path.isabs(img):
        img = os.path.join(os.path.dirname(os.path.abspath(yaml_path)), img)
    res = float(meta.get('resolution', 0.05))
    origin = [float(v) for v in re.findall(r'[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?', meta.get('origin', '0 0 0'))][:2]
    negate = int(float(meta.get('negate', 0)))
    occ_t = float(meta.get('occupied_thresh', 0.65))
    with open(img, 'rb') as f:
        data = f.read()
    # PGM(P5) 머리글: 주석(#) 줄 건너뛰기
    tokens, pos = [], 0
    while len(tokens) < 4:
        while data[pos:pos + 1].isspace():
            pos += 1
        if data[pos:pos + 1] == b'#':
            pos = data.index(b'\n', pos) + 1
            continue
        end = pos
        while not data[end:end + 1].isspace():
            end += 1
        tokens.append(data[pos:end])
        pos = end
    pos += 1
    if tokens[0] != b'P5':
        raise ValueError('P5 PGM 만 지원합니다')
    w, h = int(tokens[1]), int(tokens[2])
    pix = bytearray(data[pos:pos + w * h])
    occ = bytearray(w * h)
    for i, v in enumerate(pix):
        p = (v / 255.0) if negate else ((255 - v) / 255.0)
        occ[i] = 1 if p > occ_t else 0
    return w, h, res, origin[0], origin[1], occ


class FakeLimo(object):
    def __init__(self, yaml_path, x, y, yaw):
        self.w, self.h, self.res, self.ox, self.oy, self.occ = load_map(yaml_path)
        self.x, self.y, self.yaw = x, y, yaw          # 맵 위 실제 위치
        self.x0, self.y0, self.yaw0 = x, y, yaw       # 오도메트리 기준
        self.v = self.w_z = 0.0
        self.cmd_t = rospy.Time(0)
        self.battery = 12.6
        self.po = rospy.Publisher('/odom', Odometry, queue_size=5)
        self.pi = rospy.Publisher('/imu', Imu, queue_size=5)
        self.ps = rospy.Publisher('/scan', LaserScan, queue_size=2)
        self.pb = rospy.Publisher('/limo_status', LimoStatus, queue_size=1)
        rospy.Subscriber('/cmd_vel', Twist, self.on_cmd, queue_size=5)
        self.last = rospy.Time.now()
        rospy.Timer(rospy.Duration(0.05), self.step)        # 20 Hz 이동 + 오도메트리
        rospy.Timer(rospy.Duration(0.125), self.scan)       # 8 Hz 라이다
        rospy.Timer(rospy.Duration(1.0), self.status)
        rospy.loginfo('[fake_limo] 맵 %dx%d @%.3f m, 출발 (%.2f, %.2f, %.0f°)', self.w, self.h, self.res, x, y, math.degrees(yaw))

    def blocked(self, x, y):
        c = int(math.floor((x - self.ox) / self.res))
        r = self.h - 1 - int(math.floor((y - self.oy) / self.res))
        if not (0 <= c < self.w and 0 <= r < self.h):
            return True
        return self.occ[r * self.w + c] == 1

    def hits_wall(self, x, y):
        for k in range(8):
            a = k * math.pi / 4
            if self.blocked(x + ROBOT_R * math.cos(a), y + ROBOT_R * math.sin(a)):
                return True
        return self.blocked(x, y)

    def on_cmd(self, m):
        self.v, self.w_z, self.cmd_t = m.linear.x, m.angular.z, rospy.Time.now()

    def step(self, _ev):
        now = rospy.Time.now()
        dt = min(0.2, (now - self.last).to_sec())
        self.last = now
        if (now - self.cmd_t).to_sec() > CMD_TIMEOUT:
            self.v = self.w_z = 0.0
        v, w = self.v, self.w_z
        ny = self.yaw + w * dt
        nx = self.x + v * math.cos(ny) * dt
        nyy = self.y + v * math.sin(ny) * dt
        if v != 0.0 and self.hits_wall(nx, nyy):
            v = 0.0                                  # 벽에 막힘: 회전만
            nx, nyy = self.x, self.y
        self.x, self.y, self.yaw = nx, nyy, math.atan2(math.sin(ny), math.cos(ny))
        self.battery -= abs(v) * dt * 0.002
        # 오도메트리: 출발 자리 기준
        dx, dy = self.x - self.x0, self.y - self.y0
        c, s = math.cos(-self.yaw0), math.sin(-self.yaw0)
        oyaw = self.yaw - self.yaw0
        o = Odometry()
        o.header.stamp, o.header.frame_id, o.child_frame_id = now, 'odom', 'base_link'
        o.pose.pose.position.x, o.pose.pose.position.y = c * dx - s * dy, s * dx + c * dy
        o.pose.pose.orientation = quat(oyaw)
        o.twist.twist.linear.x, o.twist.twist.angular.z = v, w
        o.pose.covariance[0] = o.pose.covariance[7] = 0.001
        o.pose.covariance[35] = 0.01
        o.twist.covariance[0] = o.twist.covariance[35] = 0.001
        self.po.publish(o)
        i = Imu()
        i.header.stamp, i.header.frame_id = now, 'imu_link'
        i.orientation = quat(oyaw)
        i.angular_velocity.z = w
        i.orientation_covariance[8] = 0.001
        i.angular_velocity_covariance[8] = 0.001
        i.linear_acceleration.z = 9.8
        self.pi.publish(i)

    def scan(self, _ev):
        lx = self.x + LIDAR_X * math.cos(self.yaw)
        ly = self.y + LIDAR_X * math.sin(self.yaw)
        inc = (SCAN_MAX - SCAN_MIN) / (SCAN_N - 1)
        res, w, h, occ = self.res, self.w, self.h, self.occ
        step = res * 0.9
        n = int((RANGE_MAX - RANGE_MIN) / step)
        # 셀 좌표로 바꿔 계산 (Nano 에서 빠르게)
        cx0 = (lx - self.ox) / res
        cy0 = h - (ly - self.oy) / res
        ranges = []
        inf = float('inf')
        for k in range(SCAN_N):
            a = self.yaw + SCAN_MIN + k * inc
            dc, dr = math.cos(a) * 0.9, -math.sin(a) * 0.9
            fc = cx0 + dc * (RANGE_MIN / step)
            fr = cy0 + dr * (RANGE_MIN / step)
            hit = inf
            for j in range(n):
                c, r = int(fc), int(fr)
                if c < 0 or r < 0 or c >= w or r >= h or occ[r * w + c]:
                    hit = RANGE_MIN + j * step
                    break
                fc += dc
                fr += dr
            ranges.append(hit)
        m = LaserScan()
        m.header.stamp, m.header.frame_id = rospy.Time.now(), 'laser_link'
        m.angle_min, m.angle_max, m.angle_increment = SCAN_MIN, SCAN_MAX, inc
        m.scan_time, m.time_increment = 0.125, 0.0
        m.range_min, m.range_max = RANGE_MIN, RANGE_MAX
        m.ranges = ranges
        self.ps.publish(m)

    def status(self, _ev):
        m = LimoStatus()
        m.header.stamp = rospy.Time.now()
        m.battery_voltage = self.battery
        m.motion_mode = 0
        self.pb.publish(m)


def main():
    rospy.init_node('fake_limo')
    args = rospy.myargv(sys.argv)[1:]
    if not args:
        print('사용법: fake_limo.py <맵.yaml> [x y yaw_deg]')
        sys.exit(1)
    x, y, yaw = [float(v) for v in (args[1:4] + ['0', '0', '0'])[:3]]
    FakeLimo(args[0], x, y, math.radians(yaw))
    rospy.spin()


if __name__ == '__main__':
    main()
