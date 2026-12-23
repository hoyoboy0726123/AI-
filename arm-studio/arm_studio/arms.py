"""手臂驅動：真的手臂（走 LeRobot）和虛擬手臂（沒有硬體也能練習、測試）。

所有位置的單位和 LeRobot 一樣：五個關節是角度（度），夾爪是 0（閉）到 100（開）。
"""

from __future__ import annotations

import math
import shutil
import time
from typing import Literal, Protocol

from .log import logger

Role = Literal["follower", "leader"]
Pose = dict[str, float]

MOTORS = ("shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper")
JOINTS = MOTORS[:5]
MOTOR_ZH = {
    "shoulder_pan": "底座旋轉",
    "shoulder_lift": "大臂",
    "elbow_flex": "手肘",
    "wrist_flex": "手腕上下",
    "wrist_roll": "手腕旋轉",
    "gripper": "夾爪",
}
# 官方 URDF 的關節範圍（度）；夾爪是百分比。
LIMITS = {
    "shoulder_pan": (-110.0, 110.0),
    "shoulder_lift": (-100.0, 100.0),
    "elbow_flex": (-100.0, 90.0),
    "wrist_flex": (-95.0, 95.0),
    "wrist_roll": (-160.0, 160.0),
    "gripper": (0.0, 100.0),
}


STEPS = 4096  # 馬達編碼器一圈的格數
GRIPPER_SPAN = 110.0  # 夾爪從閉到開大約轉幾度

# 校正時每個關節至少要轉這麼多格才算「有推到底」（官方 URDF 範圍的 75%）。
FULL_SPAN = {
    m: (GRIPPER_SPAN if m == "gripper" else LIMITS[m][1] - LIMITS[m][0]) * STEPS / 360 for m in MOTORS
}


