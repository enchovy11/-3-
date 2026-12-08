#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
여러 목표지점을 최적 순서(최단 이동거리)로 자율주행하는 노드.

사용 전제: limo_start.launch + limo_navigation_diff/ackerman.launch 실행 중 (map_server, amcl, move_base)

[터미널 명령]
  Enter : 최적 순서 계산 후 주행 시작
  p     : 순서만 계산해서 RViz에 표시 (주행 X)
  u     : 마지막 지점 삭제
  c     : 전체 지점 삭제
  s     : 지점을 파일로 저장
  l     : 파일에서 지점 불러오기
  h     : 출발 위치 복귀 on/off
  q     : 종료
[RViz]
  상단 'Publish Point' 버튼 -> 지도 클릭 = 목표지점 추가
  주행 중 Ctrl+C = 주행 취소
"""
import math
import itertools
import os
import threading

import yaml
import rospy
import actionlib
import tf
from actionlib_msgs.msg import GoalStatus
from geometry_msgs.msg import PointStamped, PoseStamped, Point, Quaternion
from move_base_msgs.msg import MoveBaseAction, MoveBaseGoal
from nav_msgs.srv import GetPlan, GetPlanRequest
from visualization_msgs.msg import Marker, MarkerArray

UNREACHABLE = float('inf')


# ---------------------------------------------------------------------------
# 순서 최적화 (출발점 0 고정, 나머지 1..n 방문 순서)
# ---------------------------------------------------------------------------
def tour_cost(order, dist, return_home):
    cost = 0.0
    prev = 0
    for i in order:
        cost += dist[prev][i]
        prev = i
    if return_home:
        cost += dist[prev][0]
    return cost


def solve_held_karp(dist, return_home):
    """정확한 해. n<=12 에서 사용 (2^n * n^2)."""
    n = len(dist) - 1
    if n == 0:
        return []
    full = (1 << n) - 1
    # best[(mask, j)] = (cost, prev_j)   j: 1..n
    best = {}
    for j in range(1, n + 1):
        best[(1 << (j - 1), j)] = (dist[0][j], 0)
    for size in range(2, n + 1):
        for subset in itertools.combinations(range(1, n + 1), size):
            mask = 0
            for s in subset:
                mask |= 1 << (s - 1)
            for j in subset:
                pmask = mask & ~(1 << (j - 1))
                cand = (UNREACHABLE, 0)
                for k in subset:
                    if k == j:
                        continue
                    c = best[(pmask, k)][0] + dist[k][j]
                    if c < cand[0]:
                        cand = (c, k)
                best[(mask, j)] = cand
    last, last_cost = 1, UNREACHABLE
    for j in range(1, n + 1):
        c = best[(full, j)][0] + (dist[j][0] if return_home else 0.0)
        if c < last_cost:
            last, last_cost = j, c
    order = []
    mask, j = full, last
    while j != 0:
        order.append(j)
        _, pj = best[(mask, j)]
        mask &= ~(1 << (j - 1))
        j = pj
    order.reverse()
    return order


def solve_heuristic(dist, return_home):
    """근사 해. 최근접 이웃 + 2-opt."""
    n = len(dist) - 1
    unvisited = set(range(1, n + 1))
    order, cur = [], 0
    while unvisited:
        nxt = min(unvisited, key=lambda k: dist[cur][k])
        order.append(nxt)
        unvisited.remove(nxt)
        cur = nxt
    improved = True
    while improved:
        improved = False
        for i in range(len(order) - 1):
            for j in range(i + 1, len(order)):
                new = order[:i] + order[i:j + 1][::-1] + order[j + 1:]
                if tour_cost(new, dist, return_home) + 1e-9 < tour_cost(order, dist, return_home):
                    order = new
                    improved = True
    return order


def solve_order(dist, return_home):
    n = len(dist) - 1
    if n <= 12:
        return solve_held_karp(dist, return_home)
    return solve_heuristic(dist, return_home)


# ---------------------------------------------------------------------------
# ROS 노드
# ---------------------------------------------------------------------------
class WaypointNavigator(object):
    def __init__(self):
        rospy.init_node('waypoint_navigation')
        self.map_frame = rospy.get_param('~map_frame', 'map')
        self.base_frame = rospy.get_param('~base_frame', 'base_link')
        self.return_home = rospy.get_param('~return_home', False)
        self.goal_timeout = rospy.get_param('~goal_timeout', 120.0)
        self.plan_tolerance = rospy.get_param('~plan_tolerance', 0.2)
        default_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'maps', 'waypoints.yaml')
        self.waypoints_file = os.path.abspath(rospy.get_param('~waypoints_file', default_file))

        self.lock = threading.Lock()
        self.waypoints = []          # [(x, y)]
        self.planned = None          # [(x, y)] 최적 순서
        self.navigating = False

        self.tf_listener = tf.TransformListener()
        self.marker_pub = rospy.Publisher('~markers', MarkerArray, queue_size=1, latch=True)
        rospy.Subscriber('/clicked_point', PointStamped, self.clicked_cb)

        self.client = actionlib.SimpleActionClient('move_base', MoveBaseAction)
        rospy.loginfo('move_base 액션 서버 대기 중...')
        self.client.wait_for_server()
        rospy.loginfo('make_plan 서비스 대기 중...')
        rospy.wait_for_service('/move_base/make_plan')
        self.make_plan = rospy.ServiceProxy('/move_base/make_plan', GetPlan)
        rospy.on_shutdown(self.on_shutdown)
        self.publish_markers()

    # ----- 입력 -----
    def clicked_cb(self, msg):
        if self.navigating:
            rospy.logwarn('주행 중에는 지점을 추가할 수 없습니다.')
            return
        p = self.to_map(msg)
        if p is None:
            return
        with self.lock:
            self.waypoints.append(p)
            self.planned = None
        print('  + 지점 %d 추가: (%.2f, %.2f)' % (len(self.waypoints), p[0], p[1]))
        self.publish_markers()

    def to_map(self, msg):
        if msg.header.frame_id in ('', self.map_frame, '/' + self.map_frame):
            return (msg.point.x, msg.point.y)
        try:
            msg.header.stamp = rospy.Time(0)
            q = self.tf_listener.transformPoint(self.map_frame, msg)
            return (q.point.x, q.point.y)
        except Exception as e:
            rospy.logwarn('좌표 변환 실패: %s' % e)
            return None

    def robot_xy(self):
        try:
            self.tf_listener.waitForTransform(self.map_frame, self.base_frame, rospy.Time(0), rospy.Duration(3.0))
            t, _ = self.tf_listener.lookupTransform(self.map_frame, self.base_frame, rospy.Time(0))
            return (t[0], t[1])
        except Exception as e:
            rospy.logerr('로봇 위치(%s->%s)를 알 수 없습니다: %s' % (self.map_frame, self.base_frame, e))
            return None

    # ----- 거리 계산 -----
    def make_pose(self, xy):
        ps = PoseStamped()
        ps.header.frame_id = self.map_frame
        ps.header.stamp = rospy.Time.now()
        ps.pose.position.x, ps.pose.position.y = xy
        ps.pose.orientation.w = 1.0
        return ps

    def plan_length(self, a, b):
        req = GetPlanRequest()
        req.start = self.make_pose(a)
        req.goal = self.make_pose(b)
        req.tolerance = self.plan_tolerance
        try:
            poses = self.make_plan(req).plan.poses
        except rospy.ServiceException as e:
            rospy.logwarn('make_plan 실패: %s' % e)
            return None
        if len(poses) < 2:
            return None
        length = 0.0
        for p, q in zip(poses[:-1], poses[1:]):
            length += math.hypot(q.pose.position.x - p.pose.position.x,
                                 q.pose.position.y - p.pose.position.y)
        return length

    def build_matrix(self, points):
        n = len(points)
        dist = [[0.0] * n for _ in range(n)]
        total = n * (n - 1) // 2
        done = 0
        for i in range(n):
            for j in range(i + 1, n):
                d = self.plan_length(points[i], points[j])
                if d is None:
                    eu = math.hypot(points[i][0] - points[j][0], points[i][1] - points[j][1])
                    d = eu * 3.0 + 10.0      # 경로 없음 -> 큰 벌점 (가능하면 마지막에 방문)
                    rospy.logwarn('경로 없음: %s -> %s (벽/장애물 안쪽 지점인지 확인)' % (self.label(i), self.label(j)))
                dist[i][j] = dist[j][i] = d
                done += 1
            if rospy.is_shutdown():
                return None
        print('  경로 거리 계산 완료 (%d쌍)' % total)
        return dist

    @staticmethod
    def label(i):
        return '출발점' if i == 0 else '지점%d' % i

    # ----- 계획 / 주행 -----
    def plan(self):
        with self.lock:
            wps = list(self.waypoints)
        if not wps:
            print('  지점이 없습니다. RViz의 Publish Point로 지도 위를 클릭하세요.')
            return None
        start = self.robot_xy()
        if start is None:
            return None
        points = [start] + wps
        print('  %d개 지점 최적 순서 계산 중...' % len(wps))
        dist = self.build_matrix(points)
        if dist is None:
            return None
        order = solve_order(dist, self.return_home)
        naive = tour_cost(list(range(1, len(points))), dist, self.return_home)
        best = tour_cost(order, dist, self.return_home)
        self.planned = [points[i] for i in order]
        print('  최적 순서: 출발 -> ' + ' -> '.join('%d' % i for i in order) + (' -> 출발' if self.return_home else ''))
        print('  예상 이동거리: %.2f m (입력 순서대로 갈 때 %.2f m)' % (best, naive))
        if self.return_home:
            self.home = start
        self.publish_markers(start)
        return self.planned

    def run(self):
        route = self.plan()
        if not route:
            return
        if self.return_home:
            route = route + [self.home]
        self.navigating = True
        ok = 0
        try:
            for idx, xy in enumerate(route):
                if rospy.is_shutdown():
                    break
                nxt = route[idx + 1] if idx + 1 < len(route) else None
                prev = route[idx - 1] if idx > 0 else self.robot_xy()
                goal = MoveBaseGoal()
                goal.target_pose = self.make_pose(xy)
                goal.target_pose.pose.orientation = self.heading(prev, xy, nxt)
                name = '출발점 복귀' if (self.return_home and idx == len(route) - 1) else '%d/%d' % (idx + 1, len(self.planned))
                print('  [%s] (%.2f, %.2f) 로 이동 중...' % (name, xy[0], xy[1]))
                self.client.send_goal(goal)
                finished = self.client.wait_for_result(rospy.Duration(self.goal_timeout))
                if rospy.is_shutdown():
                    break
                state = self.client.get_state()
                if not finished:
                    self.client.cancel_goal()
                    print('  [%s] 시간 초과(%.0fs) -> 건너뜀' % (name, self.goal_timeout))
                elif state == GoalStatus.SUCCEEDED:
                    ok += 1
                    print('  [%s] 도착' % name)
                else:
                    print('  [%s] 실패(상태 %d) -> 건너뜀' % (name, state))
        finally:
            self.navigating = False
        print('  주행 종료: %d/%d 지점 도착' % (ok, len(route)))

    @staticmethod
    def heading(prev, cur, nxt):
        """다음 지점을 바라보는 방향 (마지막이면 진행 방향 유지)."""
        if nxt is not None:
            yaw = math.atan2(nxt[1] - cur[1], nxt[0] - cur[0])
        elif prev is not None:
            yaw = math.atan2(cur[1] - prev[1], cur[0] - prev[0])
        else:
            yaw = 0.0
        q = tf.transformations.quaternion_from_euler(0, 0, yaw)
        return Quaternion(*q)

    # ----- RViz 표시 -----
    def publish_markers(self, start=None):
        arr = MarkerArray()
        clear = Marker()
        clear.action = 3  # DELETEALL
        arr.markers.append(clear)
        now = rospy.Time.now()
        pts = self.planned if self.planned else self.waypoints
        planned = self.planned is not None
        for i, (x, y) in enumerate(pts):
            s = Marker()
            s.header.frame_id, s.header.stamp = self.map_frame, now
            s.ns, s.id, s.type = 'waypoints', i, Marker.SPHERE
            s.pose.position = Point(x, y, 0.05)
            s.pose.orientation.w = 1.0
            s.scale.x = s.scale.y = s.scale.z = 0.15
            s.color.a, s.color.r, s.color.g, s.color.b = (1.0, 0.1, 0.8, 0.2) if planned else (1.0, 1.0, 0.6, 0.0)
            arr.markers.append(s)
            t = Marker()
            t.header = s.header
            t.ns, t.id, t.type = 'labels', i, Marker.TEXT_VIEW_FACING
            t.pose.position = Point(x, y, 0.3)
            t.pose.orientation.w = 1.0
            t.scale.z = 0.25
            t.color.a = t.color.r = t.color.g = t.color.b = 1.0
            t.text = str(i + 1)
            arr.markers.append(t)
        if planned and start is not None:
            line = Marker()
            line.header.frame_id, line.header.stamp = self.map_frame, now
            line.ns, line.id, line.type = 'route', 0, Marker.LINE_STRIP
            line.pose.orientation.w = 1.0
            line.scale.x = 0.04
            line.color.a, line.color.r, line.color.g, line.color.b = 0.9, 0.2, 0.6, 1.0
            route = [start] + pts + ([start] if self.return_home else [])
            line.points = [Point(x, y, 0.05) for x, y in route]
            arr.markers.append(line)
        self.marker_pub.publish(arr)

    # ----- 파일 -----
    def save(self):
        with self.lock:
            data = {'frame_id': self.map_frame,
                    'waypoints': [{'x': round(x, 3), 'y': round(y, 3)} for x, y in self.waypoints]}
        d = os.path.dirname(self.waypoints_file)
        if not os.path.isdir(d):
            os.makedirs(d)
        with open(self.waypoints_file, 'w') as f:
            yaml.safe_dump(data, f, default_flow_style=False)
        print('  %d개 지점 저장: %s' % (len(data['waypoints']), self.waypoints_file))

    def load(self):
        if not os.path.isfile(self.waypoints_file):
            print('  파일 없음: %s' % self.waypoints_file)
            return
        with open(self.waypoints_file) as f:
            data = yaml.safe_load(f) or {}
        with self.lock:
            self.waypoints = [(float(w['x']), float(w['y'])) for w in data.get('waypoints', [])]
            self.planned = None
        print('  %d개 지점 불러옴: %s' % (len(self.waypoints), self.waypoints_file))
        self.publish_markers()

    def on_shutdown(self):
        if self.navigating:
            self.client.cancel_all_goals()

    # ----- 터미널 메뉴 -----
    def loop(self):
        print(__doc__)
        while not rospy.is_shutdown():
            try:
                cmd = raw_input('\n[지점 %d개 | 복귀 %s] 명령 (Enter=주행, p, u, c, s, l, h, q) > '
                                % (len(self.waypoints), 'ON' if self.return_home else 'OFF')).strip().lower()
            except (EOFError, KeyboardInterrupt):
                break
            if cmd == '':
                self.run()
            elif cmd == 'p':
                self.plan()
            elif cmd == 'u':
                with self.lock:
                    if self.waypoints:
                        self.waypoints.pop()
                    self.planned = None
                self.publish_markers()
                print('  마지막 지점 삭제 (남은 %d개)' % len(self.waypoints))
            elif cmd == 'c':
                with self.lock:
                    self.waypoints, self.planned = [], None
                self.publish_markers()
                print('  전체 삭제')
            elif cmd == 's':
                self.save()
            elif cmd == 'l':
                self.load()
            elif cmd == 'h':
                self.return_home = not self.return_home
                self.planned = None
                print('  출발 위치 복귀: %s' % ('ON' if self.return_home else 'OFF'))
            elif cmd == 'q':
                break
            else:
                print('  알 수 없는 명령: %s' % cmd)
        rospy.signal_shutdown('quit')


if __name__ == '__main__':
    try:
        WaypointNavigator().loop()
    except rospy.ROSInterruptException:
        pass
