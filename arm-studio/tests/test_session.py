import pytest

from arm_studio.arms import MOTORS, REST_POSE, VirtualArm
from arm_studio.motions import build
from arm_studio.session import APPROACH_SPEED, HZ, Refused


def follower(s):
    return s.arms["follower"]


def motion(s, to=60.0, seconds=2.0):
    n = int(seconds * HZ)
    samples = [
        (i / HZ, {**REST_POSE, "shoulder_pan": to * i / n, "shoulder_lift": 0.0, "elbow_flex": 0.0})
        for i in range(n + 1)
    ]
    m = build("測試", "leader", samples)
    s.store.save(m)
    return m


def test_connecting_never_powers_the_arm(studio):
    assert studio.mode == "idle"
    assert not follower(studio).torque


def test_hand_recording_is_limp_then_holds_and_saves(studio):
    studio.start_hand_recording()
    assert not follower(studio).torque
    angle = iter(range(1000))
    studio.run(1.0, lambda: follower(studio).place({"shoulder_pan": next(angle)}))
    saved = studio.finish_recording()
    assert follower(studio).torque and studio.mode == "holding"
    assert follower(studio).goal["shoulder_pan"] == pytest.approx(50, abs=2)
    assert saved.source == "hand" and [m.id for m in studio.store.list()] == [saved.id]


def test_recording_without_moving_is_not_saved(studio):
    studio.start_hand_recording()
    studio.run(1.0)
    with pytest.raises(Refused, match="沒有動到"):
        studio.finish_recording()
    assert studio.store.list() == []


def test_teleop_catches_up_slowly_then_follows(studio):
    studio.arms["leader"].pose = {**REST_POSE, "shoulder_pan": 80.0}
    studio.start_teleop()
    start = follower(studio).pose["shoulder_pan"]
    studio.run(0.5)
    assert abs(follower(studio).pose["shoulder_pan"] - start) <= 21
    assert studio.phase == "syncing"
    studio.run(3)
    assert studio.phase == "following"
    assert follower(studio).pose["shoulder_pan"] == pytest.approx(80, abs=1)


def test_leader_recording_starts_after_sync(studio):
    lead = studio.arms["leader"]
    lead.pose["shoulder_pan"] = 40.0
    studio.start_teleop(record=True)
    studio.run(0.5)
    assert studio.snapshot()["recording"]["seconds"] == 0
    studio.run(2)

    def move():
        lead.pose["shoulder_pan"] += 0.5

    studio.run(1, move)
    saved = studio.finish_recording()
    assert saved.source == "leader"
    assert saved.at(0)["shoulder_pan"] == pytest.approx(40, abs=3)
    assert saved.at(99)["shoulder_pan"] == pytest.approx(65, abs=2)


def test_playback_approach_is_speed_limited_and_reaches_the_end(studio):
    m = motion(studio)
    studio.play(m, speed=1.0)
    last = dict(follower(studio).pose)
    fastest = 0.0

    def watch():
        nonlocal last, fastest
        now = dict(follower(studio).pose)
        if studio.phase == "approach":
            fastest = max(fastest, max(abs(now[k] - last[k]) * HZ for k in MOTORS))
        last = now

    studio.run(20, watch)
    assert 0 < fastest <= APPROACH_SPEED * 1.1
    assert studio.mode == "holding" and "做完了" in studio.notice["text"]
    assert follower(studio).pose["shoulder_pan"] == pytest.approx(60, abs=1)


def test_loops(studio):
    m = motion(studio, to=20, seconds=0.5)
    studio.play(m, speed=1.0, loops=3)
    seen = set()
    studio.run(30, lambda: seen.add(studio.snapshot().get("playing", {}).get("loop")))
    assert {1, 2, 3} <= seen and 4 not in seen and studio.mode == "holding"


def test_blocked_arm_stops_and_stops_pushing(studio):
    studio.play(motion(studio, to=100), speed=1.0)
    studio.run(5.5)
    follower(studio).blocked = True
    studio.run(5)
    assert studio.mode == "holding" and "擋住" in studio.notice["text"]
    assert follower(studio).goal == follower(studio).pose


def test_stop_freezes_in_place_with_torque(studio):
    studio.play(motion(studio), speed=1.0)
    studio.run(1.5)
    studio.stop()
    where = dict(follower(studio).pose)
    studio.run(1)
    assert studio.mode == "holding" and follower(studio).torque
    assert follower(studio).pose == pytest.approx(where, abs=0.5)


def test_closing_the_page_stops_the_arm(studio):
    studio.play(motion(studio, seconds=20), speed=0.5)
    studio.run(1)
    studio.viewers = 0
    studio.run(2)
    assert studio.mode == "playing"  # 重新整理頁面的短暫斷線不算
    studio.run(2)
    assert studio.mode == "holding" and "畫面關掉" in studio.notice["text"]


def test_unplugged_follower_while_moving_warns_to_cut_power(studio):
    studio.play(motion(studio), speed=1.0)
    studio.run(1)
    follower(studio).unplugged = True
    for _ in range(60):  # 真正的執行緒會接住例外再停下來
        try:
            studio.run(1 / HZ)
        except ConnectionError:
            studio._freeze("warn", "x")
    assert studio.mode == "off"
    assert studio.notice["level"] == "danger" and "電源" in studio.notice["text"]


def test_unplugged_leader_leaves_follower_holding(studio):
    studio.start_teleop()
    studio.run(1)
    studio.arms["leader"].unplugged = True
    studio.run(1)
    assert studio.mode == "holding" and follower(studio).torque and "leader" not in studio.arms


def test_hot_motor_stops_motion(studio):
    studio.play(motion(studio, seconds=20), speed=0.5)
    follower(studio).temperature = 72
    studio.run(2)
    assert studio.mode == "holding" and "太燙" in studio.notice["text"]


def test_busy_arm_refuses_other_actions(studio):
    studio.start_teleop()
    for action in (studio.relax, studio.start_hand_recording, lambda: studio.play(motion(studio))):
        with pytest.raises(Refused):
            action()


def test_jog_moves_slowly(studio):
    studio.jog({"shoulder_pan": 90})
    studio.run(1)
    assert 30 < follower(studio).pose["shoulder_pan"] <= 41
    studio.run(2)
    assert follower(studio).pose["shoulder_pan"] == pytest.approx(90, abs=1)


def test_calibration_needs_every_joint_then_completes(studio):
    arm = VirtualArm("follower", calibrated=False)
    studio.attach({"follower": arm}, virtual=True)
    with pytest.raises(Refused, match="校正"):
        studio.start_hand_recording()
    studio.start_calibration("follower")
    studio.run(3)
    with pytest.raises(Refused, match="推到兩端"):
        studio.finish_calibration()
    studio.run(10)
    assert min(studio.snapshot()["calibration"]["progress"].values()) == 1
    assert studio.finish_calibration() == "follower"
    assert arm.calibrated and studio.mode == "idle"


def test_encoder_wrap_cancels_calibration(studio, monkeypatch):
    studio.start_calibration("follower")
    studio.run(0.1)
    monkeypatch.setattr(follower(studio), "read_raw", lambda: dict.fromkeys(MOTORS, 4090))
    studio.run(0.1)
    assert studio.mode == "idle" and "正中間" in studio.notice["text"]
