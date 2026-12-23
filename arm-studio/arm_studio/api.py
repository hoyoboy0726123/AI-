"""給畫面用的 API（/studio-api/…）和即時狀態的 WebSocket。"""

from __future__ import annotations

import asyncio
import contextlib
import threading
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import __version__, detect, update
from .arms import LIMITS, MOTOR_ZH, MOTORS, Arm, RealArm, Role, VirtualArm
from .cameras import snapshot
from .interlock import lelab_busy, stop_lelab, training_here
from .log import logger
from .motions import Motion, MotionStore
from .session import Refused, Session

FRAME_S = 1 / 30


def _same_origin(headers) -> bool:
    """只接受我們自己的頁面。不然瀏覽器裡開著的任何網站都能叫手臂動。"""
    origin = headers.get("origin")
    return origin is None or urlsplit(origin).netloc == headers.get("host")


def _guard(request: Request) -> None:
    if not _same_origin(request.headers):
        raise HTTPException(403, "Cross-origin request refused")


def friendly(error: Exception) -> str:
    """把底層的英文錯誤換成看得懂、知道下一步的話。"""
    text = str(error)
    if isinstance(error, PermissionError) or "Permission" in text or "Access is denied" in text:
        return "連接埠打不開，可能被別的程式用著。關掉其他控制手臂的程式再試一次。"
    if "Could not connect on port" in text or "could not open port" in text:
        return "連接埠打不開。把 USB 線拔掉再插回去，再按「連線」。"
    if "motor ID" in text or "Failed to" in text or isinstance(error, (ConnectionError, OSError)):
        return "跟手臂講話講到一半斷掉了。檢查電源和三芯線有沒有插緊，再試一次。"
    return f"發生沒預期到的錯誤：{text.strip().splitlines()[0] if text.strip() else type(error).__name__}"


class Hub:
    """把連線、校正、動作存檔串起來。畫面上每個按鈕對應這裡的一個方法。"""

    def __init__(self, session: Session):
        self.session = session
        self.connecting = threading.Lock()
        self.found = detect.Found()
        self.names: dict[Role, str] = {}

    def connect(self, virtual: bool, swap: bool = False) -> None:
        if not self.connecting.acquire(blocking=False):
            raise Refused("正在連線，請稍等一下。")
        try:
            if self.session.torque_on:
                raise Refused("手臂還在出力。扶住它按「放鬆」，再重新連線。")
            if virtual:
                self.found = detect.Found()
                self.session.attach({"follower": VirtualArm("follower"), "leader": _demo_leader()}, True)
                return
            if doing := lelab_busy():
                raise Refused(f"手臂現在正在{doing}，先結束那邊再連線。")
            previous = self.found
            self.session.detach()
            self.found = detect.Found()
            if swap and previous.boards:
                other: dict[Role, Role] = {"follower": "leader", "leader": "follower"}
                found = detect.Found(boards={other[r]: b for r, b in previous.boards.items()})
                self._refuse_high_voltage_leader(found)
            else:
                found = detect.find_arms()
            self.found = found
            if found.danger or not found.boards:
                return
            if not found.guessed:
                detect.save_roles(found.boards)
            self._open(found)
        finally:
            self.connecting.release()

    @staticmethod
    def _refuse_high_voltage_leader(found: detect.Found) -> None:
        leader = found.boards.get("leader")
        if leader and (leader.voltage or 0) >= detect.FOLLOWER_MIN_V:
            raise Refused("這支手臂接的是 12V，不能當主控臂。主控臂只能用 5V 電源。")

    def _open(self, found: detect.Found) -> None:
        arms: dict[Role, Arm] = {}
        try:
            for role, board in found.boards.items():
                name = detect.calibration_name(role)
                arms[role] = RealArm(role, board.port, name)
                self.names[role] = name
                if arms[role].calibrated:
                    detect.save_record(role, board.port, name)
        except Exception as e:
            logger.exception("opening arms failed")
            for arm in arms.values():
                arm.close()
            raise Refused(friendly(e)) from e
        self.session.attach(arms)

    def finish_calibration(self, force: bool) -> None:
        role = self.session.finish_calibration(force)
        if not self.session.virtual:
            detect.save_record(role, self.found.boards[role].port, self.names[role])

    def state(self) -> dict:
        found = self.found
        return {
            **self.session.snapshot(),
            "connecting": self.connecting.locked(),
            "lelab": lelab_busy(),
            "problems": found.problems,
            "danger": found.danger,
            "guessed": found.guessed,
            "boards": {
                r: {"port": b.port, "voltage": b.voltage, "config": f"{self.names.get(r, '')}.json"}
                for r, b in found.boards.items()
            },
        }


