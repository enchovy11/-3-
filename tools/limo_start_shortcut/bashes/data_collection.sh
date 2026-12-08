#!/bin/bash
# 학습용 이미지 수집: 더블클릭 -> 카메라 실행 + 자동 저장, 창 닫기(Ctrl+C) -> 저장 종료
RATE=2.0                                         # 초당 저장 장수 (필요하면 수정)
SAVE_DIR=$HOME/dataset/raw_$(date +%Y%m%d_%H%M%S)  # 실행할 때마다 새 폴더

source /opt/ros/melodic/setup.bash
source /home/wego/wego_ws/devel/setup.bash
mkdir -p "$SAVE_DIR"

# 카메라가 이미 켜져 있으면 다시 켜지 않음
START_CAMERA=true
if timeout 3 rostopic list 2>/dev/null | grep -qx /camera/rgb/image_raw; then
    START_CAMERA=false
fi

echo ""
echo "=========================================================="
echo " 학습 데이터 수집"
echo "   저장 폴더 : $SAVE_DIR"
echo "   저장 속도 : 초당 $RATE 장"
echo "   카메라    : $([ $START_CAMERA = true ] && echo '새로 실행' || echo '이미 실행 중 -> 그대로 사용')"
echo "   종료      : Ctrl+C 또는 창 닫기"
echo "=========================================================="
echo ""
sleep 1

finish() {
    N=$(ls "$SAVE_DIR"/*.jpg 2>/dev/null | wc -l)
    echo ""
    echo "=========================================================="
    echo " 수집 종료: $N 장 저장됨"
    echo "   $SAVE_DIR"
    echo ""
    echo " PC 로 받기 (PC 터미널에서):"
    echo "   scp -r wego@$(hostname -I | awk '{print $1}'):$SAVE_DIR ."
    echo "=========================================================="
    [ "$N" -eq 0 ] && rmdir "$SAVE_DIR" 2>/dev/null
}
trap true INT   # Ctrl+C 는 roslaunch 만 종료시키고, 이 스크립트는 결과 출력까지 계속

roslaunch limo_bringup data_collection.launch save_dir:="$SAVE_DIR" rate:=$RATE start_camera:=$START_CAMERA

finish
read -p "Enter 키를 누르면 창이 닫힙니다..."
