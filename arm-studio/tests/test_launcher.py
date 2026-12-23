"""桌面圖示、啟動中的畫面、重複啟動。"""

import http.server
import json
import os
import socket
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

import pytest

from arm_studio import cli, launcher

PUBLIC = Path(__file__).parent.parent / "ui/public"


@pytest.fixture
def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_starting_page_holds_the_port_then_gives_it_back(port):
    base = f"http://127.0.0.1:{port}"
    with launcher.starting_page("127.0.0.1", port):
        assert launcher.studio_running(base)
        with urllib.request.urlopen(f"{base}/studio/") as r:
            assert "正在啟動" in r.read().decode()
    assert not launcher.studio_running(base)
    with launcher.starting_page("127.0.0.1", port):  # 馬上可以再用同一個連接埠
        assert launcher.studio_running(base)


def test_opening_twice_shows_the_running_one(port, monkeypatch, capsys):
    opened = []
    monkeypatch.setattr(cli, "PORT", port)
    monkeypatch.setattr(launcher, "open_page", lambda url, window: opened.append((url, window)))
    monkeypatch.setattr(sys, "argv", ["armstudio", "--window"])
    with launcher.starting_page("127.0.0.1", port):
        cli.main()
    assert opened == [(f"http://127.0.0.1:{port}/studio/", True)]


def test_another_program_on_the_port_is_explained(port, monkeypatch):
    monkeypatch.setattr(cli, "PORT", port)
    monkeypatch.setattr(sys, "argv", ["armstudio"])
    other = http.server.HTTPServer(("127.0.0.1", port), http.server.BaseHTTPRequestHandler)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    try:
        with pytest.raises(SystemExit, match="armstudio --stop"):
            cli.main()
    finally:
        other.shutdown()
        other.server_close()


def test_errors_stay_on_screen_when_started_from_the_icon(monkeypatch, capsys):
    asked = []
    monkeypatch.setattr(cli, "_run", lambda **_: sys.exit("壞掉了"))
    monkeypatch.setattr("builtins.input", asked.append)
    monkeypatch.setattr(sys, "argv", ["armstudio", "--window"])
    with pytest.raises(SystemExit):
        cli.main()
    assert "壞掉了" in capsys.readouterr().out and asked


@pytest.mark.skipif(os.name == "nt", reason="uses the Linux and macOS formats")
@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_shortcut_starts_the_app(tmp_path, monkeypatch, platform):
    exe = tmp_path / "my bin/armstudio"
    exe.parent.mkdir()
    exe.write_text('#!/bin/sh\necho "$@"\n')
    exe.chmod(0o755)
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(launcher, "_desktop", lambda: tmp_path)
    monkeypatch.setattr(launcher.shutil, "which", lambda _: str(exe))
    path = launcher.make_shortcut()
    assert os.access(path, os.X_OK)
    if platform == "darwin":
        assert subprocess.run([path], capture_output=True, text=True).stdout.strip() == "--window"
    else:
        assert f'Exec="{exe}" --window' in path.read_text()


def test_windows_browser_is_not_our_child(monkeypatch):
    # 關閉程式時會結束所有子程序，瀏覽器如果是子程序，使用者的其他分頁會一起不見
    ran = []
    monkeypatch.setattr(launcher.os, "name", "nt")
    monkeypatch.setattr(launcher, "_browser", lambda: r"C:\Program Files (x86)\Edge\msedge.exe")
    monkeypatch.setattr(launcher.subprocess, "Popen", ran.append)
    launcher.open_page("http://127.0.0.1:8000/studio/", window=True)
    line = subprocess.list2cmdline(ran[0])
    assert line == (
        r'cmd /c start "" "C:\Program Files (x86)\Edge\msedge.exe" --app=http://127.0.0.1:8000/studio/'
    )


def test_installable_as_an_app():
    manifest = json.loads((PUBLIC / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["start_url"] == manifest["scope"] == "/studio/"
    assert all((PUBLIC / icon["src"]).is_file() for icon in manifest["icons"])
    assert (PUBLIC / "icon.ico").is_file()
