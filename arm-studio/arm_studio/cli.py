"""`armstudio` 指令：啟動伺服器並打開瀏覽器。"""

from __future__ import annotations

import argparse
import contextlib
import os
import signal
import socket
import sys
import threading
import time
import webbrowser

from . import __version__

HOST = "127.0.0.1"
PORT = 8000


def _listening() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1)
        return sock.connect_ex((HOST, PORT)) == 0


def _open_when_ready(url: str) -> None:
    for _ in range(120):
        if _listening():
            webbrowser.open(url)
            return
        time.sleep(0.5)


def _stop() -> None:
    from lelab.scripts.lelab import _run_stop

    _run_stop()


def main() -> None:
    parser = argparse.ArgumentParser(prog="armstudio", description="手臂工作室：SO-101 的簡單操作介面")
    parser.add_argument("--stop", action="store_true", help="關掉還在執行的手臂工作室或 LeLab")
    parser.add_argument("--no-open", action="store_true", help="不要自動打開瀏覽器")
    parser.add_argument("--version", action="version", version=f"armstudio {__version__}")
    args = parser.parse_args()
    if args.stop:
        _stop()
        return
    if _listening():
        sys.exit(f"{PORT} 連接埠已經有程式在用。先執行 armstudio --stop，再重新啟動一次。")

    url = f"http://{HOST}:{PORT}/studio/"
    print(f"手臂工作室 {__version__} 啟動中，畫面會自動打開：{url}")
    print("要結束的時候，先在畫面上按「放鬆」，再回到這裡按 Ctrl+C。")
    if not args.no_open:
        threading.Thread(target=_open_when_ready, args=(url,), daemon=True).start()

    import uvicorn

    config = uvicorn.Config(
        "arm_studio.server:app", host=HOST, port=PORT, log_level="warning", timeout_graceful_shutdown=2
    )
    server = uvicorn.Server(config)
    if os.name == "nt":
        _windows_signals(server)
    server.run()


def _windows_signals(server) -> None:
    """Windows 上 uvicorn 按 Ctrl+C 常常卡住（LeLab 也遇到），所以自己收尾後直接結束。"""
    import psutil

    server.install_signal_handlers = lambda: None
    server.capture_signals = contextlib.nullcontext

    def shutdown(_signum, _frame) -> None:
        print("正在關閉…")
        # 訊號可能打斷正拿著鎖的主執行緒，所以收尾放到另一條執行緒，並限制等待時間。
        worker = threading.Thread(target=_clean_up, daemon=True)
        worker.start()
        worker.join(timeout=30)
        for child in psutil.Process().children(recursive=True):
            with contextlib.suppress(psutil.NoSuchProcess):
                child.terminate()
        os._exit(0)

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if (sig := getattr(signal, name, None)) is not None:
            with contextlib.suppress(ValueError, OSError):
                signal.signal(sig, shutdown)


def _clean_up() -> None:
    from lelab.record import stop_recording_and_wait

    from .server import session

    try:
        session.shutdown()
    finally:
        stop_recording_and_wait()


if __name__ == "__main__":
    main()
