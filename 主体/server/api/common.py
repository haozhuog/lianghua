from fastapi import HTTPException

TERMINAL = ("done", "error", "cancelled")


def tm(request):
    return request.app.state.tasks


def get_task(request, task_id):
    task = tm(request).get(task_id)
    if not task:
        raise HTTPException(404, f"任务不存在: {task_id}")
    return task


def start_task(request, job, args=None, label=None):
    from .. import job as jobmod

    if job not in jobmod.JOBS:
        raise HTTPException(400, f"未知任务类型: {job}")
    try:
        return tm(request).create(job, args or {}, label)
    except Exception as e:  # TaskBusy
        raise HTTPException(409, str(e))


def ok(**kw):
    return {"ok": True, **kw}
