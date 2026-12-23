"""控制核心：一條執行緒負責所有手臂的讀寫，所有動作都從這裡出去。

安全規則都寫在這裡，不靠畫面：
- 開始出力前，先把目標設成現在的位置。
- 自動移動到起點時限速。
- 播放時如果手臂跟不上（被擋住），就停下來。
- 畫面關掉或斷線，手臂就停下來。
- 停止是「停在原地並撐住」，不會突然掉下來；放鬆要另外按。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from .arms import FULL_SPAN, JOINTS, MOTORS, Arm, Pose, Role, VirtualArm, raw_to_pose
from .log import logger
from .motions import Motion, MotionStore, build

HZ = 50
APPROACH_SPEED = 30.0  # 自動移到起點的最快速度（度／秒）
JOG_SPEED = 40.0
SYNC_SPEED = 40.0  # 開始遙控時，執行臂追上主控臂的速度
FOLLOW_SPEED = 400.0  # 追上之後的上限
SYNC_NEAR = 3.0
BLOCKED_DEG = 20.0
BLOCKED_S = 0.5
VIEWER_GRACE_S = 3.0
LOST_AFTER = 25  # 連續讀不到這麼多次（約 1 秒內）就當作斷線
WARN_TEMP = 60.0
STOP_TEMP = 70.0
MAX_RECORD_S = 600.0
CAL_FULL = 0.75
CAL_FORCE = 0.4  # 使用者堅持完成時的最低標準
CAL_JUMP = 2000

MOVING = ("teleop", "recording", "playing", "jog")


class Refused(Exception):
    """不能做這個動作，原因直接給使用者看。"""


class Session:
    def __init__(self, store: MotionStore, clock: Callable[[], float] = time.monotonic):
        self.store = store
        self.clock = clock
        self.lock = threading.RLock()
        self.arms: dict[Role, Arm] = {}
        self.virtual = False
        self.mode = "off"  # off / idle / holding / calibrating / teleop / recording / playing / jog
        self.phase = ""
        self.notice: dict[str, str] | None = None
        self.pose: dict[Role, Pose] = {}
        self.telemetry: dict[Role, dict] = {}
        self.viewers = 0
        self._no_viewer_since: float | None = None
        self._fails: dict[Role, int] = {}
        self._cmd: Pose = {}
        self._target: Pose = {}
        self._samples: list[tuple[float, Pose]] = []
        self._source = ""
        self._play: dict[str, Any] = {}
        self._cal: dict[str, Any] = {}
        self._blocked_since: float | None = None
        self._last_tick = clock()
        self._next_telemetry = 0.0
        self._thread: threading.Thread | None = None
        self._quit = threading.Event()

    # ---- 執行緒 ----

    def start(self) -> None:
        if self._thread is None:
            self._quit.clear()
            self._thread = threading.Thread(target=self._run, name="arm-studio", daemon=True)
            self._thread.start()

    def shutdown(self) -> None:
        self._quit.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
        self.detach()

    def _run(self) -> None:
        period = 1 / HZ
        while not self._quit.is_set():
            began = time.monotonic()
            try:
                self.tick()
            except Exception:
                logger.exception("control loop error")
                with self.lock:
                    self._freeze("warn", "程式出了點狀況，手臂已經停下來。")
            self._quit.wait(max(0.001, period - (time.monotonic() - began)))

    # ---- 連線 ----

    def attach(self, arms: dict[Role, Arm], virtual: bool = False) -> None:
        with self.lock:
            self.detach()
            self.arms = dict(arms)
            self.virtual = virtual
            self._fails = dict.fromkeys(arms, 0)
            self.mode = "idle" if arms else "off"
            self.notice = None
            self._next_telemetry = 0.0

    def detach(self) -> None:
        with self.lock:
            arms, self.arms = self.arms, {}
            self.mode, self.phase = "off", ""
            self.pose, self.telemetry, self._cal = {}, {}, {}
            self._samples = []
            for arm in arms.values():
                try:
                    arm.close()
                except Exception:
                    logger.exception("closing %s failed", arm.role)

    @property
    def torque_on(self) -> bool:
        return self.mode == "holding" or (
            self.mode in MOVING and not (self.mode == "recording" and self._source == "hand")
        )

    # ---- 使用者的動作 ----

    def _need(self, *roles: Role) -> None:
        names = {"follower": "執行臂", "leader": "主控臂"}
        for role in roles:
            if role not in self.arms:
                raise Refused(f"還沒連上{names[role]}。")
            if not self.arms[role].calibrated:
                raise Refused(f"{names[role]}還沒校正，先按「開始校正」。")

    def _need_quiet(self) -> None:
        if self.mode == "calibrating":
            raise Refused("正在校正，先完成或取消校正。")
        if self.mode in MOVING:
            raise Refused("手臂正在動作，先按「停止」。")

    def _energize(self) -> None:
        """讓執行臂出力並撐在現在的位置。"""
        arm = self.arms["follower"]
        if self.mode != "holding":
            arm.set_torque(True)
            self._cmd = arm.read()
        self._blocked_since = None
        self.notice = None

    def start_teleop(self, record: bool = False) -> None:
        with self.lock:
            self._need("follower", "leader")
            self._need_quiet()
            self._energize()
            self._samples, self._source = [], "leader"
            self.mode = "recording" if record else "teleop"
            self.phase = "syncing"

    def start_hand_recording(self) -> None:
        with self.lock:
            self._need("follower")
            self._need_quiet()
            self.arms["follower"].set_torque(False)
            self.notice = None
            self._samples, self._source = [], "hand"
            self.mode, self.phase = "recording", "recording"

    def finish_recording(self, save: bool = True) -> Motion | None:
        """結束錄製。錄完手臂會撐住，手可以放開。"""
        with self.lock:
            if self.mode != "recording":
                raise Refused("現在沒有在錄製。")
            samples, source = self._samples, self._source
            self._freeze()
            if not save:
                return None
            try:
                motion = build(self.store.next_name(), source, samples)
            except ValueError as e:
                raise Refused(str(e)) from e
            self.store.save(motion)
            return motion

    def play(self, motion: Motion, speed: float = 0.5, loops: int = 1) -> None:
        with self.lock:
            self._need("follower")
            self._need_quiet()
            self._energize()
            self._play = {"motion": motion, "speed": speed, "loops": loops, "loop": 1, "t": 0.0}
            self.mode, self.phase = "playing", "approach"
            self._begin_approach()

    def jog(self, target: Pose) -> None:
        with self.lock:
            if self.mode != "jog":
                self._need("follower")
                self._need_quiet()
                self._energize()
                self._target = dict(self._cmd)
                self.mode, self.phase = "jog", ""
            self._target.update({m: float(v) for m, v in target.items() if m in MOTORS})

    def stop(self) -> None:
        """停在原地並撐住。錄製中按停止，錄到的內容不存。"""
        with self.lock:
            if self.mode in MOVING:
                self._freeze()
            elif self.mode == "calibrating":
                self.cancel_calibration()

    def relax(self) -> None:
        with self.lock:
            self._need_quiet()
            if "follower" in self.arms:
                self.arms["follower"].set_torque(False)
                self.mode, self.phase = "idle", ""

    def place(self, pose: Pose) -> None:
        """體驗模式：用滑桿代替手去扳虛擬手臂。"""
        with self.lock:
            arm = self.arms.get("follower")
            if not isinstance(arm, VirtualArm):
                raise Refused("只有體驗模式可以這樣操作。")
            if self.mode == "calibrating":
                return
            arm.place(pose)

    def _freeze(self, level: str | None = None, text: str | None = None) -> None:
        """停下來、撐住現在的位置。"""
        if text:
            self.notice = {"level": level or "info", "text": text}
        arm = self.arms.get("follower")
        if arm is None or not arm.calibrated or self.mode in ("off", "idle"):
            return
        self.phase, self._samples = "", []
        self.mode = "holding"
        try:
            # set_torque(True) 會先把目標改成現在的位置，被擋住時就不會一直頂著。
            arm.set_torque(True)
            self._cmd = arm.read()
        except Exception:
            logger.exception("freeze failed")
            self.notice = {
                "level": "danger",
                "text": "停止指令沒有送到手臂！請直接關掉執行臂的電源。",
            }

    # ---- 校正 ----

    def start_calibration(self, role: Role) -> None:
        with self.lock:
            if role not in self.arms:
                raise Refused("這支手臂還沒連上。")
            self._need_quiet()
            if self.mode == "holding":
                raise Refused("手臂還在出力，先扶住它按「放鬆」。")
            offsets = self.arms[role].start_calibration()
            raw = self.arms[role].read_raw()
            self._cal = {
                "role": role,
                "offsets": offsets,
                "min": dict(raw),
                "max": dict(raw),
                "last": dict(raw),
            }
            self.notice = None
            self.mode, self.phase = "calibrating", ""

    def calibration_progress(self) -> dict[str, float]:
        cal = self._cal
        return {m: min(1.0, (cal["max"][m] - cal["min"][m]) / (FULL_SPAN[m] * CAL_FULL)) for m in MOTORS}

    def finish_calibration(self, force: bool = False) -> Role:
        with self.lock:
            if self.mode != "calibrating":
                raise Refused("現在沒有在校正。")
            needed = CAL_FORCE / CAL_FULL if force else 1.0
            if any(p < needed for p in self.calibration_progress().values()):
                raise Refused("還有關節沒有推到兩端，看看哪一條還沒變綠。")
            cal = self._cal
            role = cal["role"]
            self.arms[role].finish_calibration(cal["offsets"], cal["min"], cal["max"])
            self._cal, self.mode = {}, "idle"
            return role

    def cancel_calibration(self) -> None:
        with self.lock:
            if self.mode != "calibrating":
                return
            role = self._cal["role"]
            self._cal, self.mode = {}, "idle"
            self.arms[role].cancel_calibration()

    # ---- 控制迴圈 ----

    def tick(self) -> None:
        with self.lock:
            now = self.clock()
            dt = min(0.1, now - self._last_tick)  # 電腦卡住時，不要一次補走一大段
            self._last_tick = now
            if self.mode == "off":
                return
            self._read_arms()
            if self.mode == "off":
                return
            self._watch_viewers(now)
            step = getattr(self, f"_tick_{self.mode}", None)
            if step is not None:
                step(now, dt)
            if now >= self._next_telemetry and self.mode != "off":
                self._next_telemetry = now + 1.0
                self._read_telemetry()

    def _read_arms(self) -> None:
        for role, arm in list(self.arms.items()):
            try:
                if self.mode == "calibrating" and self._cal["role"] == role:
                    self._cal["raw"] = arm.read_raw()
                    self.pose[role] = raw_to_pose(self._cal["raw"])
                elif arm.calibrated:
                    self.pose[role] = arm.read()
                self._fails[role] = 0
            except Exception as e:
                self._fails[role] += 1
                if self._fails[role] == 1:
                    logger.warning("reading %s failed: %s", role, e)
                if self._fails[role] >= LOST_AFTER:
                    self._lost(role)
                    return

    def _lost(self, role: Role) -> None:
        held = self.torque_on
        name = "執行臂" if role == "follower" else "主控臂"
        if role == "leader" and held:
            self._freeze()  # 主控臂掉線，執行臂先停好撐住再說
            self.arms.pop(role).close()
            self.pose.pop(role, None)
            self.telemetry.pop(role, None)
            self.notice = {"level": "warn", "text": "主控臂斷線了，執行臂已經停下來。檢查 USB 線和電源。"}
            return
        self.detach()
        text = f"{name}斷線了。檢查 USB 線和電源，再按「連線」。"
        if held:
            text += "手臂如果還硬撐著，請扶住它，再關掉它的電源。"
        self.notice = {"level": "danger" if held else "warn", "text": text}

    def _watch_viewers(self, now: float) -> None:
        if self.viewers > 0 or self.mode not in MOVING:
            self._no_viewer_since = None
        elif self._no_viewer_since is None:
            self._no_viewer_since = now
        elif now - self._no_viewer_since > VIEWER_GRACE_S:
            self._freeze("warn", "操作畫面關掉了，為了安全，手臂已經停下來。")

    def _read_telemetry(self) -> None:
        for role, arm in self.arms.items():
            try:
                self.telemetry[role] = arm.telemetry()
            except Exception:
                continue  # 位置讀取會負責判斷斷線
        hot = max(
            (v["temperature"] for v in self.telemetry.get("follower", {}).values()),
            default=0.0,
        )
        if hot >= STOP_TEMP and self.mode in MOVING:
            self._freeze(
                "danger", f"馬達 {hot:.0f}°C，太燙了，已經停下來。扶住手臂按「放鬆」，休息 10 分鐘。"
            )
        elif hot >= WARN_TEMP and self.notice is None:
            self.notice = {"level": "warn", "text": f"馬達 {hot:.0f}°C，有點燙，建議讓手臂休息一下。"}

    def _send(self, goal: Pose) -> None:
        self._cmd = {**self._cmd, **self.arms["follower"].write(goal)}

    def _step_towards(self, target: Pose, speed: float, dt: float) -> Pose:
        reach = speed * dt
        return {
            m: self._cmd[m] + max(-reach, min(reach, target.get(m, self._cmd[m]) - self._cmd[m]))
            for m in MOTORS
        }

    def _tick_jog(self, now: float, dt: float) -> None:
        self._send(self._step_towards(self._target, JOG_SPEED, dt))
        self._check_blocked(now)

    def _tick_teleop(self, now: float, dt: float) -> None:
        if self._fails["leader"]:
            return  # 這一格沒讀到，維持上一個目標
        target = self.pose["leader"]
        speed = SYNC_SPEED if self.phase == "syncing" else FOLLOW_SPEED
        self._send(self._step_towards(target, speed, dt))
        if self.phase == "syncing" and all(abs(target[m] - self._cmd[m]) < SYNC_NEAR for m in MOTORS):
            self.phase = "recording" if self.mode == "recording" else "following"

    def _tick_recording(self, now: float, dt: float) -> None:
        if self._source == "leader":
            self._tick_teleop(now, dt)
            if self.phase == "recording":
                self._samples.append((now, dict(self._cmd)))
        elif not self._fails["follower"]:
            self._samples.append((now, dict(self.pose["follower"])))
        if self._samples and now - self._samples[0][0] > MAX_RECORD_S:
            motion = self.finish_recording()
            self.notice = {"level": "info", "text": f"錄滿 10 分鐘，已經自動存成「{motion.name}」。"}

    def _begin_approach(self) -> None:
        start = self._play["motion"].at(0)
        far = max(abs(start[m] - self._cmd[m]) for m in MOTORS)
        # smoothstep 的最高速度是平均的 1.5 倍
        self._play.update(origin=dict(self._cmd), t=0.0, approach_s=max(0.4, far * 1.5 / APPROACH_SPEED))
        self.phase = "approach"

    def _tick_playing(self, now: float, dt: float) -> None:
        play = self._play
        motion: Motion = play["motion"]
        if self.phase == "approach":
            play["t"] += dt
            u = min(1.0, play["t"] / play["approach_s"])
            s = u * u * (3 - 2 * u)
            start, origin = motion.at(0), play["origin"]
            self._send({m: origin[m] + (start[m] - origin[m]) * s for m in MOTORS})
            if u >= 1.0:
                self.phase, play["t"] = "running", 0.0
        else:
            play["t"] += dt * play["speed"]
            self._send(motion.at(play["t"]))
            if play["t"] >= motion.duration:
                if play["loops"] == 0 or play["loop"] < play["loops"]:  # 0 = 一直重複
                    play["loop"] += 1
                    self._begin_approach()
                else:
                    self.mode, self.phase = "holding", ""
                    self.notice = {"level": "good", "text": f"「{motion.name}」做完了！"}
                    return
        self._check_blocked(now)

    def _check_blocked(self, now: float) -> None:
        # 夾爪夾到東西本來就會跟不上，所以只看五個關節。
        pose = self.pose.get("follower")
        if pose is None or max(abs(pose[m] - self._cmd[m]) for m in JOINTS) < BLOCKED_DEG:
            self._blocked_since = None
        elif self._blocked_since is None:
            self._blocked_since = now
        elif now - self._blocked_since > BLOCKED_S:
            self._blocked_since = None
            self._freeze("warn", "手臂好像被東西擋住了，已經停下來。把東西移開再試一次。")

    # ---- 給畫面的狀態 ----

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            state: dict[str, Any] = {
                "mode": self.mode,
                "phase": self.phase,
                "virtual": self.virtual,
                "torque": self.torque_on,
                "notice": self.notice,
                "pose": {r: {m: round(v, 2) for m, v in p.items()} for r, p in self.pose.items()},
                "telemetry": self.telemetry,
                "arms": {role: {"calibrated": arm.calibrated} for role, arm in self.arms.items()},
            }
            if self.mode == "recording":
                state["recording"] = {
                    "source": self._source,
                    "seconds": round(self._samples[-1][0] - self._samples[0][0], 1) if self._samples else 0,
                }
            if self.mode == "playing":
                p = self._play
                state["playing"] = {
                    "id": p["motion"].id,
                    "name": p["motion"].name,
                    "loop": p["loop"],
                    "loops": p["loops"],
                    "progress": round(min(1.0, p["t"] / p["motion"].duration), 3)
                    if self.phase == "running"
                    else 0,
                }
            if self.mode == "calibrating":
                state["calibration"] = {
                    "role": self._cal["role"],
                    "progress": {m: round(v, 3) for m, v in self.calibration_progress().items()},
                }
            return state

    def _tick_calibrating(self, now: float, dt: float) -> None:
        cal = self._cal
        raw = cal.get("raw")
        if raw is None or self._fails[cal["role"]]:
            return
        if any(abs(raw[m] - cal["last"][m]) > CAL_JUMP for m in MOTORS):
            self.cancel_calibration()
            self.notice = {
                "level": "warn",
                "text": "有關節轉過頭，刻度跳掉了。把每個關節擺回正中間，再校正一次。",
            }
            return
        for m in MOTORS:
            if 0 < raw[m] < 4095:  # 0 和 4095 可能是壞掉的讀數
                cal["last"][m] = raw[m]
                cal["min"][m] = min(cal["min"][m], raw[m])
                cal["max"][m] = max(cal["max"][m], raw[m])
