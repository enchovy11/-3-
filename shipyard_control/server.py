#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
조선소 자재 운송 통합 관제 서버
  실행:   python server.py            (설정은 config.json, 처음 실행 시 자동 생성)
  옵션:   --sim        가상 로봇으로 시작
          --real       실제 LIMO 로 시작 (--robot 10.0.0.250 으로 IP 지정)
          --port 8080  포트
          --no-browser 브라우저 자동으로 열지 않기
필요한 것: Python 3.6 이상 (추가 설치 없음)
"""
import argparse
import os
import sys
import threading
import webbrowser

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

from app.config import load_config  # noqa: E402
from app.core import Core  # noqa: E402
from app.http_api import make_server, lan_ips  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=u'조선소 자재 운송 통합 관제 서버')
    ap.add_argument('--port', type=int)
    ap.add_argument('--sim', action='store_true', help=u'가상 로봇으로 시작')
    ap.add_argument('--real', action='store_true', help=u'실제 LIMO 로 시작')
    ap.add_argument('--robot', help=u'LIMO IP 주소')
    ap.add_argument('--data', help=u'데이터 폴더 (기본: ./data)')
    ap.add_argument('--no-browser', action='store_true')
    args = ap.parse_args()

    cfg = load_config(os.path.join(BASE, 'config.json'))
    if args.port:
        cfg['port'] = args.port
    data_dir = os.path.abspath(args.data or os.path.join(BASE, 'data'))
    if not os.path.isdir(data_dir):
        os.makedirs(data_dir)

    core = Core(cfg, data_dir)
    mode = 'real' if args.real else 'sim' if args.sim else (core.db.get('mode') or cfg.get('mode', 'sim'))
    core.set_mode(mode, args.robot)

    try:
        srv = make_server(core, cfg['port'], os.path.join(BASE, 'web'))
    except OSError as e:
        print(u'\n[오류] 포트 %d 를 열 수 없습니다 (이미 실행 중인지 확인하세요): %s' % (cfg['port'], e))
        core.shutdown()
        sys.exit(1)

    port = cfg['port']
    print(u'')
    print(u'=' * 60)
    print(u'  조선소 자재 운송 통합 관제 서버 실행 중')
    print(u'  관리자 화면 (이 PC):   http://localhost:%d' % port)
    for ip in lan_ips():
        print(u'  작업자 화면 (폰):      http://%s:%d/worker' % (ip, port))
    print(u'  모드: %s' % (u'가상 로봇' if mode == 'sim' else u'실제 로봇 %s' % core.robot_host))
    print(u'  종료: Ctrl+C')
    print(u'=' * 60)
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, args=['http://localhost:%d' % port]).start()
    try:
        srv.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print(u'\n종료합니다…')
    finally:
        core.shutdown()
        srv.server_close()


if __name__ == '__main__':
    main()