def raw_to_pose(raw: dict[str, float]) -> Pose:
    """校正中還沒有刻度，先假設起點（2047）是每個關節的正中間，給 3D 畫面用。"""
    pose = {}
    for m, value in raw.items():
        degrees = (value - STEPS // 2 + 1) * 360 / STEPS
        pose[m] = 50 + degrees / GRIPPER_SPAN * 100 if m == "gripper" else degrees
    return pose


class Arm(Protocol):
    role: Role
    calibrated: bool

    def read(self) -> Pose: ...
    def write(self, goal: Pose) -> Pose: ...
    def set_torque(self, on: bool) -> None: ...
    def start_calibration(self) -> dict[str, int]: ...
    def read_raw(self) -> dict[str, float]: ...
    def finish_calibration(self, offsets: dict, mins: dict, maxes: dict) -> None: ...
    def cancel_calibration(self) -> None: ...
    def telemetry(self) -> dict[str, dict[str, float]]: ...
    def close(self) -> None: ...


class RealArm:
    """一支真的 SO-101。連上時馬達是放鬆的，只有 set_torque(True) 才會出力。"""

    def __init__(self, role: Role, port: str, calibration_name: str):
        self.role = role
        if role == "follower":
            from lerobot.robots.so_follower import SO101Follower, SO101FollowerConfig

            self.device = SO101Follower(SO101FollowerConfig(port=port, id=calibration_name))
        else:
            from lerobot.teleoperators.so_leader import SO101Leader, SO101LeaderConfig

            self.device = SO101Leader(SO101LeaderConfig(port=port, id=calibration_name))
        self.bus = self.device.bus
        self._retries = self.device.config.num_read_retries
        self.calibrated = False
        self.bus.connect()
        try:
            self._prepare()
        except Exception:
            self.close()
            raise

    def _prepare(self) -> None:
        # 和 LeRobot 的 configure() 寫一樣的設定，但全程不開扭力：
        # configure() 結束時會讓馬達出力，手臂可能突然彈向舊的目標位置。
        bus = self.bus
        bus.disable_torque(num_retry=2)
        calibration = self.device.calibration
        self.calibrated = set(calibration) == set(MOTORS)
        if self.calibrated:
            bus.write_calibration(calibration)
        bus.configure_motors()
        bus.set_operating_mode("position")
        if self.role == "follower":
            config = self.device.config
            for motor in MOTORS:
                bus.write("P_Coefficient", motor, config.position_p_coefficient)
                bus.write("I_Coefficient", motor, config.position_i_coefficient)
                bus.write("D_Coefficient", motor, config.position_d_coefficient)
            bus.write("Max_Torque_Limit", "gripper", 500)
            bus.write("Protection_Current", "gripper", 250)
            bus.write("Overload_Torque", "gripper", 25)

    def read(self) -> Pose:
        return self.bus.sync_read("Present_Position", num_retry=self._retries)

    def write(self, goal: Pose) -> Pose:
        """送出目標位置，超出校正範圍的部分先切掉。回傳真正送出的值。"""
        sent = {}
        for m, value in goal.items():
            if m == "gripper":
                sent[m] = max(0.0, min(100.0, value))
            else:
                cal = self.device.calibration[m]
                half = (cal.range_max - cal.range_min) / 2 * 360 / (STEPS - 1)
                sent[m] = max(-half, min(half, value))
        self.bus.sync_write("Goal_Position", sent)
        return sent

    def set_torque(self, on: bool) -> None:
        if on:
            # 先把目標設成現在的位置再出力，手臂才不會跳。
            self.write(self.read())
            self.bus.enable_torque(num_retry=2)
        else:
            self.bus.disable_torque(num_retry=5)

    def start_calibration(self) -> dict[str, int]:
        self.bus.disable_torque(num_retry=2)
        return self.bus.set_half_turn_homings()

    def read_raw(self) -> dict[str, float]:
        return self.bus.sync_read("Present_Position", normalize=False, num_retry=self._retries)

    def finish_calibration(self, offsets: dict, mins: dict, maxes: dict) -> None:
        from lerobot.motors import MotorCalibration

        path = self.device.calibration_fpath
        if path.is_file():
            shutil.copy2(path, path.with_suffix(".json.bak"))  # 留一份舊的，校壞了救得回來
        calibration = {
            name: MotorCalibration(
                id=motor.id,
                drive_mode=0,
                homing_offset=int(offsets[name]),
                range_min=int(mins[name]),
                range_max=int(maxes[name]),
            )
            for name, motor in self.bus.motors.items()
        }
        self.bus.write_calibration(calibration)
        self.device.calibration = calibration
        self.device._save_calibration()
        self.calibrated = True

    def cancel_calibration(self) -> None:
        self._prepare()  # 把原本的校正寫回馬達

    def telemetry(self) -> dict[str, dict[str, float]]:
        volts = self.bus.sync_read("Present_Voltage", normalize=False, num_retry=1)
        temps = self.bus.sync_read("Present_Temperature", normalize=False, num_retry=1)
        return {m: {"voltage": volts[m] / 10, "temperature": float(temps[m])} for m in MOTORS}

    def close(self) -> None:
        from lelab.utils.devices import safe_disconnect_device

        safe_disconnect_device(self.device, logger, context="arm-studio")


class VirtualArm:
    """虛擬手臂：用有限的速度追目標，放鬆時停在原地，可以用滑桿擺姿勢。"""

    MAX_SPEED = 300.0  # 度／秒

    def __init__(self, role: Role, pose: Pose | None = None, calibrated: bool = True):
        self.role = role
        self.calibrated = calibrated
        self.pose: Pose = dict(pose or REST_POSE)
        self.goal: Pose = dict(self.pose)
        self.torque = False
        self.blocked = False  # 測試用：假裝被東西擋住
        self.unplugged = False  # 測試用：假裝線掉了
        self.temperature = 32.0
        self._last = self._demo_start = time.monotonic()

    def _advance(self) -> None:
        now = time.monotonic()
        step = self.MAX_SPEED * (now - self._last)
        self._last = now
        if self.torque and not self.blocked:
            for m in MOTORS:
                delta = self.goal[m] - self.pose[m]
                self.pose[m] += max(-step, min(step, delta))

    def _check(self) -> None:
        if self.unplugged:
            raise ConnectionError("virtual arm unplugged")

    def read(self) -> Pose:
        self._check()
        self._advance()
        return dict(self.pose)

    def write(self, goal: Pose) -> Pose:
        self._check()
        self._advance()
        sent = {m: max(LIMITS[m][0], min(LIMITS[m][1], v)) for m, v in goal.items()}
        self.goal.update(sent)
        return sent

    def set_torque(self, on: bool) -> None:
        self._check()
        self._advance()
        self.goal = dict(self.pose)
        self.torque = on

    def place(self, pose: Pose) -> None:
        """像用手扳動一樣擺姿勢，只在放鬆時有效。"""
        if self.torque:
            return
        for m, value in pose.items():
            if m in LIMITS:
                low, high = LIMITS[m]
                self.pose[m] = max(low, min(high, float(value)))

    def start_calibration(self) -> dict[str, int]:
        self.set_torque(False)
        self.place({m: 50.0 if m == "gripper" else 0.0 for m in MOTORS})
        self._demo_start = time.monotonic()
        return dict.fromkeys(MOTORS, 0)

    def read_raw(self) -> dict[str, float]:
        """體驗模式的校正會自己示範：一次把一個關節推到兩端。"""
        self._check()
        t = (time.monotonic() - self._demo_start) / 2.0  # 每個關節 2 秒
        for i, m in enumerate(MOTORS):
            low, high = LIMITS[m]
            phase = max(0.0, min(1.0, t - i)) * 2 * math.pi
            self.pose[m] = (low + high) / 2 + math.sin(phase) * (high - low) / 2
        return {
            m: STEPS / 2 - 1 + ((v - 50) * GRIPPER_SPAN / 100 if m == "gripper" else v) * STEPS / 360
            for m, v in self.pose.items()
        }

    def finish_calibration(self, offsets: dict, mins: dict, maxes: dict) -> None:
        self.calibrated = True

    def cancel_calibration(self) -> None:
        pass

    def telemetry(self) -> dict[str, dict[str, float]]:
        self._check()
        voltage = 12.1 if self.role == "follower" else 5.0
        return {m: {"voltage": voltage, "temperature": self.temperature} for m in MOTORS}

    def close(self) -> None:
        self.torque = False


# 收起來的姿勢：大臂往後、手肘收起。
REST_POSE: Pose = {
    "shoulder_pan": 0.0,
    "shoulder_lift": -95.0,
    "elbow_flex": 85.0,
    "wrist_flex": 60.0,
    "wrist_roll": 0.0,
    "gripper": 5.0,
}
