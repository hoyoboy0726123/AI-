"""拍一張攝影機的照片，讓使用者認出哪一支是哪一支。"""

from __future__ import annotations

import threading

_one_at_a_time = threading.Lock()


def snapshot(index: int) -> bytes | None:
    import cv2
    from lelab.record import _platform_backend

    with _one_at_a_time:
        # 和錄製時用同一種開法，編號才對得起來
        cap = cv2.VideoCapture(index, int(_platform_backend().value))
        try:
            if not cap.isOpened():
                return None
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            frame = None
            for _ in range(8):  # 前幾張通常太暗
                ok, image = cap.read()
                if ok:
                    frame = image
            if frame is None:
                return None
            ok, jpeg = cv2.imencode(".jpg", frame)
            return jpeg.tobytes() if ok else None
        finally:
            cap.release()
