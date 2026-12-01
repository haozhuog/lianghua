import asyncio
import json
import queue

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import StreamingResponse

from .common import TERMINAL, get_task, tm

router = APIRouter(prefix="/api/tasks", tags=["tasks"])


@router.post("")
def create_task(request: Request, body: dict = Body(...)):
    job = str(body.get("job", "")).strip()
    if not job:
        raise HTTPException(400, "缺少 job")
    args = body.get("args") or {}
    if not isinstance(args, dict):
        raise HTTPException(400, "args 必须是对象")
    from .common import start_task

    try:
        return start_task(request, job, args, body.get("label")).snapshot(include_logs=True)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(400, str(e))


@router.get("")
def list_tasks(request: Request, limit: int = 50, current: bool = False):
    if current:
        cur = tm(request).current()
        return {"current": cur.snapshot(include_logs=True) if cur else None}
    return {"tasks": tm(request).list(limit)}


@router.get("/{task_id}")
def get_task_api(request: Request, task_id: str, logs: bool = False):
    return get_task(request, task_id).snapshot(include_logs=logs)


@router.post("/{task_id}/cancel")
def cancel_task(request: Request, task_id: str):
    task = get_task(request, task_id)
    cur_state = task.current_state()
    if cur_state in TERMINAL:
        return {"ok": False, "state": cur_state}
    ok = tm(request).cancel(task_id)
    if not ok:
        raise HTTPException(409, "无法取消")
    return {"ok": True}


@router.get("/{task_id}/events")
async def task_events(request: Request, task_id: str):
    task = get_task(request, task_id)
    try:
        last = max(0, int(request.headers.get("last-event-id", "0")))
    except (TypeError, ValueError):
        last = 0

    def fmt(ev):
        return f"id: {ev['seq']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"

    async def gen():
        nonlocal last
        q = task.subscribe()
        try:
            # 1) 先加锁拷贝缓冲回放（断线重连），已提前 subscribe 保证零漏事件
            evs, state = task.events_since(last)
            for ev in evs:
                if ev["seq"] <= last:
                    continue
                last = ev["seq"]
                yield fmt(ev)
            if state in TERMINAL:
                yield "event: end\ndata: {}\n\n"
                return
            # 2) 实时
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.to_thread(q.get, True, 15)
                except queue.Empty:
                    if task.current_state() in TERMINAL:
                        break
                    yield ": ping\n\n"
                    continue
                except Exception:
                    break
                if ev is None:
                    break
                if ev["seq"] <= last:
                    continue
                last = ev["seq"]
                yield fmt(ev)
            if task.current_state() in TERMINAL:
                yield "event: end\ndata: {}\n\n"
        finally:
            task.unsubscribe(q)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no",
                 "Connection": "keep-alive"},
    )
