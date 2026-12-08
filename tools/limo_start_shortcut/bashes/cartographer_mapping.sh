#!/bin/bash
echo ""
echo "=========================================================="
echo "=========================================================="
echo "same as roslaunch limo_bringup limo_cartographer.launch"
echo "  (1. limo_bringup_without_tf 먼저 실행)"
echo "  맵 저장: 3. save_map_as (이름 지정) 또는 3. save_map (test_map)"
echo "=========================================================="
echo "=========================================================="

sleep 1

source /opt/ros/melodic/setup.bash
source /home/wego/wego_ws/devel/setup.bash
roslaunch limo_bringup limo_cartographer.launch
