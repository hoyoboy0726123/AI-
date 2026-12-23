"""整段走一遍：連線、認出兩支手臂、校正、用主控臂教、播放。走真的 LeRobot 驅動和 HTTP。"""

import json
import sys
import time

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo terminal")
if sys.platform != "win32":
    from fake_servos import FakeServos

from arm_studio import arms, detect, server  # noqa: E402


@pytest.fixture
def rig(tmp_path, monkeypatch):
    from lelab.utils import config
    from lerobot.robots import robot
    from lerobot.teleoperators import teleoperator

    follower, leader = FakeServos(volts=12.0), FakeServos(volts=5.0)
    for module in (robot, teleoperator):
        monkeypatch.setattr(module, "HF_LEROBOT_CALIBRATION", tmp_path / "cal")
    monkeypatch.setattr(config, "FOLLOWER_CONFIG_PATH", str(tmp_path / "cal/robots/so_follower"))
    monkeypatch.setattr(config, "LEADER_CONFIG_PATH", str(tmp_path / "cal/teleoperators/so_leader"))
    monkeypatch.setattr(config, "ROBOTS_PATH", str(tmp_path / "robots"))
    monkeypatch.setattr(detect, "SETTINGS_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(server.store, "folder", tmp_path / "motions")
    monkeypatch.setattr(
        detect.find_arms,
        "__defaults__",
        (lambda: [(leader.port, "LEAD"), (follower.port, "FOLL")], detect.probe),
    )
    with TestClient(server.app) as web:
        yield web, follower, leader, tmp_path
    server.session.detach()
    follower.close()
    leader.close()


def test_from_plugging_in_to_playing_back(rig):
    web, follower, leader, folder = rig

    def post(path, body=None):
        r = web.post(f"/studio-api{path}", json=body or {})
        assert r.status_code == 200, r.text
        return r.json()

    def until(check, seconds=15):
        end = time.time() + seconds
        while time.time() < end:
            s = web.get("/studio-api/state").json()
            if check(s):
                return s
            time.sleep(0.02)
        raise AssertionError(s)

    with web.websocket_connect("/studio-api/live"):
        s = post("/connect")
        assert s["boards"]["follower"]["port"] == follower.port
        assert s["boards"]["leader"]["port"] == leader.port
        assert s["arms"] == {"follower": {"calibrated": False}, "leader": {"calibrated": False}}
        assert follower.torque() == [0] * 6

        for role, servos in (("follower", follower), ("leader", leader)):
            servos.actual = dict.fromkeys(servos.actual, 1500)
            post("/calibrate/start", {"role": role})
            for side in (1, 0, -1, 0):
                for motor, name in enumerate(arms.MOTORS, 1):
                    servos.actual[motor] = 1500 + side * int(arms.FULL_SPAN[name] / 2)
                time.sleep(0.15)
            until(lambda s: min(s["calibration"]["progress"].values()) == 1)
            post("/calibrate/finish")
        assert follower.torque() == leader.torque() == [0] * 6

        # LeLab 也認得：連接埠和校正檔都自動填好了
        record = json.loads((folder / "robots/so101.json").read_text())
        assert record["follower_port"] == follower.port
        assert record["leader_config"] == "my_awesome_leader_arm.json"

        leader.actual[1] = 1500 + 300
        post("/record/start", {"source": "leader"})
        until(lambda s: s["phase"] == "recording")
        assert abs(follower.actual[1] - 1800) < 40
        for step in range(40):
            leader.actual[1] = 1800 - step * 10
            time.sleep(0.02)
        time.sleep(0.2)
        motion = post("/record/finish")["motion"]
        assert follower.torque() == [1] * 6 and leader.torque() == [0] * 6

        post(f"/motions/{motion['id']}/play", {"speed": 1.5})
        until(lambda s: s["mode"] == "playing")
        s = until(lambda s: s["mode"] == "holding")
        assert "做完了" in s["notice"]["text"]
        assert abs(follower.actual[1] - 1410) < 40
        post("/relax")
        assert follower.torque() == [0] * 6

        # 重新連線會直接用剛剛的校正
        assert all(a["calibrated"] for a in post("/connect")["arms"].values())
        # 執行臂和主控臂對調會被擋下：12V 那支不能當主控臂
        r = web.post("/studio-api/connect", json={"swap": True})
        assert r.status_code == 409 and "12V" in r.json()["detail"]


def test_control_loop_keeps_up_with_two_arms(rig):
    web, follower, _, _ = rig
    web.post("/studio-api/connect", json={})
    time.sleep(0.2)
    reads = []
    original = server.session.tick
    server.session.tick = lambda: (reads.append(time.perf_counter()), original())
    time.sleep(1.0)
    server.session.tick = original
    assert len(reads) > 35
