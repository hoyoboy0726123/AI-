import json

import pytest

from arm_studio import detect
from arm_studio.arms import MOTORS, REST_POSE
from arm_studio.detect import Board, identify
from arm_studio.motions import MotionStore, build


def samples(pan):
    return [(i * 0.02, {**REST_POSE, "shoulder_pan": p}) for i, p in enumerate(pan)]


def test_trims_the_pauses_but_keeps_the_motion():
    m = build("a", "leader", samples([0] * 100 + list(range(50)) + [49] * 100))
    assert 1.0 <= m.duration <= 1.6
    assert m.at(0)["shoulder_pan"] == 0 and m.at(99)["shoulder_pan"] == 49


def test_interpolates():
    m = build("a", "leader", samples(range(0, 100, 10)))
    assert m.at(0.03)["shoulder_pan"] == pytest.approx(15)


def test_store_round_trip_and_bad_files(tmp_path):
    store = MotionStore(tmp_path)
    m = build(store.next_name(), "hand", samples(range(20)))
    store.save(m)
    assert store.get(m.id) == m and store.next_name() == "動作 2"
    (tmp_path / "000000000000.json").write_text("{broken")
    bad = {**json.loads((tmp_path / f"{m.id}.json").read_text()), "id": "1" * 12}
    bad["frames"][0][0] = 5000
    (tmp_path / f"{'1' * 12}.json").write_text(json.dumps(bad))
    assert [x.id for x in store.list()] == [m.id]
    for wrong in ("../secret", "1" * 12):
        with pytest.raises(KeyError):
            store.get(wrong)
    store.rename(m.id, "開門")
    assert store.list()[0].name == "開門"
    store.delete(m.id)
    assert store.list() == []


ALL = list(range(1, 7))


def test_voltage_decides_the_role():
    f = identify([Board("A", "a", ALL, 5.1), Board("B", "b", ALL, 12.2)], {})
    assert f.boards["follower"].port == "B" and f.boards["leader"].port == "A"
    assert not f.guessed and not f.danger and not f.problems


def test_two_arms_on_12v_is_dangerous():
    f = identify([Board("A", "a", ALL, 12.0), Board("B", "b", ALL, 12.2)], {})
    assert "12V" in f.danger and not f.boards


def test_known_leader_on_12v_is_dangerous():
    assert identify([Board("A", "a", ALL, 12.0)], {"a": "leader"}).danger


def test_two_low_voltage_arms_are_a_guess_unless_remembered():
    boards = [Board("A", "a", ALL, 5.0), Board("B", "b", ALL, 5.0)]
    assert identify(boards, {}).guessed
    f = identify(boards, {"a": "follower", "b": "leader"})
    assert f.boards["follower"].port == "A" and not f.guessed


def test_explains_missing_motor_and_missing_power():
    f = identify([Board("A", "a", [1, 2, 3, 5, 6], 12.0)], {})
    assert "4 號（手腕上下）" in f.problems[0] and not f.boards
    assert "電源" in identify([Board("A", "a")], {}).problems[0]
    assert "USB" in identify([], {}).problems[0]
    assert "別的程式" in identify([Board("A", "a", busy=True)], {}).problems[0]


def test_find_arms_probes_every_port(monkeypatch, tmp_path):
    monkeypatch.setattr(detect, "SETTINGS_PATH", tmp_path / "s.json")
    f = detect.find_arms(
        lambda: [("A", "a"), ("B", "b")], lambda p, s: Board(p, s, ALL, 12.0 if p == "A" else 5.0)
    )
    detect.save_roles(f.boards)
    assert detect.load_roles() == {"a": "follower", "b": "leader"}
    assert len(MOTORS) == 6
