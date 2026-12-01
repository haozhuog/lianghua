"""
FastAPI 应用工厂：
    uvicorn server.app:app            （开发态）
    desktop.py 内部调用 create_app()  （桌面态）
"""
import contextlib
import json
import os
import time

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import paths
from .api import all_routers
from .tasks import TaskManager


def write_port_file(port):
    if not port:
        return None
    p = paths.port_file()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump({"port": port, "pid": os.getpid(), "time": time.time()}, f)
    return p


def read_port_file():
    p = paths.port_file()
    try:
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
        return int(d["port"])
    except Exception:
        return None


def remove_port_file():
    try:
        os.remove(paths.port_file())
    except OSError:
        pass


def create_app(static_dir=None):
    version = (paths.version_info() or {}).get("version") or "dev"
    app = FastAPI(title="量化面板", version=version, docs_url=None, redoc_url=None,
                  openapi_url=None)
    app.state.tasks = TaskManager()
    for r in all_routers():
        app.include_router(r)

    sd = static_dir or paths.static_dir()
    if os.path.isfile(os.path.join(sd, "index.html")):
        app.mount("/", StaticFiles(directory=sd, html=True), name="static")
    else:
        @app.get("/")
        def _index():
            return JSONResponse({
                "app": "量化面板", "hint": "前端静态页尚未构建：cd web && npm install && npm run build",
                "static_dir": sd, "api": "/api/health",
            })

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        write_port_file(_app.state.port)
        try:
            yield
        finally:
            remove_port_file()
            _app.state.tasks.shutdown()

    app.state.port = None
    app.router.lifespan_context = lifespan
    return app


app = create_app()