def _demo_leader() -> VirtualArm:
    """體驗模式的主控臂會自己慢慢動，讓人看到遙控的樣子。"""
    import math
    import time

    class Demo(VirtualArm):
        def read(self):
            t = time.monotonic()
            self.pose = {
                "shoulder_pan": 45 * math.sin(t * 0.7),
                "shoulder_lift": -20 + 25 * math.sin(t * 0.9),
                "elbow_flex": 20 + 25 * math.sin(t * 0.8 + 1),
                "wrist_flex": 40 + 20 * math.sin(t * 1.1),
                "wrist_roll": 40 * math.sin(t * 0.6),
                "gripper": 50 + 45 * math.sin(t * 1.3),
            }
            return dict(self.pose)

    return Demo("leader")


class ConnectBody(BaseModel):
    virtual: bool = False
    swap: bool = False


class CalibrateBody(BaseModel):
    role: Role


class FinishBody(BaseModel):
    force: bool = False


class RecordBody(BaseModel):
    source: Literal["hand", "leader"]


class SaveBody(BaseModel):
    save: bool = True


class PlayBody(BaseModel):
    speed: float = Field(0.5, ge=0.1, le=1.5)
    loops: int = Field(1, ge=0, le=1000)


class NameBody(BaseModel):
    name: str = Field(min_length=1, max_length=40)


class PoseBody(BaseModel):
    pose: dict[str, float]


