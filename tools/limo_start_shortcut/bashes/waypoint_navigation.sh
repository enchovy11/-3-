#!/bin/bash
echo ""
echo "=================================================="
echo "=================================================="
echo "same as rosrun limo_bringup waypoint_navigation.py"
echo "  (lidar_navigation 1, 2번 실행 후 사용)"
echo "=================================================="
echo "=================================================="

sleep 1

source /opt/ros/melodic/setup.bash
source /home/wego/wego_ws/devel/setup.bash
rosrun limo_bringup waypoint_navigation.py
