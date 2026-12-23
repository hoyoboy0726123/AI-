"""自動找手臂：掃描 USB、問馬達編號和電壓，判斷哪一支是執行臂、哪一支是主控臂。"""

from __future__ import annotations

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from .arms import MOTOR_ZH, MOTORS, Role
from .log import logger

ROBOT_NAME = "so101"
DEFAULT_NAMES = {"follower": "my_awesome_follower_arm", "leader": "my_awesome_leader_arm"}
ROLE_ZH = {"follower": "執行臂", "leader": "主控臂"}
FOLLOWER_MIN_V = 9.0  # 執行臂接 12V、主控臂接 5V，中間切一刀
SETTINGS_PATH = Path("~/.cache/huggingface/lerobot/arm_studio/settings.json").expanduser()


@dataclass
class Board:
    """一塊插在 USB 上的驅動板。"""

    port: str
    serial: str  # USB 序號；沒有的話用連接埠名稱代替
    ids: list[int] = field(default_factory=list)
    voltage: float | None = None
    busy: bool = False

    @property
    def missing(self) -> list[int]:
        return [i for i in range(1, 7) if i not in self.ids]


@dataclass
class Found:
    """辨認結果：每個角色對應哪塊板子，以及要告訴使用者的話。"""

    boards: dict[Role, Board] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    danger: str | None = None
    guessed: bool = False  # 只能用猜的，請使用者確認


def usb_ports() -> list[tuple[str, str]]:
    from serial.tools import list_ports

    return [(p.device, p.serial_number or p.device) for p in list_ports.comports() if p.vid is not None]


def probe(port: str, serial: str) -> Board:
    """問一塊板子上有哪些馬達。只讀取，不會寫入，也不會讓手臂動。"""
    from lerobot.motors import Motor, MotorNormMode, SerialMotorsBus

    board = Board(port, serial)
    motors = {str(i): Motor(i, "sts3215", MotorNormMode.DEGREES) for i in range(1, 7)}
    bus = SerialMotorsBus(port=port, motors=motors)
    try:
        bus.connect(handshake=False)
    except Exception as e:
        logger.info("Cannot open %s: %s", port, e)
        board.busy = True
        return board
    try:
        board.ids = [i for i in range(1, 7) if bus.ping(str(i), num_retry=1) is not None]
        if board.ids:
            raw = bus.read("Present_Voltage", str(board.ids[0]), normalize=False, num_retry=2)
            board.voltage = raw / 10
    except Exception as e:
        logger.info("Probe of %s failed: %s", port, e)
    finally:
        bus.disconnect(disable_torque=False)
    return board


def identify(boards: list[Board], remembered: dict[str, Role]) -> Found:
    """依電壓分辨角色；電壓分不出來時才用上次記住的答案。"""
    found = Found()
    arms = [b for b in boards if b.ids]
    for b in boards:
        if b.busy:
            found.problems.append(f"{b.port} 被別的程式用著，打不開。請關掉其他控制手臂的程式再試。")
        elif b.ids and b.missing:
            names = "、".join(f"{i} 號（{MOTOR_ZH[MOTORS[i - 1]]}）" for i in b.missing)
            found.problems.append(f"{b.port} 的手臂少了馬達 {names}，請檢查那一顆前後的三芯線有沒有插緊。")
    if not arms:
        if boards and not any(b.busy for b in boards):
            found.problems.append("找到 USB 了，但馬達沒有回應。請確認手臂的電源有插、驅動板的燈有亮。")
        elif not boards:
            found.problems.append("沒有找到手臂。請把 USB 線插到電腦，電源也要接上。")
        return found

    complete = [b for b in arms if not b.missing]
    for b in complete:
        if remembered.get(b.serial) == "leader" and (b.voltage or 0) >= FOLLOWER_MIN_V:
            found.danger = (
                f"{b.port} 是主控臂，但現在的電壓是 {b.voltage:.1f}V！主控臂只能用 5V 電源，"
                "請馬上拔掉它的電源，換成 5V 再重新連線。"
            )
            return found
    high = [b for b in complete if (b.voltage or 0) >= FOLLOWER_MIN_V]
    low = [b for b in complete if b not in high]
    if len(high) > 1:
        found.danger = (
            "兩支手臂都接到 12V 了！主控臂只能用 5V 電源。"
            "請先拔掉主控臂（有把手的那支）的電源，換成 5V 再重新連線。"
        )
        return found
    if high:
        found.boards["follower"] = high[0]
    for b in low:
        role = remembered.get(b.serial)
        if role is None or role in found.boards:
            role = "leader" if "leader" not in found.boards else "follower"
            found.guessed = found.guessed or len(low) > 1
        if role in found.boards:
            found.problems.append(f"接了太多支手臂，{b.port} 先不使用。")
        else:
            found.boards[role] = b
    return found


def load_roles() -> dict[str, Role]:
    try:
        roles = json.loads(SETTINGS_PATH.read_text(encoding="utf-8")).get("roles", {})
        return {k: v for k, v in roles.items() if v in ("follower", "leader")}
    except (OSError, ValueError, AttributeError):
        return {}


def save_roles(boards: dict[Role, Board]) -> None:
    roles = load_roles()
    roles.update({b.serial: role for role, b in boards.items()})
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(json.dumps({"roles": roles}, indent=2), encoding="utf-8")


def find_arms(
    ports: Callable[[], list[tuple[str, str]]] = usb_ports,
    ask: Callable[[str, str], Board] = probe,
) -> Found:
    listed = ports()
    if not listed:
        return identify([], {})
    with ThreadPoolExecutor(len(listed)) as pool:
        boards = list(pool.map(lambda p: ask(*p), listed))
    return identify(boards, load_roles())


def calibration_name(role: Role) -> str:
    """這個角色要用哪個校正檔：LeLab 裡選過的 → 手冊的預設名稱 → 唯一的一個檔案。"""
    from lelab.utils.config import FOLLOWER_CONFIG_PATH, LEADER_CONFIG_PATH, get_robot_record

    folder = Path(FOLLOWER_CONFIG_PATH if role == "follower" else LEADER_CONFIG_PATH)
    record = get_robot_record(ROBOT_NAME) or {}
    chosen = record.get(f"{role}_config") or ""
    if chosen and (folder / chosen).is_file():
        return Path(chosen).stem
    default = DEFAULT_NAMES[role]
    files = list(folder.glob("*.json"))
    if not (folder / f"{default}.json").is_file() and len(files) == 1:
        return files[0].stem
    return default


def save_record(role: Role, port: str, name: str) -> None:
    """把找到的連接埠存進 LeLab 的手臂紀錄，進階頁面就不用再設定一次。"""
    from lelab.utils.config import save_robot_record

    save_robot_record(ROBOT_NAME, {f"{role}_port": port, f"{role}_config": f"{name}.json"})
