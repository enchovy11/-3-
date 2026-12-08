echo ""
echo "=========================================================="
echo "=========================================================="
echo "same as roslaunch limo_bringup limo_gmapping_web.launch"
echo "  (웹 대시보드로 맵 작성 · 1번 limo_bringup_without_tf 먼저 실행)"
echo "=========================================================="
echo "=========================================================="
sleep 1
source /opt/ros/melodic/setup.bash
source /home/wego/wego_ws/devel/setup.bash
IP=$(hostname -I | awk '{print $1}')
echo ""
echo " 브라우저 접속 주소: http://${IP}:8000"
echo " 맵 저장: 대시보드 [맵] 패널에서 이름 입력 후 💾 저장"
echo ""
roslaunch limo_bringup limo_gmapping_web.launch
