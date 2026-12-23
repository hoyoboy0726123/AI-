"""有新版本的提醒，以及更新：什麼時候不准更新、下載失敗、安裝失敗。"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from arm_studio import __version__, interlock, server, update, updater

NEWER = [{"version": "9.10.0", "notes": ["更好用"]}, {"version": "9.9.0", "notes": ["更快"]}]
OLD = {"version": __version__, "notes": ["現在這版"]}


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setattr(update, "_download", lambda: [*NEWER, OLD])
    monkeypatch.setattr(update, "make_plan", lambda target: {"to": target})
    with TestClient(server.app) as client:
        yield client
    server.session.detach()


def test_release_notes_match_the_version():
    releases = json.loads((Path(update.__file__).parent / "release.json").read_text(encoding="utf-8"))
    assert releases[0]["version"] == __version__
    versions = [update.parse(r["version"]) for r in releases]
    assert versions == sorted(set(versions), reverse=True)


def test_shows_every_note_since_the_installed_version(web):
    s = web.get("/studio-api/update").json()
    assert s["latest"] == "9.10.0" and s["notes"] == ["更好用", "更快"] and s["manual"] is None


def test_quiet_when_offline_and_remembers_for_a_while(monkeypatch):
    calls = []
    monkeypatch.setattr(update, "_download", lambda: calls.append(1) or 1 / 0)
    assert update.check()["latest"] is None
    assert update.check()["reached"] and len(calls) == 1
    assert update.check(force=True)["reached"] is False and len(calls) == 2


def test_never_updates_while_the_arm_or_training_is_busy(web, monkeypatch):
    started = []
    monkeypatch.setattr(update, "start", lambda: started.append(1))

    def refused(word):
        r = web.post("/studio-api/update/start", json={})
        assert r.status_code == 409 and word in r.json()["detail"], r.text

    with web.websocket_connect("/studio-api/live"):
        web.post("/studio-api/connect", json={"virtual": True})
        web.post("/studio-api/jog", json={"pose": {}})
        refused("放鬆")
        web.post("/studio-api/stop", json={})
        refused("放鬆")
        web.post("/studio-api/relax", json={})
        web.post("/studio-api/calibrate/start", json={"role": "follower"})
        refused("取消")
        web.post("/studio-api/stop", json={})
        monkeypatch.setattr("arm_studio.api.lelab_busy", lambda: "錄 AI 資料")
        refused("錄 AI 資料")
        monkeypatch.setattr("arm_studio.api.lelab_busy", lambda: None)
        monkeypatch.setattr("arm_studio.api.training_here", lambda: True)
        refused("訓練")
        monkeypatch.setattr("arm_studio.api.training_here", lambda: False)
        assert not started
        assert web.post("/studio-api/update/start", json={}).status_code == 200 and started


def test_other_websites_cannot_start_an_update(web):
    r = web.post("/studio-api/update/start", json={}, headers={"origin": "https://evil.example"})
    assert r.status_code == 403


def test_local_training_is_noticed(monkeypatch):
    from types import SimpleNamespace as Job

    from lelab.jobs import job_registry

    jobs = [Job(state="running", runner="hf_cloud"), Job(state="done", runner="local")]
    monkeypatch.setattr(job_registry, "list", lambda limit: jobs)
    assert not interlock.training_here()
    jobs.append(Job(state="running", runner="local"))
    assert interlock.training_here()


def test_explains_when_it_was_installed_another_way(monkeypatch):
    monkeypatch.setattr(update, "_download", lambda: NEWER)
    assert "手冊" in update.check()["manual"]


def test_keeps_the_kind_of_pytorch_that_is_installed(monkeypatch):
    for installed, backend in (("2.9.0+cu128", "cu128"), ("2.9.0+cpu", "auto"), ("2.9.0", "auto")):
        monkeypatch.setattr(update, "version", lambda _, v=installed: v)
        assert update._torch_backend() == backend


def test_remembers_where_git_is(monkeypatch, tmp_path):
    # 手冊的 git 在 conda 環境裡，從桌面圖示啟動時 PATH 找不到
    git = tmp_path / "git"
    git.write_text("")
    monkeypatch.setattr(update.shutil, "which", lambda name: str(git) if name == "git" else None)
    update.remember_tools()
    monkeypatch.setattr(update.shutil, "which", lambda name: None)
    assert update._tool("git") == str(git)


# ---- 真的 git，假的 uv ----


def git(folder, *args):
    who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", *who, "-C", str(folder), *args], check=True, capture_output=True)


@pytest.fixture
def clone(tmp_path):
    """GitHub（origin）上已經有 9.9.0，電腦裡（mine）還是 1.0.0。"""
    origin, mine = tmp_path / "origin", tmp_path / "AI-"
    release = origin / "arm-studio/arm_studio/release.json"
    release.parent.mkdir(parents=True)
    release.write_text('[{"version": "1.0.0", "notes": []}]')
    git(origin, "init", "-q")
    git(origin, "add", ".")
    git(origin, "commit", "-qm", "1")
    subprocess.run(["git", "clone", "-q", str(origin), str(mine)], check=True)
    release.write_text('[{"version": "9.9.0", "notes": []}]')
    git(origin, "commit", "-qam", "2")
    return mine


def plan(clone, tmp_path, install="print('installed')", to="9.9.0"):
    return {
        "from": "1.0.0",
        "to": to,
        "source": str(clone / "arm-studio"),
        "pull": ["git", "-C", str(clone), "pull", "--ff-only"],
        "install": [sys.executable, "-c", install],
        "path": [],
        "log": str(tmp_path / "update.log"),
    }


def test_update_downloads_then_installs(clone, tmp_path):
    status = {}
    updater.update(plan(clone, tmp_path), status)
    assert "9.9.0" in (clone / "arm-studio/arm_studio/release.json").read_text()
    assert "安裝" in status["updating"]
    assert "installed" in (tmp_path / "update.log").read_text(encoding="utf-8")


def test_own_changes_are_never_overwritten(clone, tmp_path):
    mine = clone / "arm-studio/arm_studio/release.json"
    mine.write_text("我改過")
    with pytest.raises(updater.Failed, match="復原"):
        updater.update(plan(clone, tmp_path), {})
    assert mine.read_text() == "我改過"


def test_wrong_branch_and_failed_install_are_explained(clone, tmp_path):
    with pytest.raises(updater.Failed, match="分支"):
        updater.update(plan(clone, tmp_path, to="99.0.0"), {})
    with pytest.raises(updater.Failed, match="硬碟滿了"):
        updater.update(plan(clone, tmp_path, "import sys; sys.exit('硬碟滿了')"), {}, wait=0)


@pytest.mark.skipif(os.name == "nt", reason="replaces the process, which Windows does differently")
@pytest.mark.parametrize("works", [True, False])
def test_reopens_the_app_and_reports_the_result(clone, tmp_path, monkeypatch, works):
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    p = plan(clone, tmp_path) | {"host": "127.0.0.1", "port": port, "app": ["/x/armstudio"]}
    p["result"] = str(tmp_path / "result.json")
    if not works:
        p["pull"] = [sys.executable, "-c", "import sys; sys.exit('no network')"]
    (tmp_path / "plan.json").write_text(json.dumps(p))
    ran = []
    monkeypatch.setattr(updater.os, "execv", lambda exe, argv: ran.append(argv) or sys.exit(0))
    with pytest.raises(SystemExit):
        updater.main(str(tmp_path / "plan.json"))
    assert ran == [["/x/armstudio", "--no-open"]]  # 不管有沒有成功，都要把手臂工作室打開
    result = json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))
    assert result["ok"] is works and ("9.9.0" if works else "還是 1.0.0") in result["text"]