def make_router(hub: Hub, store: MotionStore) -> APIRouter:
    router = APIRouter(prefix="/studio-api")
    api = APIRouter(dependencies=[Depends(_guard)])
    session = hub.session

    @contextlib.contextmanager
    def talk():
        try:
            yield
        except Refused as e:
            raise HTTPException(409, str(e)) from e
        except HTTPException:
            raise
        except Exception as e:
            logger.exception("request failed")
            raise HTTPException(500, friendly(e)) from e

    def motion_or_404(motion_id: str) -> Motion:
        try:
            return store.get(motion_id)
        except KeyError as e:
            raise HTTPException(404, "找不到這個動作，可能已經刪掉了。") from e

    def known(pose: dict[str, float]) -> dict[str, float]:
        out = {}
        for m, v in pose.items():
            if m not in LIMITS or v != v:
                raise HTTPException(422, "Unknown joint")
            out[m] = max(LIMITS[m][0], min(LIMITS[m][1], v))
        return out

    @api.get("/about")
    def about():
        if update.pending:
            return {"starting": True, "updating": "正在準備更新…"}
        return {
            "version": __version__,
            "joints": [
                {"id": m, "name": MOTOR_ZH[m], "min": LIMITS[m][0], "max": LIMITS[m][1]} for m in MOTORS
            ],
        }

    @api.get("/update")
    def update_status(force: bool = False):
        return update.check(force)

    @api.post("/update/seen")
    def update_seen():
        update.forget_result()
        return {}

    @api.post("/update/start")
    def update_start():
        with talk():
            if session.torque_on:
                raise Refused("手臂還在出力。扶住它按「放鬆手臂」，再更新。")
            if session.mode not in ("off", "idle"):
                raise Refused("先做完或取消現在的步驟，再更新。")
            if doing := lelab_busy():
                raise Refused(f"手臂現在正在{doing}，先結束再更新。")
            if training_here():
                raise Refused("這台電腦正在訓練 AI，等訓練完成再更新。")
            try:
                update.start()
            except update.CannotUpdate as reason:
                raise Refused(str(reason)) from reason
        return {}

    @api.get("/state")
    def state():
        return hub.state()

    @api.post("/connect")
    def connect(body: ConnectBody):
        with talk():
            hub.connect(body.virtual, body.swap)
            return hub.state()

    @api.post("/disconnect")
    def disconnect():
        with talk():
            if session.torque_on:
                raise Refused("手臂還在出力。扶住它按「放鬆」，再中斷連線。")
            session.detach()
            hub.found = detect.Found()
            return hub.state()

    @api.post("/stop")
    def stop():
        with talk():
            session.stop()
            stop_lelab()
            return hub.state()

    @api.get("/cameras/{index}/snapshot")
    def camera_snapshot(index: int):
        if lelab_busy():
            raise HTTPException(409, "攝影機正在使用中。")
        image = snapshot(index) if 0 <= index < 32 else None
        if image is None:
            raise HTTPException(503, "這支攝影機打不開，可能被別的程式用著。")
        return Response(image, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @api.post("/relax")
    def relax():
        with talk():
            session.relax()
            return hub.state()

    @api.post("/dismiss")
    def dismiss():
        with session.lock:
            session.notice = None
        return hub.state()

    @api.post("/calibrate/start")
    def calibrate_start(body: CalibrateBody):
        with talk():
            session.start_calibration(body.role)
            return hub.state()

    @api.post("/calibrate/finish")
    def calibrate_finish(body: FinishBody):
        with talk():
            hub.finish_calibration(body.force)
            return hub.state()

    @api.post("/teleop/start")
    def teleop_start():
        with talk():
            session.start_teleop()
            return hub.state()

    @api.post("/record/start")
    def record_start(body: RecordBody):
        with talk():
            if body.source == "hand":
                session.start_hand_recording()
            else:
                session.start_teleop(record=True)
            return hub.state()

    @api.post("/record/finish")
    def record_finish(body: SaveBody):
        with talk():
            motion = session.finish_recording(body.save)
            return {"motion": motion.summary() if motion else None}

    @api.post("/jog")
    def jog(body: PoseBody):
        with talk():
            session.jog(known(body.pose))
            return {"ok": True}

    @api.post("/virtual/place")
    def place(body: PoseBody):
        with talk():
            session.place(known(body.pose))
            return {"ok": True}

    @api.get("/motions")
    def motions():
        return [m.summary() for m in store.list()]

    @api.get("/motions/{motion_id}")
    def motion_detail(motion_id: str):
        motion = motion_or_404(motion_id)
        return {**motion.summary(), "times": motion.times, "frames": motion.frames, "motors": MOTORS}

    @api.patch("/motions/{motion_id}")
    def motion_rename(motion_id: str, body: NameBody):
        motion_or_404(motion_id)
        return store.rename(motion_id, body.name.strip() or "動作").summary()

    @api.delete("/motions/{motion_id}")
    def motion_delete(motion_id: str):
        motion_or_404(motion_id)
        store.delete(motion_id)
        return {"ok": True}

    @api.post("/motions/{motion_id}/play")
    def motion_play(motion_id: str, body: PlayBody):
        motion = motion_or_404(motion_id)
        with talk():
            session.play(motion, body.speed, body.loops)
            return hub.state()

    router.include_router(api)

    @router.websocket("/live")
    async def live(ws: WebSocket):
        if not _same_origin(ws.headers):
            await ws.close(code=1008)
            return
        await ws.accept()
        session.viewers += 1  # 只在事件迴圈裡改，不需要鎖
        gone = asyncio.create_task(_wait_gone(ws))
        try:
            while not gone.done():
                await ws.send_json(await run_in_threadpool(hub.state))
                await asyncio.wait([gone], timeout=FRAME_S)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            session.viewers -= 1
            gone.cancel()

    return router


async def _wait_gone(ws: WebSocket) -> None:
    with contextlib.suppress(WebSocketDisconnect, RuntimeError):
        while True:
            await ws.receive_text()
