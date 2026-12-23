"""動作檔：錄下來的關節軌跡，一個動作一個 JSON 檔。"""

from __future__ import annotations

import json
import math
import os
import re
import time
import uuid
from bisect import bisect_right
from dataclasses import asdict, dataclass
from pathlib import Path

from .arms import LIMITS, MOTORS, Pose

MOTIONS_PATH = Path("~/.cache/huggingface/lerobot/arm_studio/motions").expanduser()
_ID = re.compile(r"^[0-9a-f]{12}$")
STILL = 0.8  # 小於這個變化量（度）就當作沒動
PAD_S = 0.2  # 剪掉頭尾停頓時，前後各留這麼久


@dataclass
class Motion:
    id: str
    name: str
    created: float
    source: str  # "hand"（用手教）或 "leader"（用主控臂教）
    times: list[float]
    frames: list[list[float]]  # 每一格是 MOTORS 順序的六個值

    @property
    def duration(self) -> float:
        return self.times[-1]

    def at(self, t: float) -> Pose:
        """第 t 秒的姿勢（兩格之間線性內插）。"""
        if t <= 0:
            values = self.frames[0]
        elif t >= self.duration:
            values = self.frames[-1]
        else:
            i = bisect_right(self.times, t)
            t0, t1 = self.times[i - 1], self.times[i]
            u = (t - t0) / (t1 - t0) if t1 > t0 else 0.0
            values = [a + (b - a) * u for a, b in zip(self.frames[i - 1], self.frames[i], strict=True)]
        return dict(zip(MOTORS, values, strict=True))

    def summary(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "created": self.created,
            "source": self.source,
            "duration": round(self.duration, 2),
        }


def build(name: str, source: str, samples: list[tuple[float, Pose]]) -> Motion:
    """把錄到的樣本整理成動作：剪掉頭尾的停頓，用手教的再稍微磨平手抖。"""
    if len(samples) < 2:
        raise ValueError("錄到的時間太短，請再錄一次。")
    times = [t for t, _ in samples]
    frames = [[pose[m] for m in MOTORS] for _, pose in samples]

    def moved(a: list[float], b: list[float]) -> bool:
        return any(abs(x - y) > STILL for x, y in zip(a, b, strict=True))

    first = next((i for i, f in enumerate(frames) if moved(f, frames[0])), None)
    if first is None:
        raise ValueError("手臂沒有動到，請再錄一次，錄的時候移動手臂。")
    last = next(i for i in range(len(frames) - 1, -1, -1) if moved(frames[i], frames[-1]))
    start_t, end_t = times[first] - PAD_S, times[last] + PAD_S
    keep = [i for i, t in enumerate(times) if start_t <= t <= end_t]
    times = [times[i] for i in keep]
    frames = [frames[i] for i in keep]
    if len(frames) < 2:
        raise ValueError("動作太短，請再錄一次。")

    if source == "hand":
        frames = _smooth(frames)
    t0 = times[0]
    return Motion(
        id=uuid.uuid4().hex[:12],
        name=name,
        created=time.time(),
        source=source,
        times=[round(t - t0, 4) for t in times],
        frames=[[round(v, 3) for v in f] for f in frames],
    )


def _smooth(frames: list[list[float]], radius: int = 3) -> list[list[float]]:
    out = []
    for i in range(len(frames)):
        r = min(radius, i, len(frames) - 1 - i)  # 頭尾不動，起點和終點才準
        window = frames[i - r : i + r + 1]
        out.append([sum(column) / len(window) for column in zip(*window, strict=True)])
    return out


def _valid(motion: Motion) -> bool:
    return (
        len(motion.times) == len(motion.frames) >= 2
        and all(b >= a for a, b in zip(motion.times, motion.times[1:], strict=False))
        and motion.times[-1] > 0
        and all(
            len(f) == len(MOTORS)
            and all(
                math.isfinite(v) and LIMITS[m][0] - 30 <= v <= LIMITS[m][1] + 30
                for m, v in zip(MOTORS, f, strict=True)
            )
            for f in motion.frames
        )
    )


class MotionStore:
    def __init__(self, folder: Path = MOTIONS_PATH):
        self.folder = Path(folder)

    def _path(self, motion_id: str) -> Path:
        if not _ID.match(motion_id):
            raise KeyError(motion_id)
        return self.folder / f"{motion_id}.json"

    def save(self, motion: Motion) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self._path(motion.id)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(motion), ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    def get(self, motion_id: str) -> Motion:
        try:
            motion = Motion(**json.loads(self._path(motion_id).read_text(encoding="utf-8")))
        except (FileNotFoundError, TypeError, ValueError) as e:
            raise KeyError(motion_id) from e
        if not _valid(motion):
            raise KeyError(motion_id)
        return motion

    def list(self) -> list[Motion]:
        out = []
        for path in self.folder.glob("*.json"):
            try:
                out.append(self.get(path.stem))
            except KeyError:
                continue  # 壞掉的檔案不顯示，也不刪
        return sorted(out, key=lambda m: m.created, reverse=True)

    def rename(self, motion_id: str, name: str) -> Motion:
        motion = self.get(motion_id)
        motion.name = name
        self.save(motion)
        return motion

    def delete(self, motion_id: str) -> None:
        try:
            self._path(motion_id).unlink()
        except FileNotFoundError as e:
            raise KeyError(motion_id) from e

    def next_name(self) -> str:
        used = {m.name for m in self.list()}
        n = 1
        while f"動作 {n}" in used:
            n += 1
        return f"動作 {n}"
