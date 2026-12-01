import re

from fastapi import APIRouter, Body, HTTPException, Request

from .. import scheduler, services
from .common import ok
from core import backup as bk

router = APIRouter(prefix="/api", tags=["backup"])


@router.get("/backup")
def list_backup():
    return {"snapshots": bk.list_snapshots(), "dir": str(bk.backup_dir()),
            "keep_latest": bk.KEEP_LATEST}


@router.post("/backup")
def create_backup(request: Request, body: dict = Body(default=None)):
    from .common import start_task

    note = str((body or {}).get("note") or "").strip()
    return start_task(request, "backup_create", {"note": note}, f"备份 {note}".strip()).snapshot()


def _safe_name(name):
    name = str(name or "").strip()
    if ("/" in name or "\\" in name or ".." in name or "\x00" in name
            or not re.match(bk.NAME_RE, name)):
        raise HTTPException(400, f"非法快照名: {name}")
    bdir = bk.backup_dir().resolve()
    p = (bdir / name).resolve()
    if p.parent != bdir:
        raise HTTPException(400, f"非法快照名: {name}")
    if not p.is_file():
        raise HTTPException(404, f"快照不存在: {name}")
    return p


@router.post("/backup/{name}/restore")
def restore_backup(request: Request, name: str, body: dict = Body(default=None)):
    from .common import start_task

    p = _safe_name(name)
    body = body or {}
    if body.get("confirm") is not True:
        raise HTTPException(400, "回档需要 confirm=true（前端二次确认）")
    return start_task(request, "backup_restore", {"path": str(p),
                                                  "code_only": bool(body.get("code_only"))},
                      f"回档 {name}").snapshot()


@router.delete("/backup/{name}")
def delete_backup(name: str):
    p = _safe_name(name)
    n = bk.delete_snapshots([p])
    if n == 0:
        raise HTTPException(400, "删除失败（只能删除备份目录下的直接子文件）")
    return ok(deleted=n, snapshots=bk.list_snapshots())


@router.get("/backup/{name}")
def view_backup(name: str):
    p = _safe_name(name)
    return bk.view_snapshot(str(p), log=lambda *_: None)


@router.get("/git/status")
def git_status():
    return services.git_status()


@router.post("/git/commit")
def git_commit(request: Request, body: dict = Body(...)):
    from .common import start_task

    msg = str(body.get("message", "")).strip()
    if not msg:
        raise HTTPException(400, "提交说明不能为空")
    return start_task(request, "git_commit", {"message": msg}, "Git 提交").snapshot()


@router.get("/scheduler")
def get_scheduler():
    return scheduler.query()


@router.post("/scheduler")
def post_scheduler(body: dict = Body(default=None)):
    if not scheduler.supported():
        raise HTTPException(400, "当前平台不支持计划任务（可用「保存安装指引」手动配置）")
    time_str = str((body or {}).get("time") or "").strip() or None
    try:
        ok_, msg = scheduler.register(time_str)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if not ok_:
        raise HTTPException(400, msg)
    return ok(message=msg, scheduler=scheduler.query())


@router.get("/scheduler/hint")
def scheduler_hint():
    """跨平台安装指引（E-60）：非 Windows 返回 crontab 一行 + 安装命令"""
    return scheduler.install_hint()


@router.delete("/scheduler")
def delete_scheduler():
    if not scheduler.supported():
        raise HTTPException(400, "当前平台不支持计划任务（可用「保存安装指引」手动配置）")
    ok_, msg = scheduler.delete()
    if not ok_:
        raise HTTPException(400, msg)
    return ok(message=msg, scheduler=scheduler.query())


@router.post("/scheduler/run-now")
def run_daily_now(request: Request):
    from .common import start_task

    return start_task(request, "daily", label="立即执行每日流程").snapshot()
