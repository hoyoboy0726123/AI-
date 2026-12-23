"""更新程式：等手臂工作室結束後，下載、安裝新版本，再把它打開。

update.py 會把這個檔案和 launcher.py 複製到暫存資料夾，用環境外面的 Python 執行，
因為安裝時會換掉手臂工作室自己的環境。所以這裡只能用標準函式庫。
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

try:
    from . import launcher
except ImportError:
    import launcher


class Failed(Exception):
    """更新沒有成功，原因直接給使用者看。"""


def _run(command: list[str], env: dict[str, str], log) -> tuple[int, str]:
    """執行並把輸出同時顯示在視窗和存進紀錄檔。回傳結束碼和最後一行。"""
    print("\n> " + subprocess.list2cmdline(command), file=log, flush=True)
    pipe, last = subprocess.PIPE, ""
    with subprocess.Popen(
        command, env=env, stdin=subprocess.DEVNULL, stdout=pipe, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    ) as process:  # fmt: skip
        for line in process.stdout:
            print("  " + line.rstrip(), flush=True)
            print(line.rstrip(), file=log, flush=True)
            last = line.strip() or last
    return process.returncode, last[:200]


def _version_in(source: str) -> tuple[int, ...]:
    text = (Path(source) / "arm_studio/release.json").read_text(encoding="utf-8")
    return max(tuple(int(n) for n in re.findall(r"\d+", r["version"])) for r in json.loads(text))


def update(plan: dict, status: dict, wait: float = 5) -> None:
    env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME")}
    env["PATH"] = os.pathsep.join([*plan["path"], env.get("PATH", "")])
    env["GIT_TERMINAL_PROMPT"] = "0"
    with open(plan["log"], "w", encoding="utf-8") as log:
        status["updating"] = "正在下載新版本…"
        print(status["updating"], flush=True)
        code, last = _run(plan["pull"], env, log)
        if code != 0:
            raise Failed(f"下載沒有成功。請檢查網路；如果改過 AI- 資料夾裡的檔案，請先復原。（{last}）")
        wanted = tuple(int(n) for n in plan["to"].split("."))
        if _version_in(plan["source"]) < wanted:
            raise Failed("下載的資料夾裡不是最新版，它可能切到別的分支了。請照手冊 S-01 重新下載。")

        status["updating"] = "正在安裝，可能要幾分鐘…"
        print(status["updating"], flush=True)
        for attempt in (1, 2):
            code, last = _run(plan["install"], env, log)
            if code == 0:
                return
            if attempt == 1:
                time.sleep(wait)  # Windows 上舊程式的檔案可能還沒完全放開
        raise Failed(f"安裝沒有成功。（{last}）")


def _hold_port(plan: dict, status: dict, seconds: float = 60):
    """舊的程式完全結束以後才拿得到連接埠。"""
    end = time.monotonic() + seconds
    while True:
        try:
            return launcher.starting_page(plan["host"], plan["port"], status)
        except OSError:
            if time.monotonic() > end:
                raise
            time.sleep(0.3)


def main(plan_file: str) -> None:
    plan = json.loads(Path(plan_file).read_text(encoding="utf-8"))
    status = {"starting": True, "updating": "正在準備更新…"}
    result = {"ok": True, "text": f"已經更新到 {plan['to']} 版。"}
    print(f"手臂工作室正在從 {plan['from']} 更新到 {plan['to']}，請不要關掉這個視窗。", flush=True)
    try:
        with _hold_port(plan, status):
            update(plan, status)
    except (Failed, OSError, ValueError) as error:
        result = {"ok": False, "text": f"更新沒有成功，現在還是 {plan['from']} 版。{error}"}
    print("\n" + result["text"], flush=True)
    try:
        Path(plan["result"]).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    except OSError as error:
        print(error, flush=True)

    app = [*plan["app"], "--no-open"]
    if os.name != "nt":
        os.execv(app[0], app)
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # 按 Ctrl+C 時由手臂工作室自己收尾
    if subprocess.call(app) != 0:
        input("手臂工作室沒有打開。請照手冊 S-01 重新安裝，再按 Enter 關閉。")


if __name__ == "__main__":
    main(sys.argv[1])
