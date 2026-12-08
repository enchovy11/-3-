#!/bin/bash
echo ""
echo "=========================================================="
echo "=========================================================="
echo "same as rosrun map_server map_saver -f test_map"
echo "=========================================================="
echo "=========================================================="

sleep 1

source /opt/ros/melodic/setup.bash
source /home/wego/wego_ws/devel/setup.bash
roscd limo_bringup/maps
START=$(date +%s)
rosrun map_server map_saver -f test_map
RC=$?

echo ""
if [ $RC -eq 0 ] && [ -f test_map.pgm ] && [ $(stat -c %Y test_map.pgm) -ge $START ]; then
    echo "=========================================================="
    echo " 저장 완료: $(pwd)/test_map.pgm / test_map.yaml"
    echo " 저장 시각: $(date -r test_map.pgm '+%Y-%m-%d %H:%M:%S')"
    echo "=========================================================="
else
    echo "=========================================================="
    echo " 저장 실패: gmapping(/map 토픽)이 실행 중인지 확인하세요."
    echo "=========================================================="
fi
echo ""
read -p "Enter 키를 누르면 창이 닫힙니다..."
