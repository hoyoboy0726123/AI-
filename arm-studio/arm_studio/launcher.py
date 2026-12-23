"""啟動時的畫面、獨立視窗和桌面圖示。這裡不能匯入 lelab：它要載入 PyTorch，會很久。"""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import threading
import urllib.request
import webbrowser
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

UI_DIST = Path(__file__).parent / "ui_dist"
APP_NAME = "手臂工作室"


def studio_running(base: str) -> bool:
    """連接埠上的程式是不是手臂工作室（包含還在啟動中的）。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"{base}/studio-api/about", timeout=3) as response:
            about = json.load(response)
    except (OSError, ValueError):
        return False
    return isinstance(about, dict) and ("starting" in about or "joints" in about)


class _Starting(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/studio-api/about":
            kind, body = "application/json", json.dumps(self.server.status).encode()
        else:
            page = UI_DIST / "offline.html"
            kind = "text/html; charset=utf-8"
            body = page.read_bytes() if page.is_file() else "正在啟動，請稍後重新整理。".encode()
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args) -> None:
        pass


class _StartingServer(ThreadingHTTPServer):
    daemon_threads = True
    # Windows 的 SO_REUSEADDR 會讓兩個程式搶到同一個連接埠
    allow_reuse_address = os.name != "nt"
    status: dict


def starting_page(host: str, port: int, status: dict | None = None) -> contextlib.AbstractContextManager:
    """真的伺服器載入好之前，先在同一個連接埠顯示「正在啟動」或更新進度。"""
    server = _StartingServer((host, port), _Starting)
    server.status = {"starting": True} if status is None else status
    return _serving(server)


@contextlib.contextmanager
def _serving(server: _StartingServer) -> Iterator[None]:
    threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
    try:
        yield
    finally:
        server.shutdown()
        server.server_close()


def _browser() -> str | None:
    """能開獨立視窗的瀏覽器（Edge 或 Chrome）。"""
    if os.name == "nt":
        roots = [os.environ.get(k) for k in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")]
        apps = (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe")
        found = (Path(root) / app for app in apps for root in roots if root)
    elif sys.platform == "darwin":
        names = ("Google Chrome", "Microsoft Edge")
        found = (Path(f"/Applications/{n}.app/Contents/MacOS/{n}") for n in names)
    else:
        names = ("google-chrome", "chromium", "chromium-browser", "microsoft-edge")
        found = (Path(p) for n in names if (p := shutil.which(n)))
    return next((str(p) for p in found if p.is_file()), None)


def open_page(url: str, window: bool = False) -> None:
    """打開畫面。window=True 時用沒有網址列的獨立視窗。"""
    browser = _browser() if window else None
    if os.name == "nt":
        # 關閉程式時會結束所有子程序。透過 start 打開，瀏覽器就不是我們的子程序，不會被一起關掉。
        target = [browser, f"--app={url}"] if browser else [url]
        subprocess.Popen(["cmd", "/c", "start", "", *target])
    elif browser:
        quiet = subprocess.DEVNULL
        subprocess.Popen([browser, f"--app={url}"], stdout=quiet, stderr=quiet, start_new_session=True)
    else:
        webbrowser.open(url)


# WScript.Shell 存檔時不一定吃得下中文檔名，所以先用英文存，再改名。
_WINDOWS_SHORTCUT = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$desktop = [Environment]::GetFolderPath('Desktop')
$temp = Join-Path $env:TEMP 'ArmStudio.lnk'
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($temp)
$link.TargetPath = $env:ARMSTUDIO_EXE
$link.Arguments = '--window'
$link.IconLocation = $env:ARMSTUDIO_ICON
$link.WorkingDirectory = $env:USERPROFILE
$link.Save()
$final = Join-Path $desktop ($env:ARMSTUDIO_NAME + '.lnk')
Move-Item -LiteralPath $temp -Destination $final -Force
Write-Output $final
"""


def app_command() -> list[str]:
    """用來啟動手臂工作室的指令。"""
    return [os.path.abspath(shutil.which("armstudio") or sys.argv[0])]


def make_shortcut() -> Path:
    """在桌面放一個圖示，雙擊就啟動。回傳圖示的位置。"""
    exe = app_command()[0]
    if os.name == "nt":
        env = {
            **os.environ,
            "ARMSTUDIO_EXE": exe,
            "ARMSTUDIO_ICON": str(UI_DIST / "icon.ico"),
            "ARMSTUDIO_NAME": APP_NAME,
        }
        command = ["powershell", "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_SHORTCUT]
        done = subprocess.run(
            command, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace"
        )
        if done.returncode != 0:
            raise OSError(done.stderr.strip() or "PowerShell failed")
        return Path(done.stdout.strip())

    desktop = _desktop()
    if sys.platform == "darwin":
        path = desktop / f"{APP_NAME}.command"
        text = f"#!/bin/sh\nexec {shlex.quote(exe)} --window\n"
    else:
        path = desktop / "armstudio.desktop"
        text = (
            "[Desktop Entry]\nType=Application\nTerminal=true\n"
            f'Name={APP_NAME}\nExec="{exe}" --window\nIcon={UI_DIST / "icon-512.png"}\n'
        )
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)
    return path


def _desktop() -> Path:
    if tool := shutil.which("xdg-user-dir"):
        found = subprocess.run([tool, "DESKTOP"], capture_output=True, text=True).stdout.strip()
        if found and Path(found).is_dir():
            return Path(found)
    desktop = Path.home() / "Desktop"
    if not desktop.is_dir():
        raise OSError(f"找不到桌面資料夾 {desktop}")
    return desktop
