echo ""
echo "=========================================================="
echo "=========================================================="
echo " 웹 대시보드 열기 (2번 web_mapping / web_navigation 실행 후)"
echo "=========================================================="
echo "=========================================================="
IP=$(hostname -I | awk '{print $1}')
echo ""
echo " 같은 Wi-Fi 의 PC/태블릿/폰 브라우저에서:  http://${IP}:8000"
echo " (LIMO 자원 절약을 위해 다른 기기에서 여는 것을 권장)"
echo ""
if ! curl -s -o /dev/null --max-time 2 http://localhost:8000/; then
    echo " ⚠ 대시보드 서버가 아직 실행되지 않았습니다. 2번 바로가기를 먼저 실행하세요."
    echo ""
    read -p "Enter 키를 누르면 창이 닫힙니다..."
    exit 1
fi
read -p " 이 LIMO 화면에서도 열까요? [y/N] " ANS
if [ "$ANS" = "y" ] || [ "$ANS" = "Y" ]; then
    nohup chromium-browser --new-window http://localhost:8000 > /dev/null 2>&1 &
    sleep 2
fi
