#!/bin/bash
echo ""
echo "=========================================================="
echo "=========================================================="
echo "same as roslaunch limo_bringup limo_navigation_diff_recovery.launch"
echo "  (장애물을 만나면 후진 후 새 경로로 재주행)"
echo "=========================================================="
echo "=========================================================="

sleep 1

source /opt/ros/melodic/setup.bash
source /home/wego/wego_ws/devel/setup.bash
roslaunch limo_bringup limo_navigation_diff_recovery.launch
