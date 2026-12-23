"""把手臂工作室加到 LeLab 的伺服器上：/studio/ 是我們的畫面，/ 是完整的 LeLab。"""

from __future__ import annotations

from pathlib import Path

from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from lelab.server import app
from starlette.routing import Mount
from starlette.staticfiles import StaticFiles

from .api import Hub, make_router
from .interlock import ShareArms
from .log import logger
from .motions import MotionStore
from .session import Session


def _model_dir() -> Path | None:
    """官方的 SO-101 3D 模型，跟著 LeLab 一起安裝；開發時直接用原始檔。"""
    import frontend

    root = Path(frontend.__file__).parent
    return next((d for d in (root / "dist/so-101-urdf", root / "public/so-101-urdf") if d.is_dir()), None)


UI_DIST = Path(__file__).parent / "ui_dist"

store = MotionStore()
session = Session(store)
hub = Hub(session)


def _install() -> None:
    # LeLab 把自己的畫面掛在 "/"，會接走所有沒對到的網址，所以我們的路由要排在它前面。
    routes = app.router.routes
    tail = [r for r in routes if isinstance(r, Mount) and r.path == ""]
    for route in tail:
        routes.remove(route)

    app.include_router(make_router(hub, store))

    @app.get("/studio", include_in_schema=False)
    def studio_redirect():
        return RedirectResponse("/studio/")

    if model := _model_dir():
        app.mount("/studio-model", StaticFiles(directory=model), name="studio-model")
    else:
        logger.warning("SO-101 3D model not found in the LeLab package")

    if (UI_DIST / "index.html").is_file():

        @app.get("/studio/", include_in_schema=False)
        def studio_page():
            # 更新版本後不要拿到瀏覽器快取的舊畫面
            return FileResponse(UI_DIST / "index.html", headers={"Cache-Control": "no-cache"})

        app.mount("/studio", StaticFiles(directory=UI_DIST), name="studio")
    else:
        logger.warning("%s not found; build it with `npm run build` in arm-studio/ui", UI_DIST)

        @app.get("/studio/", include_in_schema=False)
        def studio_missing():
            return JSONResponse({"detail": "arm-studio UI is not built"}, status_code=503)

    routes.extend(tail)
    app.add_middleware(ShareArms, session=session)
    app.router.on_startup.append(session.start)
    app.router.on_shutdown.insert(0, session.shutdown)


_install()
