"""`armstudio` 指令：啟動伺服器並打開瀏覽器。"""

from __future__ import annotations

import argparse
import contextlib
import os
import signal
import socket
import sys
import threading
import traceback

from . import __version__, launcher, update

HOST = "127.0.0.1"
PORT = 8000


def _listening() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1)
        return sock.connect_ex((HOST, PORT)) == 0


def _stop() -> None:
    from lelab.scripts.lelab import _run_stop

    _run_stop()


def main() -> None:
    parser = argparse.ArgumentParser(prog="armstudio", description="手臂工作室：SO-101 的簡單操作介面")
    parser.add_argument("--stop", action="store_true", help="關掉還在執行的手臂工作室或 LeLab")
    parser.add_argument("--no-open", action="store_true", help="不要自動打開瀏覽器")
    parser.add_argument("--window", action="store_true", help="用獨立視窗打開畫面（桌面圖示會用這個）")
    parser.add_argument("--shortcut", action="store_true", help="在桌面放一個圖示，以後雙擊就能啟動")
    parser.add_argument("--version", action="version", version=f"armstudio {__version__}")
    args = parser.parse_args()
    update.remember_tools()
    if args.stop:
        _stop()
    elif args.shortcut:
        _shortcut()
    else:
        try:
            with contextlib.suppress(KeyboardInterrupt):
                _run(window=args.window, show=not args.no_open)
        except (Exception, SystemExit) as error:
            if not args.window:
                raise
            # 從桌面圖示啟動時，出錯後視窗會立刻消失，要停下來讓人看得到訊息
            if isinstance(error, SystemExit):
                print(error)
            else:
                traceback.print_exc()
            with contextlib.suppress(EOFError):
                input("沒有啟動成功。把上面的訊息拍下來，再按 Enter 關閉。")
            sys.exit(1)


def _shortcut() -> None:
    try:
        path = launcher.make_shortcut()
    except OSError as error:
        sys.exit(f"桌面圖示沒有放成功：{error}")
    print(f"桌面圖示放好了：{path}\n以後雙擊「{launcher.APP_NAME}」就能啟動。")


def _run(window: bool, show: bool) -> None:
    base = f"http://{HOST}:{PORT}"
    url = f"{base}/studio/"
    if _listening():
        if not launcher.studio_running(base):
            sys.exit(f"{PORT} 連接埠已經有程式在用。先執行 armstudio --stop，再重新啟動一次。")
        print("手臂工作室已經在執行了，直接打開畫面。")
        if show:
            launcher.open_page(url, window)
        return

    print(f"手臂工作室 {__version__} 啟動中，畫面會自動打開：{url}")
    print("使用時這個視窗不要關。要結束的時候，先在畫面上按「放鬆」，再回到這裡按 Ctrl+C。")
    with launcher.starting_page(HOST, PORT):
        if show:
            launcher.open_page(url, window)
        import uvicorn

        from .server import app  # 會載入 PyTorch，第一次可能要一分鐘

    config = uvicorn.Config(app, host=HOST, port=PORT, log_level="warning", timeout_graceful_shutdown=2)
    server = uvicorn.Server(config)
    after: list[str] = []
    if os.name == "nt":
        quit_now = _windows_signals(server)
        update.restart_into = lambda command: _soon(lambda: quit_now(command))
    else:

        def stop_then(command: list[str]) -> None:
            after.extend(command)
            server.should_exit = True

        update.restart_into = lambda command: _soon(lambda: stop_then(command))
    print("準備好了。")
    server.run()
    if after:
        os.execv(after[0], after)


def _soon(job) -> None:
    """等這次的回應送回畫面，再結束程式。"""
    timer = threading.Timer(0.5, job)
    timer.daemon = True
    timer.start()


def _windows_signals(server):
    """Windows 上 uvicorn 按 Ctrl+C 常常卡住（LeLab 也遇到），所以自己收尾後直接結束。

    回傳的函式也是用同樣的方式結束，但結束前會先打開更新程式。
    """
    import psutil

    server.install_signal_handlers = lambda: None
    server.capture_signals = contextlib.nullcontext

    def quit_now(then: list[str] | None = None) -> None:
        print("正在關閉…")
        # 訊號可能打斷正拿著鎖的主執行緒，所以收尾放到另一條執行緒，並限制等待時間。
        worker = threading.Thread(target=_clean_up, daemon=True)
        worker.start()
        worker.join(timeout=30)
        for child in psutil.Process().children(recursive=True):
            with contextlib.suppress(psutil.NoSuchProcess):
                child.terminate()
        if then:
            update.new_console(then)
        os._exit(0)

    def shutdown(_signum, _frame) -> None:
        quit_now()

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if (sig := getattr(signal, name, None)) is not None:
            with contextlib.suppress(ValueError, OSError):
                signal.signal(sig, shutdown)
    return quit_now


def _clean_up() -> None:
    from lelab.record import stop_recording_and_wait

    from .server import session

    try:
        session.shutdown()
    finally:
        stop_recording_and_wait()


if __name__ == "__main__":
    main()
