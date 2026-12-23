"""和 LeLab 共用手臂：同一條 USB 線同時只能有一個程式在用。"""

from __future__ import annotations

from collections.abc import Callable

from starlette.responses import JSONResponse

from .session import Session

# LeLab 裡會用到手臂的端點
HARDWARE = {
    "/move-arm",
    "/start-recording",
    "/start-replay",
    "/start-inference",
    "/start-calibration",
}


def lelab_busy() -> str | None:
    """LeLab 正在用手臂做什麼；沒有就回傳 None。"""
    from lelab import calibrate, record, replay, rollout, teleoperate

    if record.recording_active:
        return "錄 AI 資料"
    if rollout.inference_active:
        return "讓 AI 操作"
    if teleoperate.teleoperation_active:
        return "遙控（進階功能）"
    if replay.replay_active:
        return "重播資料（進階功能）"
    if calibrate.calibration_manager.status.calibration_active:
        return "校準（進階功能）"
    return None


def training_here() -> bool:
    """這台電腦是不是正在訓練 AI（雲端訓練不算）。"""
    from lelab.jobs import job_registry

    return any(job.state == "running" and job.runner == "local" for job in job_registry.list(limit=20))


def stop_lelab() -> None:
    """一顆停止鍵全部都停：LeLab 正在做的動作也一起停。"""
    from lelab import record, replay, rollout, teleoperate

    if rollout.inference_active:
        rollout.handle_stop_inference()
    if replay.replay_active:
        replay.handle_stop_replay()
    if teleoperate.teleoperation_active:
        teleoperate.handle_stop_teleoperation()
    if record.recording_active:
        record.handle_stop_recording()


class ShareArms:
    """LeLab 要用手臂時，先把我們的連線讓出來；手臂還在出力就請使用者先放鬆。"""

    def __init__(self, app: Callable, session: Session):
        self.app = app
        self.session = session

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "POST" and scope["path"] in HARDWARE:
            with self.session.lock:
                real = self.session.mode != "off" and not self.session.virtual
                if real and self.session.mode != "idle":
                    text = "手臂還在出力或動作中。先按「停止」，扶住手臂再按「放鬆」。"
                    # LeLab 的推論頁看狀態碼，其他頁看 success
                    response = JSONResponse(
                        {"success": False, "message": text, "detail": text},
                        status_code=409 if scope["path"] == "/start-inference" else 200,
                    )
                    await response(scope, receive, send)
                    return
                if real:
                    self.session.detach()
        await self.app(scope, receive, send)
