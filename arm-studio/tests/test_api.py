import time

import pytest
from fastapi.testclient import TestClient

from arm_studio import detect, server


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(server.store, "folder", tmp_path)
    monkeypatch.setattr(detect, "SETTINGS_PATH", tmp_path / "settings.json")
    with TestClient(server.app) as client:
        yield client
    server.session.detach()


def wait(web, check, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        s = web.get("/studio-api/state").json()
        if check(s):
            return s
        time.sleep(0.05)
    raise AssertionError(s)


def test_whole_flow_with_the_virtual_arm(web):
    with web.websocket_connect("/studio-api/live") as live:
        assert live.receive_json()["mode"] == "off"
        assert web.post("/studio-api/connect", json={"virtual": True}).json()["mode"] == "idle"
        web.post("/studio-api/record/start", json={"source": "hand"})
        for pan in range(0, 40, 4):
            web.post("/studio-api/virtual/place", json={"pose": {"shoulder_pan": pan}})
            time.sleep(0.04)
        motion = web.post("/studio-api/record/finish", json={}).json()["motion"]
        assert motion["name"] == "動作 1"
        detail = web.get(f"/studio-api/motions/{motion['id']}").json()
        assert len(detail["frames"]) == len(detail["times"])
        web.post(f"/studio-api/motions/{motion['id']}/play", json={"speed": 1.5})
        wait(web, lambda s: s["mode"] == "playing")
        s = wait(web, lambda s: s["mode"] == "holding")
        assert s["pose"]["follower"]["shoulder_pan"] == pytest.approx(36, abs=2)
        assert (
            web.patch(f"/studio-api/motions/{motion['id']}", json={"name": "開門"}).json()["name"] == "開門"
        )
        assert web.post("/studio-api/disconnect").status_code == 409  # 還在出力
        web.post("/studio-api/relax")
        assert web.post("/studio-api/disconnect").json()["mode"] == "off"
        assert web.delete(f"/studio-api/motions/{motion['id']}").status_code == 200
        assert web.get("/studio-api/motions").json() == []


def test_other_websites_cannot_move_the_arm(web):
    evil = {"origin": "https://evil.example"}
    assert web.post("/studio-api/connect", json={"virtual": True}, headers=evil).status_code == 403
    ours = {"origin": "http://testserver"}
    assert web.post("/studio-api/connect", json={"virtual": True}, headers=ours).status_code == 200


def test_nothing_plugged_in_is_explained(web, monkeypatch):
    monkeypatch.setattr(detect, "usb_ports", list)
    monkeypatch.setattr(detect.find_arms, "__defaults__", (list, detect.probe))
    s = web.post("/studio-api/connect", json={}).json()
    assert s["mode"] == "off" and "USB" in s["problems"][0]


def test_lelab_is_still_there(web):
    assert web.get("/health").status_code == 200
    assert web.get("/robots").status_code == 200


def test_lelab_waits_until_a_real_arm_is_relaxed(web):
    web.post("/studio-api/connect", json={"virtual": True})
    server.session.virtual = False  # 假裝是真的手臂
    server.session.jog({"shoulder_pan": 5})
    r = web.post("/start-replay", json={"dataset_repo_id": "a/b", "episode_index": 0})
    assert "放鬆" in r.json()["message"] and server.session.mode != "off"
    web.post("/studio-api/stop")
    web.post("/studio-api/relax")
    web.post("/start-replay", json={"dataset_repo_id": "a/b", "episode_index": 0})
    assert server.session.mode == "off"


def test_3d_model_is_served(web):
    assert b"<robot" in web.get("/studio-model/urdf/so101_new_calib.urdf").content


def test_one_stop_button_also_stops_lelab(web, monkeypatch):
    from lelab import rollout

    called = []
    monkeypatch.setattr(rollout, "inference_active", True)
    monkeypatch.setattr(rollout, "handle_stop_inference", lambda: called.append(1))
    assert web.get("/studio-api/state").json()["lelab"] == "讓 AI 操作"
    web.post("/studio-api/stop")
    assert called == [1]
