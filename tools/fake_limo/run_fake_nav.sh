#!/bin/bash
# 가짜 LIMO 로 주행 시험 (로봇은 움직이지 않음)
#   ./run_fake_nav.sh start [맵이름] [x y yaw_deg]   예) ./run_fake_nav.sh start map001
#   ./run_fake_nav.sh stop
# 실제 로봇 프로그램(1. limo_bringup_without_tf 등)이 켜져 있으면 먼저 끄세요. 둘이 같은 토픽을 씁니다.
# 켜지면 웹 대시보드 http://<LIMO IP>:8000 와 관제 서버(실제 로봇 모드, IP=LIMO)에서 평소처럼 쓰면 됩니다.
# 끌 때는 이 스크립트가 켠 프로세스만 끕니다 (PID 파일 기준).
HERE="$(cd "$(dirname "$0")" && pwd)"
LOG=/tmp/fake_limo_logs
PIDS=$LOG/pids
source /opt/ros/melodic/setup.bash
source ~/wego_ws/devel/setup.bash

stop_all() {
  [ -f $PIDS ] || return 0
  # 나중에 켠 것부터 (roslaunch 는 SIGINT 를 받으면 자기 노드들을 정리하고 끝남)
  tac $PIDS | while read pid name; do
    kill -INT "$pid" 2>/dev/null
  done
  for i in $(seq 1 30); do
    alive=0
    while read pid name; do kill -0 "$pid" 2>/dev/null && alive=1; done < $PIDS
    [ $alive = 0 ] && break
    sleep 0.5
  done
  while read pid name; do kill -9 "$pid" 2>/dev/null; done < $PIDS
  rm -f $PIDS
}

run() {   # run <이름> <명령...>  : 백그라운드로 켜고 PID 기록
  local name=$1; shift
  setsid nohup "$@" > $LOG/$name.log 2>&1 < /dev/null &
  echo "$! $name" >> $PIDS
}

case "$1" in
  stop)
    stop_all; echo "가짜 LIMO 시험을 껐습니다"; exit 0 ;;
  start) ;;
  *) echo "사용법: $0 start [맵이름] [x y yaw_deg]  |  $0 stop"; exit 1 ;;
esac

MAP=${2:-test_map}
MAPS_DIR=$(rospack find limo_bringup)/maps
[ -f "$MAPS_DIR/$MAP.yaml" ] || { echo "맵이 없습니다: $MAPS_DIR/$MAP.yaml"; ls "$MAPS_DIR"/*.yaml; exit 1; }
if pgrep -x limo_base_node >/dev/null || pgrep -x ydlidar_node >/dev/null; then
  echo "실제 로봇 프로그램(limo_base / ydlidar)이 실행 중입니다. 먼저 끄세요."; exit 1
fi
if pgrep -x move_base >/dev/null; then
  echo "다른 주행 프로그램(move_base)이 이미 실행 중입니다. 먼저 끄세요."; exit 1
fi
mkdir -p $LOG
stop_all
if ! rosnode list >/dev/null 2>&1; then
  run roscore roscore
  for i in $(seq 1 40); do rosnode list >/dev/null 2>&1 && break; sleep 0.5; done
fi
run tf_imu rosrun tf static_transform_publisher 0 0 0 0 0 0 /base_link /imu_link 10
run tf_laser rosrun tf static_transform_publisher 0.105 0 0.08 0 0 0 /base_link /laser_link 10
run fake_limo python "$HERE/fake_limo.py" "$MAPS_DIR/$MAP.yaml" ${3:-0} ${4:-0} ${5:-0}
run nav roslaunch limo_bringup limo_navigation_diff_web.launch map:=$MAP
echo "가짜 LIMO 시험 시작: 맵 '$MAP' (로그: $LOG)"
echo "  웹 대시보드: http://$(hostname -I | awk '{print $1}'):8000   끄기: $0 stop"
