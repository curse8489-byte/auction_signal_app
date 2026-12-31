"""Windows-safe launcher for the Local-First 0-won Auction Signal App.

Handles UTF-8 console output, checks port availability, opens the browser
once the server is actually listening, and runs Uvicorn cleanly.
"""
from __future__ import annotations

import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
PORT = int(os.environ.get("AUCTION_APP_PORT", "8765"))
URL = f"http://{HOST}:{PORT}"


def _wait_and_open_browser(url: str, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    health_url = f"{url}/api/health"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=1.0) as resp:
                if resp.status == 200:
                    webbrowser.open(url)
                    return
        except Exception:
            time.sleep(0.3)


def _port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def main() -> int:
    os.chdir(APP_ROOT)
    if str(APP_ROOT) not in sys.path:
        sys.path.insert(0, str(APP_ROOT))

    # Ensure UTF-8 stdout on Windows consoles
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    print("============================================================")
    print("  부동산 경공매 전권리 공략 시그널 앱 (월 0원 로컬 서버)")
    print(f"  접속 주소: {URL}")
    print("  종료하려면 이 창을 닫거나 Ctrl+C를 누르세요.")
    print("============================================================")
    print()

    if _port_in_use(HOST, PORT):
        print(f"[안내] 이미 {URL} 에서 서버가 실행 중입니다. 브라우저를 엽니다...")
        webbrowser.open(URL)
        return 0

    try:
        import uvicorn
    except ImportError:
        print("[오류] uvicorn 패키지가 설치되어 있지 않습니다.")
        print("터미널에서 'pip install fastapi uvicorn pymupdf requests python-dotenv'를 실행해 주세요.")
        return 1

    if os.environ.get("AUCTION_NO_BROWSER") != "1":
        opener = threading.Thread(target=_wait_and_open_browser, args=(URL,), daemon=True)
        opener.start()

    try:
        uvicorn.run("backend.main:app", host=HOST, port=PORT, log_level="info")
    except KeyboardInterrupt:
        print("\n서버를 정상 종료했습니다.")
    except Exception as exc:
        print(f"\n[오류] 서버 실행 중 문제가 발생했습니다: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
