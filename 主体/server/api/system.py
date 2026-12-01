import os

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse

from .. import paths, services

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/csrf")
def csrf(request: Request):
    """下发本次启动的 CSRF token（E-55）：前端启动时取一次，之后所有写请求带上"""
    return JSONResponse(
        {"csrf": getattr(request.app.state, "csrf_token", "")},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/health")
def health(request: Request):
    v = paths.version_info()
    cur = request.app.state.tasks.current()
    return {
        "ok": True, "version": v.get("version"), "sha": v.get("sha"),
        "pid": os.getpid(), "frozen": paths.is_frozen(),
        "static_ok": paths.static_ready(),
        "running": cur.snapshot() if cur else None,
    }


@router.get("/settings")
def get_settings():
    return services.get_settings()


@router.put("/settings")
def put_settings(patch: dict = Body(...)):
    try:
        return services.apply_settings(patch)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e)) from e


@router.post("/settings/open-folder")
def open_folder(body: dict = Body(...)):
    try:
        path = services.open_folder(str(body.get("target", "")))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"ok": True, "path": path}


@router.get("/selftest")
def selftest(net: bool = False):
    return services.selftest(net=net)
