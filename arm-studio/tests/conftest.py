import pytest

from arm_studio import arms
from arm_studio.arms import VirtualArm
from arm_studio.motions import MotionStore
from arm_studio.session import HZ, Session


class Clock:
    def __init__(self):
        self.now = 100.0

    def monotonic(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(arms.time, "monotonic", c.monotonic)
    return c


@pytest.fixture
def studio(clock, tmp_path):
    """連上兩支虛擬手臂、有人在看畫面的 Session；studio.run(秒) 會讓時間前進。"""
    session = Session(MotionStore(tmp_path / "motions"), clock.monotonic)
    session.viewers = 1
    session.attach({"follower": VirtualArm("follower"), "leader": VirtualArm("leader")}, virtual=True)

    def run(seconds, each=None):
        for _ in range(round(seconds * HZ)):
            clock.now += 1 / HZ
            session.tick()
            if each:
                each()

    session.run = run
    run(0.1)
    return session
