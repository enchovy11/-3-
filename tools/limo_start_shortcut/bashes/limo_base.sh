#!/bin/bash
echo ""
echo "============================================"
echo "============================================"
echo "same as roslaunch limo_base limo_base.launch"
echo "============================================"
echo "============================================"

sleep 1

source /opt/ros/melodic/setup.bash
source /home/wego/wego_ws/devel/setup.bash
roslaunch limo_base limo_base.launch