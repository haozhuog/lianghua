from fastapi import APIRouter, Body, HTTPException, Request

from .. import services
from .common import ok, start_task

router = APIRouter(prefix="/api", tags=["data"])


@router.get("/data/status")
def data_status():
    return services.data_status()


@router.get("/data/cache")
def data_cache():
    return services.cache_info()


@router.get("/data/tree")
def data_tree():
    return services.tree_info()


@router.get("/kline")
def kline(code: str, days: int = 120, plan: bool = True):
    code = code.strip()
    if not code:
        raise HTTPException(400, "缺少 code")
    d = services.kline(code, days=days, plan=plan)
    if d is None:
        raise HTTPException(404, f"没有 {code} 的本地数据")
    return d


@router.post("/data/clear-cache")
def clear_cache(request: Request):
    return start_task(request, "clear_cache", label="清空缓存").snapshot()


@router.post("/data/clear-data")
def clear_data(request: Request, body: dict = Body(...)):
    if body.get("confirm") is not True:
        raise HTTPException(400, "清空数据需要 confirm=true（前端二次确认）")
    return start_task(request, "clear_data", label="清空数据").snapshot()
