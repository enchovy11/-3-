# 가짜 LIMO (로봇 없이 주행 시험)

실제 바퀴·라이다 대신 저장된 맵 안에서 로봇을 움직이는 노드입니다. 진짜 주행 프로그램(move_base, amcl, EKF, rosbridge, 웹 대시보드)은 그대로 돌아갑니다.

```
./run_fake_nav.sh start map001          # 맵 이름 (limo_bringup/maps/<이름>.yaml), 출발 위치 기본 0 0 0
./run_fake_nav.sh start map001 1.0 2.0 90   # 출발 위치 x y 방향(도)
./run_fake_nav.sh stop
```

- 켜고 30초쯤 뒤 웹 대시보드 `http://<LIMO IP>:8000` 에서 목적지를 찍으면 가상으로 주행합니다. 관제 대시보드도 "실제 로봇" 모드로 LIMO IP에 연결하면 그대로 동작합니다.
- 실제 로봇 프로그램(`1. limo_bringup_without_tf`)이나 다른 move_base 가 켜져 있으면 시작하지 않습니다.
- `stop` 은 이 스크립트가 켠 프로세스만 끕니다. 로그는 `/tmp/fake_limo_logs/`.
- 흉내 내는 것: `/odom`, `/imu`, `/scan`(앞쪽 -90~90°, 8 Hz, 최대 8 m), `/limo_status`(배터리). 벽은 통과하지 못합니다.
- 흉내 못 내는 것: 바퀴 미끄러짐, 라이다 잡음, 맵에 없는 장애물(사람·상자). 이런 건 실제 주행으로 확인하세요.
