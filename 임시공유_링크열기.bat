@echo off
chcp 65001 >nul
echo ========================================================
echo   부동산 경공매 앱 임시 공유 링크 (Cloudflare Tunnel)
echo   - 앱 서버(실행하기.bat)가 켜져 있어야 접속됩니다.
echo   - 아래에 표시되는 https://....trycloudflare.com 주소를
echo     상대방에게 보내주세요. 창을 닫으면 공유가 종료됩니다.
echo ========================================================
echo.
"C:\Program Files (x86)\cloudflared\cloudflared.exe" tunnel --url http://127.0.0.1:8765
if errorlevel 1 (
  cloudflared tunnel --url http://127.0.0.1:8765
)
pause
