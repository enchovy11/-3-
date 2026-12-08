#!/bin/bash
# 맵을 이름을 정해 따로 저장 (기존 save_map.sh 는 test_map 으로 덮어씀 — 그대로 둠)
echo ""
echo "=========================================================="
echo "=========================================================="
echo "same as rosrun map_server map_saver -f <이름>"
echo "  (2. lidar_mapping 또는 web_mapping 이 실행 중이어야 함)"
echo "=========================================================="
echo "=========================================================="

sleep 1

source /opt/ros/melodic/setup.bash
source /home/wego/wego_ws/devel/setup.bash
roscd limo_bringup/maps

DEFAULT="map_$(date +%m%d_%H%M)"
echo ""
echo " 지금 있는 맵 (최근 순):"
ls -t *.yaml 2>/dev/null | head -10 | while read f; do
    echo "   - $(basename "$f" .yaml)   ($(date -r "$f" '+%m/%d %H:%M'))"
done
echo ""
while true; do
    read -p " 저장할 맵 이름 (영문·숫자·_·-, Enter = $DEFAULT): " NAME
    NAME=${NAME:-$DEFAULT}
    if ! [[ "$NAME" =~ ^[A-Za-z0-9_-]+$ ]]; then
        echo "   영문, 숫자, _ , - 만 쓸 수 있습니다."
        continue
    fi
    if [ -f "$NAME.yaml" ] || [ -f "$NAME.pgm" ]; then
        read -p "   '$NAME' 맵이 이미 있습니다. 덮어쓸까요? (y/N): " YN
        [ "$YN" = "y" ] || [ "$YN" = "Y" ] || continue
    fi
    break
done

START=$(date +%s)
rosrun map_server map_saver -f "$NAME"
RC=$?

echo ""
if [ $RC -eq 0 ] && [ -f "$NAME.pgm" ] && [ $(stat -c %Y "$NAME.pgm") -ge $START ]; then
    echo "=========================================================="
    echo " 저장 완료: $(pwd)/$NAME.pgm / $NAME.yaml"
    echo " 주행할 때: web_navigation_diff 에서 맵 이름 '$NAME' 입력"
    echo "=========================================================="
else
    echo "=========================================================="
    echo " 저장 실패: gmapping(/map 토픽)이 실행 중인지 확인하세요."
    echo "=========================================================="
fi
echo ""
read -p "Enter 키를 누르면 창이 닫힙니다..."
