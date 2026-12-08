#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
장애물 회피 후진 복구 노드 (move_base 와 limo_base 사이의 cmd_vel 중계기)

  move_base --/cmd_vel_nav--> [obstacle_recovery] --/cmd_vel--> limo_base

평소: move_base 명령을 그대로 전달
아래 상황이면 move_base 명령을 가로채 '안전한 거리만큼 후진' 후 다시 move_base 에 넘김
  1) 전진 명령 중인데 정면 가까이에 장애물  (front_stop_dist)
  2) 주행 중인데 일정 시간 동안 거의 움직이지 못함 (stuck_time)
후진 전 local costmap 으로 로봇 뒤쪽 영역을 검사해 비어있는 거리만큼만 후진합니다.
(LIMO 라이다는 앞쪽 180도만 보므로, 뒤쪽은 지나오면서 기록된 costmap 정보로 판단)
목표(goal)는 취소하지 않으므로 move_base 가 장애물을 반영한 새 경로로 같은 목표에 이어서 갑니다.
"""
import math

import rospy
import tf
from actionlib_msgs.msg import GoalStatusArray, GoalStatus
from geometry_msgs.msg import Twist, PointStamped
from nav_msgs.msg import Odometry, OccupancyGrid
from sensor_msgs.msg import LaserScan

NORMAL, STOPPING, BACKING, SETTLING = range(4)
STATE_NAME = {NORMAL: 'NORMAL', STOPPING: 'STOPPING', BACKING: 'BACKING', SETTLING: 'SETTLING'}


class ObstacleRecovery(object):
    def __init__(self):
        rospy.init_node('obstacle_recovery')
        p = rospy.get_param
        # 트리거
        self.front_stop_dist = p('~front_stop_dist', 0.25)     # [m] 라이다 기준 정면 장애물 거리
        self.front_half_angle = math.radians(p('~front_half_angle_deg', 25.0))
        self.front_half_width = p('~front_half_width', 0.14)   # [m] 로봇 진행 폭(반) + 여유
        self.stuck_time = p('~stuck_time', 6.0)               # [s]
        self.stuck_dist = p('~stuck_dist', 0.05)              # [m]
        self.stuck_yaw = math.radians(p('~stuck_yaw_deg', 15.0))
        # 후진
        self.backup_dist = p('~backup_dist', 0.30)            # [m] 목표 후진 거리
        self.min_backup_dist = p('~min_backup_dist', 0.08)    # [m] 이보다 짧게 비어있으면 후진 안 함
        self.backup_speed = abs(p('~backup_speed', 0.10))     # [m/s]
        self.backup_timeout = p('~backup_timeout', 6.0)       # [s]
        self.settle_time = p('~settle_time', 1.5)             # [s] 후진 후 재계획 대기
        self.cooldown = p('~cooldown', 3.0)                   # [s] 복구 후 재트리거 금지 시간
        self.max_attempts = p('~max_attempts', 3)             # 목표 1개당 최대 후진 횟수
        # 로봇 형상 (base_link 기준)
        self.rear_x = p('~rear_x', -0.16)
        self.half_width = p('~half_width', 0.11)
        self.side_margin = p('~side_margin', 0.03)
        self.rear_margin = p('~rear_margin', 0.05)
        self.lethal_cost = p('~lethal_cost', 99)
        self.base_frame = p('~base_frame', 'base_link')

        self.state = NORMAL
        self.state_t = rospy.Time(0)
        self.last_recovery_t = rospy.Time(0)
        self.active = False
        self.goal_id = None
        self.attempts = 0
        self.nav_cmd = Twist()
        self.nav_cmd_t = rospy.Time(0)
        self.front_min = float('inf')
        self.odom = None              # (x, y, yaw)
        self.backup_start = None
        self.backup_target = 0.0
        self.progress_ref = None      # (t, x, y, yaw)
        self.costmap = None

        self.tf_listener = tf.TransformListener()
        self.cmd_pub = rospy.Publisher(p('~output_topic', '/cmd_vel'), Twist, queue_size=5)
        rospy.Subscriber(p('~input_topic', '/cmd_vel_nav'), Twist, self.nav_cb, queue_size=5)
        rospy.Subscriber(p('~scan_topic', '/scan'), LaserScan, self.scan_cb, queue_size=1)
        rospy.Subscriber(p('~odom_topic', '/odom'), Odometry, self.odom_cb, queue_size=5)
        rospy.Subscriber('/move_base/status', GoalStatusArray, self.status_cb, queue_size=1)
        rospy.Subscriber(p('~costmap_topic', '/move_base/local_costmap/costmap'), OccupancyGrid, self.costmap_cb, queue_size=1)
        rospy.Timer(rospy.Duration(0.1), self.tick)
        rospy.loginfo('[obstacle_recovery] 시작: 정면 %.2fm 이내 장애물 또는 %.0fs 정체 시 최대 %.2fm 후진'
                      % (self.front_stop_dist, self.stuck_time, self.backup_dist))

    # ------------------------------------------------------------------ 입력
    def nav_cb(self, msg):
        self.nav_cmd, self.nav_cmd_t = msg, rospy.Time.now()
        if self.state != NORMAL:
            return                       # 복구 중엔 move_base 명령 무시
        out = Twist()
        out.linear.x, out.angular.z = msg.linear.x, msg.angular.z
        if out.linear.x > 0.0 and self.front_min < self.front_stop_dist and self.active:
            out.linear.x = 0.0           # 즉시 전진 차단 (트리거는 tick 에서)
        self.cmd_pub.publish(out)

    def scan_cb(self, msg):
        m = float('inf')
        a = msg.angle_min
        for r in msg.ranges:
            if msg.range_min < r < msg.range_max and abs(a) <= self.front_half_angle:
                if abs(r * math.sin(a)) <= self.front_half_width:
                    m = min(m, r * math.cos(a))
            a += msg.angle_increment
        self.front_min = m

    def odom_cb(self, msg):
        q = msg.pose.pose.orientation
        yaw = tf.transformations.euler_from_quaternion([q.x, q.y, q.z, q.w])[2]
        self.odom = (msg.pose.pose.position.x, msg.pose.pose.position.y, yaw)

    def status_cb(self, msg):
        active_ids = [s.goal_id.id for s in msg.status_list if s.status == GoalStatus.ACTIVE]
        was = self.active
        self.active = bool(active_ids)
        if self.active and active_ids[-1] != self.goal_id:
            self.goal_id = active_ids[-1]
            self.attempts = 0
            self.progress_ref = None
            rospy.loginfo('[obstacle_recovery] 새 목표 감지 (후진 횟수 초기화)')
        if was and not self.active:
            self.progress_ref = None
            if self.state != NORMAL:
                self.set_state(NORMAL)
                self.cmd_pub.publish(Twist())

    def costmap_cb(self, msg):
        self.costmap = msg

    # ------------------------------------------------------------------ 판단
    def set_state(self, s):
        if s != self.state:
            rospy.loginfo('[obstacle_recovery] %s -> %s' % (STATE_NAME[self.state], STATE_NAME[s]))
        self.state, self.state_t = s, rospy.Time.now()

    def elapsed(self):
        return (rospy.Time.now() - self.state_t).to_sec()

    def is_stuck(self, now):
        if self.odom is None:
            return False
        x, y, yaw = self.odom
        nav_moving = (now - self.nav_cmd_t).to_sec() < 1.0 and \
            (abs(self.nav_cmd.linear.x) > 0.02 or abs(self.nav_cmd.angular.z) > 0.1)
        if self.progress_ref is None or not nav_moving:
            self.progress_ref = (now, x, y, yaw)
            return False
        t0, x0, y0, yaw0 = self.progress_ref
        dyaw = abs(math.atan2(math.sin(yaw - yaw0), math.cos(yaw - yaw0)))
        if math.hypot(x - x0, y - y0) > self.stuck_dist or dyaw > self.stuck_yaw:
            self.progress_ref = (now, x, y, yaw)
            return False
        return (now - t0).to_sec() > self.stuck_time

    def free_backup_distance(self):
        """local costmap 으로 로봇 뒤쪽 직사각형 영역을 검사해 후진 가능한 거리 반환."""
        cm = self.costmap
        if cm is None:
            rospy.logwarn('[obstacle_recovery] local costmap 없음 -> 최소 거리만 후진')
            return self.min_backup_dist
        try:
            (t, q) = self.tf_listener.lookupTransform(cm.header.frame_id, self.base_frame, rospy.Time(0))
        except Exception as e:
            rospy.logwarn('[obstacle_recovery] TF 실패(%s) -> 후진 생략' % e)
            return 0.0
        yaw = tf.transformations.euler_from_quaternion(q)[2]
        c, s = math.cos(yaw), math.sin(yaw)
        info = cm.info
        res = info.resolution
        hw = self.half_width + self.side_margin
        step = res
        free = 0.0
        d = step
        while d <= self.backup_dist + 1e-6:
            # 후진 d 만큼 했을 때 로봇 뒷면 + 여유 의 가로 단면 검사
            bx = self.rear_x - d - self.rear_margin
            yy = -hw
            while yy <= hw + 1e-6:
                mx = t[0] + c * bx - s * yy
                my = t[1] + s * bx + c * yy
                i = int((mx - info.origin.position.x) / res)
                j = int((my - info.origin.position.y) / res)
                if 0 <= i < info.width and 0 <= j < info.height:
                    v = cm.data[j * info.width + i]
                    if v >= self.lethal_cost:
                        return free
                yy += res
            free = d
            d += step
        return free

    # ------------------------------------------------------------------ 상태기계
    def tick(self, _evt):
        now = rospy.Time.now()
        if self.state == NORMAL:
            if not self.active or (now - self.last_recovery_t).to_sec() < self.cooldown:
                return
            reason = None
            if self.nav_cmd.linear.x > 0.0 and self.front_min < self.front_stop_dist \
                    and (now - self.nav_cmd_t).to_sec() < 1.0:
                reason = '정면 장애물 %.2fm' % self.front_min
            elif self.is_stuck(now):
                reason = '%.0f초간 정체' % self.stuck_time
            if reason is None:
                return
            if self.attempts >= self.max_attempts:
                rospy.logwarn_throttle(5, '[obstacle_recovery] %s, 하지만 후진 %d회 초과 -> move_base 에 맡김'
                                       % (reason, self.max_attempts))
                return
            rospy.logwarn('[obstacle_recovery] %s -> 정지 후 후진 복구 (%d/%d)'
                          % (reason, self.attempts + 1, self.max_attempts))
            self.attempts += 1
            self.set_state(STOPPING)

        elif self.state == STOPPING:
            self.cmd_pub.publish(Twist())
            if self.elapsed() < 0.5:
                return
            free = self.free_backup_distance()
            if free < self.min_backup_dist or self.odom is None:
                rospy.logwarn('[obstacle_recovery] 뒤쪽 공간 부족(%.2fm) -> 후진 생략, move_base 재계획' % free)
                self.finish()
                return
            self.backup_target = min(free, self.backup_dist)
            self.backup_start = self.odom
            rospy.loginfo('[obstacle_recovery] %.2fm 후진 시작 (뒤쪽 여유 %.2fm)' % (self.backup_target, free))
            self.set_state(BACKING)

        elif self.state == BACKING:
            x0, y0, _ = self.backup_start
            x, y, _ = self.odom
            moved = math.hypot(x - x0, y - y0)
            if moved >= self.backup_target or self.elapsed() > self.backup_timeout:
                self.cmd_pub.publish(Twist())
                rospy.loginfo('[obstacle_recovery] 후진 완료 %.2fm' % moved)
                self.set_state(SETTLING)
                return
            cmd = Twist()
            cmd.linear.x = -self.backup_speed
            self.cmd_pub.publish(cmd)

        elif self.state == SETTLING:
            self.cmd_pub.publish(Twist())
            if self.elapsed() >= self.settle_time:
                self.finish()

    def finish(self):
        self.last_recovery_t = rospy.Time.now()
        self.progress_ref = None
        self.set_state(NORMAL)
        rospy.loginfo('[obstacle_recovery] move_base 로 제어 반환 -> 새 경로로 목표 재주행')


if __name__ == '__main__':
    ObstacleRecovery()
    rospy.spin()
