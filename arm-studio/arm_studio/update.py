"""檢查 GitHub 上有沒有新版本，並準備更新。真正的更新在 updater.py，等這個程式結束後才做。"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from collections.abc import Callable
from importlib.metadata import PackageNotFoundError, distribution, version
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from . import __version__, launcher
from .log import logger

# 發布新版本：改 __init__.py 的版本號和 release.json，推到這個分支，大家就會看到提醒。
RELEASE_URL = (
    "https://raw.githubusercontent.com/hoyoboy0726123/AI-/"
    "refs/heads/claude/project-review-sos0lj/arm-studio/arm_studio/release.json"
)
HOME = Path("~/.cache/huggingface/lerobot/arm_studio").expanduser()
KEEP_S = 6 * 3600
RETRY_S = 600

# 由 cli.py 填入：安全結束這個程式，再執行更新。沒有填（例如開發時）就不能自動更新。
restart_into: Callable[[list[str]], None] | None = None
# 已經按下更新，正在等程式結束
pending = False

_lock = threading.Lock()
_releases: list[dict] = []
_next_check = 0.0


class CannotUpdate(Exception):
    """不能自動更新，原因直接給使用者看。"""


def parse(text: str) -> tuple[int, ...]:
    if not re.fullmatch(r"\d{1,4}(\.\d{1,4}){1,3}", text):
        raise ValueError(f"bad version {text!r}")
    return tuple(int(n) for n in text.split("."))


def _download() -> list[dict]:
    request = urllib.request.Request(RELEASE_URL, headers={"User-Agent": "arm-studio"})
    with urllib.request.urlopen(request, timeout=8) as response:
        data = json.loads(response.read(200_000))
    releases = [{"version": r["version"], "notes": [str(n)[:200] for n in r["notes"][:20]]} for r in data]
    return sorted(releases, key=lambda r: parse(r["version"]), reverse=True)


def check(force: bool = False) -> dict:
    global _releases, _next_check
    reached = True
    with _lock:
        if force or time.monotonic() >= _next_check:
            try:
                _releases = _download()
                _next_check = time.monotonic() + KEEP_S
            except Exception as error:  # 沒有網路也要能用手臂，所以不當成錯誤
                logger.info("update check failed: %s", error)
                _next_check = time.monotonic() + RETRY_S
                reached = False
        newer = [r for r in _releases if parse(r["version"]) > parse(__version__)]
    status = {
        "current": __version__,
        "latest": newer[0]["version"] if newer else None,
        "notes": [note for r in newer for note in r["notes"]],
        "reached": reached,
        "manual": None,
        "last": last_result(),
    }
    if newer:
        try:
            make_plan(newer[0]["version"])
        except CannotUpdate as reason:
            status["manual"] = str(reason)
    return status


def last_result() -> dict | None:
    """上一次更新的結果，看過就刪掉。"""
    try:
        return json.loads((HOME / "update_result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def forget_result() -> None:
    (HOME / "update_result.json").unlink(missing_ok=True)


# ---- 找到更新要用的東西 ----


def _source() -> Path:
    """當初是從哪個資料夾安裝的。"""
    try:
        about = json.loads(distribution("arm-studio").read_text("direct_url.json") or "{}")
    except (PackageNotFoundError, ValueError):
        about = {}
    url = urlsplit(about.get("url", ""))
    if not (Path(sys.prefix) / "uv-receipt.toml").is_file() or url.scheme != "file":
        raise CannotUpdate("這個版本不是照手冊的方法安裝的。")
    folder = Path(url2pathname(url.path))
    if not (folder / "pyproject.toml").is_file() or not (folder.parent / ".git").exists():
        raise CannotUpdate(f"找不到當初下載的資料夾 {folder.parent}，可能被移走或刪掉了。")
    return folder


def _known_places(name: str) -> list[Path]:
    home = Path.home()
    if os.name != "nt":
        return [home / ".local/bin" / name]
    if name == "uv":
        return [home / ".local/bin/uv.exe"]
    local = Path(os.environ.get("LOCALAPPDATA", home))
    places = [Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Git/cmd/git.exe"]
    places.append(local / "Programs/Git/cmd/git.exe")
    for conda in (home / "miniforge3", local / "miniforge3", home / "miniconda3"):
        places += [conda / "envs/lerobot/Library" / sub / "git.exe" for sub in ("cmd", "bin")]
    return places


def _saved_tools() -> dict[str, str]:
    try:
        return json.loads((HOME / "tools.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def remember_tools() -> None:
    """記住 git 在哪裡。手冊的 git 裝在 conda 環境裡，從桌面圖示啟動時會找不到。"""
    saved = _saved_tools()
    found = saved | {name: path for name in ("git", "uv") if (path := shutil.which(name))}
    if found != saved:
        try:
            HOME.mkdir(parents=True, exist_ok=True)
            (HOME / "tools.json").write_text(json.dumps(found, indent=2), encoding="utf-8")
        except OSError as error:
            logger.warning("could not save tool paths: %s", error)


def _tool(name: str) -> str:
    places = [shutil.which(name), _saved_tools().get(name), *_known_places(name)]
    found = next((str(p) for p in places if p and Path(p).is_file()), None)
    if not found:
        raise CannotUpdate(f"找不到 {name} 這個工具。")
    return found


def _torch_backend() -> str:
    """現在裝的是哪一種 PyTorch 就維持哪一種，不要把能用的 GPU 版換掉。"""
    try:
        match = re.search(r"\+(cu\d+)$", version("torch"))
    except PackageNotFoundError:
        match = None
    return match[1] if match else "auto"


def _outside_python() -> str:
    """更新時會換掉自己的環境，所以要用環境外面的 Python 來執行。"""
    base = getattr(sys, "_base_executable", None)
    if not base or not Path(base).is_file() or Path(sys.prefix) in Path(base).parents:
        raise CannotUpdate("找不到可以用來更新的 Python。")
    return base


def make_plan(target: str) -> dict:
    source, git, uv = _source(), _tool("git"), _tool("uv")
    _outside_python()
    if restart_into is None:
        raise CannotUpdate("要用 armstudio 指令或桌面圖示啟動，才能自動更新。")
    install = [uv, "tool", "install", "--force", "--reinstall-package", "arm-studio"]
    install += ["--reinstall-package", "lelab", "--torch-backend", _torch_backend()]
    install += ["--with-executables-from", "huggingface_hub", str(source)]
    return {
        "from": __version__,
        "to": target,
        "source": str(source),
        "pull": [git, "-C", str(source.parent), "pull", "--ff-only"],
        "install": install,
        "path": [str(Path(git).parent), str(Path(uv).parent)],
        "app": launcher.app_command(),
        "result": str(HOME / "update_result.json"),
        "log": str(HOME / "update.log"),
    }


def start(host: str = "127.0.0.1", port: int = 8000) -> None:
    """把更新程式複製到暫存資料夾，再請 cli.py 結束目前的程式並執行它。"""
    global pending
    status = check()
    if not status["latest"]:
        raise CannotUpdate("已經是最新版了。")
    plan = make_plan(status["latest"]) | {"host": host, "port": port}
    work = Path(tempfile.mkdtemp(prefix="armstudio-update-"))
    here = Path(__file__).parent
    for name in ("launcher.py", "updater.py"):
        shutil.copy(here / name, work / name)
    if (page := launcher.UI_DIST / "offline.html").is_file():
        (work / "ui_dist").mkdir()
        shutil.copy(page, work / "ui_dist" / page.name)
    (work / "plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
    HOME.mkdir(parents=True, exist_ok=True)
    forget_result()
    pending = True
    restart_into([_outside_python(), "-E", str(work / "updater.py"), str(work / "plan.json")])


def new_console(command: list[str]) -> None:
    """Windows：在新的黑色視窗執行。原本的視窗要關掉，程式檔案才換得掉。"""
    subprocess.Popen(command, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
