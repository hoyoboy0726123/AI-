"""用真的 LeRobot 驅動程式，對著假的 Feetech 馬達跑一遍。"""

import sys

import pytest

from arm_studio import arms, detect
from arm_studio.arms import MOTORS, RealArm
from arm_studio.motions import MotionStore
from arm_studio.session import Session

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo terminal")
if sys.platform != "win32":
    from fake_servos import GOAL, TORQUE, FakeServos


@pytest.fixture
def servos():
    s = FakeServos()
    yield s
    s.close()


@pytest.fixture
def arm(servos, tmp_path, monkeypatch):
    from lerobot.robots import robot

    monkeypatch.setattr(robot, "HF_LEROBOT_CALIBRATION", tmp_path)
    arm = RealArm("follower", servos.port, "test_arm")
    yield arm
    arm.close()


def sweep(servos, session):
    """假裝有人把每個關節推到兩端。"""
    servos.actual = dict.fromkeys(servos.actual, 1500)  # 先擺在正中間
    session.start_calibration("follower")
    for m, i in zip(MOTORS, range(1, 7), strict=True):
        half = int(arms.FULL_SPAN[m] / 2)
        for d in (half, 0, -half, 0):
            servos.actual[i] = (1500 + d) % 4096
            session.tick()


def test_probe_reads_ids_and_voltage_without_writing(servos):
    board = detect.probe(servos.port, "x")
    assert board.ids == [1, 2, 3, 4, 5, 6] and board.voltage == 12.0
    assert servos.log == []


def test_probe_finds_missing_motor():
    s = FakeServos(volts=5.0, ids=[1, 2, 3, 5, 6])
    board = detect.probe(s.port, "x")
    s.close()
    assert board.missing == [4] and board.voltage == 5.0


def test_probe_of_absent_port():
    assert detect.probe("/dev/does-not-exist", "x").busy


def test_connecting_never_turns_torque_on(arm, servos):
    assert not arm.calibrated
    assert not [w for w in servos.log if w[1] == TORQUE and w[2][0]]


def test_calibrate_save_reload_and_move(arm, servos, tmp_path):
    session = Session(MotionStore(tmp_path / "m"))
    session.viewers = 1
    session.attach({"follower": arm})
    sweep(servos, session)
    assert set(session.calibration_progress().values()) == {1.0}
    session.finish_calibration()
    assert arm.device.calibration_fpath.is_file()
    assert arm.read()["shoulder_pan"] == pytest.approx(0, abs=0.5)
    assert arm.telemetry()["gripper"] == {"voltage": 12.0, "temperature": 30.0}

    # 出力的順序：先寫目標（現在的位置），再開扭力，手臂不會跳
    servos.actual[1] = 1700
    servos.log.clear()
    before = dict(servos.actual)
    arm.set_torque(True)
    first_on = next(i for i, w in enumerate(servos.log) if w[1] == TORQUE and w[2][0])
    goals = [i for i, w in enumerate(servos.log) if w[1] == GOAL]
    assert len(goals) == 6 and max(goals) < first_on
    assert all(abs(servos.actual[i] - before[i]) <= 1 for i in before)

    sent = arm.write({**arm.read(), "shoulder_pan": 30.0})
    assert sent["shoulder_pan"] == 30.0
    assert arm.read()["shoulder_pan"] == pytest.approx(30, abs=0.3)
    assert arm.write({"shoulder_pan": 500.0})["shoulder_pan"] < 115  # 超出校正範圍會被切掉

    session.detach()
    assert servos.torque() == [0] * 6

    again = RealArm("follower", servos.port, "test_arm")
    assert again.calibrated
    assert again.read()["elbow_flex"] == pytest.approx(0, abs=0.5)
    session.attach({"follower": again})
    sweep(servos, session)
    session.finish_calibration()
    assert again.device.calibration_fpath.with_suffix(".json.bak").is_file()
    session.detach()


def test_cancelled_calibration_keeps_the_old_one(arm, servos, tmp_path):
    session = Session(MotionStore(tmp_path / "m"))
    session.attach({"follower": arm})
    sweep(servos, session)
    session.finish_calibration()
    servos.actual[1] = 1700
    want = arm.read()["shoulder_pan"]
    session.start_calibration("follower")
    session.cancel_calibration()
    assert arm.read()["shoulder_pan"] == pytest.approx(want, abs=0.1)
