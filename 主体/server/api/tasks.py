import asyncio
import json

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import StreamingResponse

from .common import TERMINAL, get_task, tm

router = APIRouter(prefix="/api/tasks", tags=["tasks"])


class _AsyncQueueAdapter:
    """把 Task 的订阅队列桥接到 asyncio.Queue

    Task 的 _put 在子线程里调用 put_nowait，所以这里用 call_soon_threadsafe 转交事件循环。
    之前用 asyncio.to_thread(q.get, ...) 会在每个 SSE 连接上常驻占一个 anyio 工作线程（E-37）。
    """

    def __init__(self, queue: asyncio.Queue, loop):
        self._q = queue
        self._loop = loop

    def put_nowait(self, ev):
        try:
            self._loop.call_soon_threadsafe(self._put, ev)
        except RuntimeError:      # 事件循环已关闭（客户端断开）
            pass

    def _put(self, ev):
        # 队列满时优先丢弃旧日志，保证终态哨兵 None 或最新事件不会被悄悄丢掉
        if self._q.full():
            try:
                self._q.get_nowait()
            except asyncio.QueueEmpty:
                pass
        if ev is None:
            while self._q.full():
                try:
                    self._q.get_nowait()
                except asyncio.QueueEmpty:
                    break
        try:
            self._q.put_nowait(ev)
        except asyncio.QueueFull:
            pass

    def get_nowait(self):
        return self._q.get_nowait()


_CONFIRM_JOBS = frozenset({"clear_data", "backup_restore"})


@router.post("")
def create_task(request: Request, body: dict = Body(...)):
    job = str(body.get("job", "")).strip()
    if not job:
        raise HTTPException(400, "缺少 job")
    args = body.get("args") or {}
    if not isinstance(args, dict):
        raise HTTPException(400, "args 必须是对象")
    if job in _CONFIRM_JOBS and not (body.get("confirm") is True or args.get("confirm") is True):
        raise HTTPException(400, f"危险任务 {job} 需要 confirm: true")
    from .common import start_task

    return start_task(request, job, args, body.get("label")).snapshot(include_logs=True)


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

    def end_payload():
        snap = task.snapshot()
        return json.dumps({"state": snap.get("state"), "error": snap.get("error"),
                           "returncode": snap.get("returncode")}, ensure_ascii=False)

    async def gen():
        nonlocal last
        loop = asyncio.get_running_loop()
        aq: asyncio.Queue = asyncio.Queue(maxsize=1000)
        q = task.subscribe(_AsyncQueueAdapter(aq, loop))
        try:
            # 1) 先加锁拷贝缓冲回放（断线重连），已提前 subscribe 保证零漏事件
            evs, state = task.events_since(last)
            for ev in evs:
                if ev["seq"] <= last:
                    continue
                last = ev["seq"]
                yield fmt(ev)
            if state in TERMINAL:
                yield "event: end\ndata: %s\n\n" % end_payload()
                return
            # 2) 实时（心跳不再占用线程）
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(aq.get(), timeout=15)
                except asyncio.TimeoutError:
                    if task.current_state() in TERMINAL:
                        break
                    if await request.is_disconnected():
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
            # 结束前排空队列里还没吐完的尾部事件，避免与终态产生最后一条日志竞争
            while True:
                try:
                    ev = aq.get_nowait()
                except asyncio.QueueEmpty:
                    break
                if ev is None:
                    continue
                if ev["seq"] > last:
                    last = ev["seq"]
                    yield fmt(ev)
            if task.current_state() in TERMINAL:
                yield "event: end\ndata: %s\n\n" % end_payload()
        finally:
            task.unsubscribe(q)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no",
                 "Connection": "keep-alive"},
    )
