# -*- coding: utf-8 -*-
"""설정 파일(config.json) 읽기. 없으면 기본값으로 새로 만듦."""
import io
import json
import os

DEFAULTS = {
    "port": 8080,                 # 관제 서버 포트 (브라우저: http://<노트북IP>:8080)
    "mode": "sim",                # 시작 모드: sim(가상 로봇) / real(실제 LIMO)
    "robot_host": "10.0.0.250",   # LIMO IP
    "rosbridge_port": 9090,       # LIMO rosbridge 포트
    "robot_web_port": 8000,       # LIMO 웹서버 포트 (맵 파일 받아올 때 사용)
    "sim_speed_mps": 0.3,         # 가상 로봇 속도 [m/s]
    "sim_time_scale": 1.0,        # 가상 로봇 배속 (리허설 때 2~4 로 올리면 빨라짐)
    "real_speed_est_mps": 0.2,    # 실제 로봇 평균 속도 추정값 (도착 예상 시간 계산용)
    "load_time_est_s": 40,        # 적치 예상 시간 [s] (기록이 쌓이면 실제 평균 사용)
    "unload_time_est_s": 40,      # 하역 예상 시간 [s]
    "approve_time_est_s": 10,     # 관리자 승인 예상 시간 [s] (자동 모드면 0)
    "arrive_tolerance_m": 0.3,    # 이미 이 거리 안에 있으면 이동 없이 도착 처리
    "leg_timeout_s": 300,         # 한 구간 이동이 이보다 오래 걸리면 경고
    "battery_warn_v": 10.5,       # 배터리 경고 전압 [V]
    "planner_cell_m": 0.1,        # 가상 로봇 경로 계획 격자 크기 [m]
    "planner_inflate_m": 0.15     # 가상 로봇 경로가 벽에서 떨어지는 거리 [m]
}


def load_config(path):
    cfg = dict(DEFAULTS)
    if os.path.exists(path):
        with io.open(path, encoding='utf-8-sig') as f:
            try:
                cfg.update(json.load(f))
            except ValueError as e:
                raise SystemExit('config.json 형식이 잘못되었습니다: %s' % e)
    else:
        with io.open(path, 'w', encoding='utf-8') as f:
            f.write(json.dumps(DEFAULTS, indent=2, ensure_ascii=False))
    return cfg
