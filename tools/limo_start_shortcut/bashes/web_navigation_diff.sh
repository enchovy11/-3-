#  사용: web_navigation_diff.sh            → 일반 주행
#        web_navigation_diff.sh recovery   → 장애물 후진 복구 버전
RECOVERY=false
TITLE="limo_navigation_diff_web.launch"
if [ "$1" = "recovery" ]; then
    RECOVERY=true
    TITLE="limo_navigation_diff_web.launch recovery:=true"
fi
echo ""
echo "=========================================================="
echo "=========================================================="
echo "same as roslaunch limo_bringup ${TITLE}"
echo "  (웹 대시보드로 목적지 지정 · 1번 limo_bringup_without_tf 먼저 실행)"
echo "=========================================================="
echo "=========================================================="
sleep 1
source /opt/ros/melodic/setup.bash
source /home/wego/wego_ws/devel/setup.bash

MAPS_DIR=$(rospack find limo_bringup)/maps
echo ""
echo " 저장된 맵 (최근 순):"
ls -t "$MAPS_DIR"/*.yaml 2>/dev/null | head -15 | while read f; do
    echo "   - $(basename "$f" .yaml)   ($(date -r "$f" '+%m/%d %H:%M'))"
done
echo ""
while true; do
    read -p " 사용할 맵 이름 (Enter = test_map): " MAP
    MAP=${MAP:-test_map}
    if [ -f "$MAPS_DIR/$MAP.yaml" ]; then
        break
    fi
    echo "   '$MAP' 맵이 없습니다. 위 목록의 이름을 입력하세요."
done

IP=$(hostname -I | awk '{print $1}')
echo ""
echo " 맵: $MAP"
echo " 브라우저 접속 주소: http://${IP}:8000"
echo ""
roslaunch limo_bringup limo_navigation_diff_web.launch map:="$MAP" recovery:=$RECOVERY
