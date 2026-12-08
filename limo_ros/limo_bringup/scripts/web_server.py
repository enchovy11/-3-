#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
웹 대시보드 서버 (python2/3 공용)
  - web/ 폴더의 페이지 제공
  - GET  /api/maps       : maps/ 폴더의 맵 목록
  - GET  /maps/<이름>.yaml|.pgm : 맵 파일 내려받기 (노트북 관제 서버가 현재 주행 맵을 받아 감)
  - POST /api/maps/save  : {"name": "...", "overwrite": false} → map_saver 로 현재 /map 저장
      · 같은 이름이 있으면 409 로 거절 (overwrite=true 일 때만 덮어씀)
      · 덮어쓸 때는 기존 파일을 maps/backup/ 으로 옮겨 둠
"""
from __future__ import unicode_literals

import json
import os
import re
import shutil
import subprocess
import threading
import time

import rospy

try:  # python3
    from http.server import SimpleHTTPRequestHandler
    from socketserver import ThreadingTCPServer
    from urllib.parse import unquote
except ImportError:  # python2 (melodic 기본)
    from SimpleHTTPServer import SimpleHTTPRequestHandler
    from SocketServer import ThreadingTCPServer
    from urllib import unquote

NAME_RE = re.compile(r'^[A-Za-z0-9_\-]{1,64}$')
MAP_FILE_RE = re.compile(r'^/maps/([^/\\]+)\.(yaml|pgm)$')
MAP_TYPES = {'yaml': 'text/plain; charset=utf-8', 'pgm': 'image/x-portable-graymap'}
SAVE_TIMEOUT = 30.0          # [s] /map 을 못 받으면 포기
CFG = {}                     # main() 에서 채움
save_lock = threading.Lock()


def list_maps():
    d = CFG['maps_dir']
    out = []
    for f in sorted(os.listdir(d)):
        if not f.endswith('.yaml') or f.startswith('.'):
            continue
        name = f[:-5]
        st = os.stat(os.path.join(d, f))
        out.append({'name': name, 'mtime': int(st.st_mtime),
                    'active': name == CFG['active_map']})
    out.sort(key=lambda m: -m['mtime'])
    return out


def backup_existing(name):
    d = CFG['maps_dir']
    bdir = os.path.join(d, 'backup')
    if not os.path.isdir(bdir):
        os.makedirs(bdir)
    stamp = time.strftime('%Y%m%d_%H%M%S')
    moved = []
    for ext in ('.yaml', '.pgm'):
        src = os.path.join(d, name + ext)
        if os.path.exists(src):
            dst = os.path.join(bdir, '%s_%s%s' % (name, stamp, ext))
            shutil.move(src, dst)
            moved.append(os.path.basename(dst))
    # yaml 안의 image: 경로는 파일명 기준이라 백업본도 짝을 맞춰 줌
    by = os.path.join(bdir, '%s_%s.yaml' % (name, stamp))
    if os.path.exists(by):
        with open(by) as f:
            txt = f.read()
        txt = re.sub(r'^image:.*$', 'image: %s_%s.pgm' % (name, stamp), txt, flags=re.M)
        with open(by, 'w') as f:
            f.write(txt)
    return moved


def save_map(name, overwrite):
    if not NAME_RE.match(name or ''):
        return 400, {'error': '이름은 영문/숫자/_/- 만 사용할 수 있습니다 (최대 64자)'}
    d = CFG['maps_dir']
    exists = os.path.exists(os.path.join(d, name + '.yaml')) or \
        os.path.exists(os.path.join(d, name + '.pgm'))
    if exists and not overwrite:
        return 409, {'error': "'%s' 맵이 이미 있습니다" % name, 'exists': True}
    if exists and name == CFG['active_map']:
        rospy.logwarn("map_save: overwriting active map '%s'", name)

    if not save_lock.acquire(False):
        return 409, {'error': '다른 저장이 진행 중입니다'}
    try:
        tmp_base = os.path.join(d, '.saving_%s' % name)
        for ext in ('.yaml', '.pgm'):
            if os.path.exists(tmp_base + ext):
                os.remove(tmp_base + ext)
        # map_saver 는 /map 을 한 번 받으면 저장하고 종료함
        p = subprocess.Popen(['rosrun', 'map_server', 'map_saver', '-f', tmp_base],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        t0 = time.time()
        while p.poll() is None and time.time() - t0 < SAVE_TIMEOUT:
            time.sleep(0.2)
        if p.poll() is None:
            p.kill()
            p.wait()
            return 504, {'error': '/map 토픽을 받지 못했습니다 (gmapping 실행 중인지 확인)'}
        log = p.stdout.read().decode('utf-8', 'replace') if p.stdout else ''
        if p.returncode != 0 or not os.path.exists(tmp_base + '.yaml'):
            return 500, {'error': 'map_saver 실패', 'log': log[-500:]}

        moved = backup_existing(name) if exists else []
        os.rename(tmp_base + '.pgm', os.path.join(d, name + '.pgm'))
        with open(tmp_base + '.yaml') as f:
            txt = f.read()
        txt = re.sub(r'^image:.*$', 'image: %s.pgm' % name, txt, flags=re.M)
        with open(os.path.join(d, name + '.yaml'), 'w') as f:
            f.write(txt)
        os.remove(tmp_base + '.yaml')
        rospy.loginfo("map_save: saved '%s' (backup: %s)", name, ', '.join(moved) or 'none')
        return 200, {'ok': True, 'name': name, 'backup': moved}
    finally:
        save_lock.release()


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):
        rospy.logdebug("web: " + fmt, *args)

    def end_headers(self):
        # 페이지 수정 후 브라우저 캐시 때문에 옛 버전이 뜨는 것 방지
        self.send_header("Cache-Control", "no-store")
        SimpleHTTPRequestHandler.end_headers(self)

    def send_json(self, code, obj):
        body = json.dumps(obj).encode('utf-8')  # ascii 이스케이프 → py2/3 모두 안전
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split('?')[0]
        if path == '/api/maps':
            return self.send_json(200, {'maps': list_maps(), 'active': CFG['active_map'],
                                        'mode': CFG['mode']})
        m = MAP_FILE_RE.match(path)
        if m:
            return self.send_map_file(unquote(m.group(1)), m.group(2))
        return SimpleHTTPRequestHandler.do_GET(self)

    def send_map_file(self, name, ext):
        # maps/ 폴더 안의 파일만 (../ 같은 경로는 거절)
        if not name or name.startswith('.') or '/' in name or '\\' in name:
            return self.send_json(400, {'error': 'bad map name'})
        f = os.path.join(CFG['maps_dir'], name + '.' + ext)
        if not os.path.isfile(f):
            return self.send_json(404, {'error': "map '%s' not found" % name})
        with open(f, 'rb') as fp:
            body = fp.read()
        self.send_response(200)
        self.send_header('Content-Type', MAP_TYPES[ext])
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path.split('?')[0] != '/api/maps/save':
            return self.send_json(404, {'error': 'not found'})
        try:
            n = int(self.headers.get('Content-Length', 0))
            req = json.loads(self.rfile.read(n).decode('utf-8') or '{}')
        except Exception:
            return self.send_json(400, {'error': '잘못된 요청'})
        code, res = save_map(req.get('name', ''), bool(req.get('overwrite')))
        self.send_json(code, res)


def main():
    rospy.init_node("nav_web_server")
    here = os.path.dirname(os.path.abspath(__file__))
    port = int(rospy.get_param("~port", 8000))
    root = os.path.abspath(rospy.get_param("~root", os.path.join(here, "..", "web")))
    CFG['maps_dir'] = os.path.abspath(rospy.get_param("~maps_dir", os.path.join(here, "..", "maps")))
    CFG['active_map'] = rospy.get_param("~active_map", "")     # navigation 이 쓰는 맵 이름
    CFG['mode'] = rospy.get_param("~mode", "navigation")        # navigation | mapping
    os.chdir(root)

    ThreadingTCPServer.allow_reuse_address = True
    ThreadingTCPServer.daemon_threads = True
    server = ThreadingTCPServer(("0.0.0.0", port), Handler)
    threading.Thread(target=server.serve_forever).start()
    rospy.loginfo("web dashboard: http://<LIMO_IP>:%d  (mode=%s, maps=%s)", port, CFG['mode'], CFG['maps_dir'])

    rospy.on_shutdown(server.shutdown)
    run_pose_publisher()          # rospy.is_shutdown() 까지 루프
    server.server_close()


def run_pose_publisher():
    """
    TF(map → base_link)로 로봇 위치를 계산해 ~robot_pose 로 발행.
    amcl 이 없는 맵 작성(gmapping) 중에도 대시보드에 로봇을 표시하기 위함.
    """
    import tf2_ros
    from geometry_msgs.msg import PoseStamped

    map_frame = rospy.get_param("~map_frame", "map")
    base_frame = rospy.get_param("~base_frame", "base_link")
    rate_hz = float(rospy.get_param("~pose_rate", 5.0))
    buf = tf2_ros.Buffer(cache_time=rospy.Duration(5.0))
    tf2_ros.TransformListener(buf)
    pub = rospy.Publisher("~robot_pose", PoseStamped, queue_size=1)

    rate = rospy.Rate(rate_hz)
    warned = False
    while not rospy.is_shutdown():
        try:
            t = buf.lookup_transform(map_frame, base_frame, rospy.Time(0), rospy.Duration(0.1))
            msg = PoseStamped()
            msg.header = t.header
            msg.pose.position.x = t.transform.translation.x
            msg.pose.position.y = t.transform.translation.y
            msg.pose.position.z = t.transform.translation.z
            msg.pose.orientation = t.transform.rotation
            pub.publish(msg)
            warned = False
        except (tf2_ros.LookupException, tf2_ros.ConnectivityException, tf2_ros.ExtrapolationException):
            if not warned:
                rospy.loginfo("robot_pose: waiting for TF %s -> %s", map_frame, base_frame)
                warned = True
        try:
            rate.sleep()
        except rospy.ROSInterruptException:
            break


if __name__ == "__main__":
    main()
