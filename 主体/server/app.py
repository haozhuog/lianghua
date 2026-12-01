"""
FastAPI 应用工厂：
    uvicorn server.app:app            （开发态）
    desktop.py 内部调用 create_app()  （桌面态）
"""
import contextlib
import json
import os
import time
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers

from . import paths
from .api import all_routers
from .tasks import TaskManager

_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_MUTATING_METHODS = frozenset({"POST", "PUT", "DELETE", "PATCH"})
_SIMPLE_FORM_TYPES = frozenset({
    "application/x-www-form-urlencoded",
    "multipart/form-data",
    "text/plain",
})


def _extract_host(raw_host):
    s = (raw_host or "").strip()
    if not s or "@" in s or any(ch.isspace() for ch in s):
        return None
    try:
        host = urlsplit(f"//{s}").hostname
    except ValueError:
        return None
    return host.lower() if host else None


def _extract_origin_host(raw_url):
    s = (raw_url or "").strip()
    if not s or s.lower() == "null":
        return None
    try:
        host = urlsplit(s).hostname
    except ValueError:
        return None
    return host.lower() if host else None


class _LocalSecurityMiddleware:
    """本地服务 Host 与 CSRF 防护（拦截 DNS 重绑定、跨站表单与非 JSON 简单写请求）。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        client = scope.get("client")
        client_host = client[0] if client else None

        host = _extract_host(headers.get("host"))
        is_testclient = (host == "testserver" and client_host == "testclient")
        if not is_testclient and host not in _LOCAL_HOSTS:
            resp = JSONResponse({"detail": "Forbidden host"}, status_code=403)
            await resp(scope, receive, send)
            return

        sec_fetch_site = (headers.get("sec-fetch-site") or "").strip().lower()
        if sec_fetch_site == "cross-site":
            resp = JSONResponse({"detail": "Forbidden cross-site request"}, status_code=403)
            await resp(scope, receive, send)
            return

        origin = headers.get("origin")
        if origin is not None:
            oh = _extract_origin_host(origin)
            if oh not in _LOCAL_HOSTS:
                resp = JSONResponse({"detail": "Forbidden origin"}, status_code=403)
                await resp(scope, receive, send)
                return

        method = (scope.get("method") or "GET").upper()
        if method in _MUTATING_METHODS:
            if origin is None:
                referer = headers.get("referer")
                if referer is not None:
                    rh = _extract_origin_host(referer)
                    if rh not in _LOCAL_HOSTS:
                        resp = JSONResponse({"detail": "Forbidden referer"}, status_code=403)
                        await resp(scope, receive, send)
                        return

            ctype = (headers.get("content-type") or "").split(";", 1)[0].strip().lower()
            if ctype in _SIMPLE_FORM_TYPES:
                resp = JSONResponse({"detail": "Forbidden content-type"}, status_code=403)
                await resp(scope, receive, send)
                return
            has_xhr = bool((headers.get("x-requested-with") or "").strip())
            if ctype != "application/json" and not has_xhr:
                resp = JSONResponse({"detail": "CSRF protection: JSON or X-Requested-With required"}, status_code=403)
                await resp(scope, receive, send)
                return

        await self.app(scope, receive, send)


def write_port_file(port):
    if not port:
        return None
    p = paths.port_file()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = f"{p}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"port": port, "pid": os.getpid(), "time": time.time()}, f)
    os.replace(tmp, p)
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
    app.add_middleware(_LocalSecurityMiddleware)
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


_DEFAULT_APP = None


def __getattr__(name):
    """按需延迟创建 ASGI 实例（兼容 `uvicorn server.app:app`，避免 desktop.py 重复构造）。"""
    global _DEFAULT_APP
    if name == "app":
        if _DEFAULT_APP is None:
            _DEFAULT_APP = create_app()
        return _DEFAULT_APP
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
