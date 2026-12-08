#!/bin/bash

sudo chmod -R 777 ./*
sudo chmod -R 777 ~/wego_ws/*
echo "rosclean purge -y" >> ~/.bashrc
source ~/.bashrc
cp -r ./desktop/* ~/Desktop

