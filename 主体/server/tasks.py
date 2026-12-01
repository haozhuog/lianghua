"""
TaskManager：把 job 放到子进程里跑，逐行读 stdout → 任务对象（环形日志 + 事件缓冲 + SSE 订阅）

- 同时只跑一个 job（互斥），只读 API 不受影响
- 协议解析见 server/job.py：@@PROGRESS / @@EVENT / 普通日志
- SSE 断线重连：订阅后先回放缓冲事件（按 seq 去重），再转实时
"""
import collections
import json
import queue
import re
import subprocess
import threading
import time
import uuid

from . import paths

PROGRESS_RE = re.compile(r"^@@PROGRESS\s+(\d+)\s*/\s*(\d+)\s*(.*)$")
ACTIVE_STATES = ("queued", "running")


class TaskBusy(RuntimeError):
    """已有 job 在跑"""

    def __init__(self, task):
        super().__init__(f"任务 {task.job}（{task.id}）正在运行")
        self.task = task


class Task:
    def __init__(self, job, args=None, label=None):
        self.id = uuid.uuid4().hex[:12]
        self.job = job
        self.args = args or {}
        self.label = label or job
        self.state = "queued"
        self.progress = {"i": 0, "n": 0, "code": ""}
        self.phase = None
        self.logs = collections.deque(maxlen=3000)
        self.events = collections.deque(maxlen=2000)
        self.result = None
        self.error = None
        self.returncode = None
        self.created_at = time.time()
        self.started_at = None
        self.finished_at = None
        self._seq = 0
        self._subs = []
        self._lock = threading.Lock()
        self._proc = None
        self._cancel_requested = False

    # ---- 事件 ----
    def _emit(self, type_, data):
        with self._lock:
            self._seq += 1
            ev = {"seq": self._seq, "ts": round(time.time(), 3), "type": type_, "data": data}
            self.events.append(ev)
            subs = list(self._subs)
        for q in subs:
            self._put(q, ev)

    @staticmethod
    def _put(q, ev):
        while True:
            try:
                q.put_nowait(ev)
                return
            except queue.Full:
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass

    def log(self, line):
        self.logs.append(line)
        self._emit("log", {"line": line})

    def snapshot(self, include_logs=False):
        d = {
            "id": self.id, "job": self.job, "label": self.label, "args": self.args,
            "state": self.state, "progress": self.progress, "phase": self.phase,
            "result": self.result, "error": self.error, "returncode": self.returncode,
            "created_at": self.created_at, "started_at": self.started_at,
            "finished_at": self.finished_at, "seq": self._seq,
        }
        if include_logs:
            d["logs"] = list(self.logs)
        return d

    # ---- 订阅（SSE）----
    def subscribe(self):
        q = queue.Queue(maxsize=1000)
        with self._lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q):
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)

    def _close_subs(self):
        with self._lock:
            subs, self._subs = list(self._subs), []
        for q in subs:
            self._put(q, None)


class TaskManager:
    def __init__(self, max_history=60):
        self._tasks = collections.OrderedDict()
        self._lock = threading.Lock()
        self._running = None
        self.max_history = max_history

    # ---- 查询 ----
    def get(self, task_id):
        with self._lock:
            t = self._tasks.get(task_id)
        return t

    def current(self):
        with self._lock:
            t = self._running
        return t

    def list(self, limit=50):
        with self._lock:
            items = list(self._tasks.values())
        return [t.snapshot() for t in items[-limit:][::-1]]

    def create(self, job, args=None, label=None):
        with self._lock:
            if self._running is not None:
                raise TaskBusy(self._running)
            t = Task(job, args, label)
            self._tasks[t.id] = t
            self._running = t
            while len(self._tasks) > self.max_history:
                self._tasks.popitem(last=False)
        t._emit("state", t.snapshot())
        threading.Thread(target=self._run, args=(t,), name=f"task-{t.id}", daemon=True).start()
        return t

    def cancel(self, task_id):
        t = self.get(task_id)
        if t is None:
            return None
        if t.state not in ACTIVE_STATES:
            return t.snapshot()
        t._cancel_requested = True
        proc = t._proc
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass

            def _kill():
                try:
                    proc.wait(timeout=5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass

            threading.Thread(target=_kill, daemon=True).start()
        return t.snapshot()

    # ---- 执行 ----
    def shutdown(self):
        """服务退出：取消正在跑的任务"""
        t = self.current()
        if t is not None:
            self.cancel(t.id)

    def _run(self, task):
        if task._cancel_requested:
            task.state = "cancelled"
            task.started_at = time.time()
            task.finished_at = time.time()
            task.log("[task] 已取消")
            task._emit("state", task.snapshot())
            self._finish(task)
            return
        task.state = "running"
        task.started_at = time.time()
        task._emit("state", task.snapshot())
        try:
            proc = subprocess.Popen(
                paths.job_command(task.job, task.args),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, cwd=paths.job_cwd(), env=paths.job_env(),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if _is_win() else 0,
            )
        except Exception as e:
            task.state = "error"
            task.error = f"启动失败: {e}"
            task.log(task.error)
            task.finished_at = time.time()
            task._emit("state", task.snapshot())
            self._finish(task)
            return
        task._proc = proc
        if task._cancel_requested:
            try:
                proc.terminate()
            except Exception:
                pass
        try:
            for raw in proc.stdout:
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if line:
                    self._handle_line(task, line)
        except Exception as e:
            task.log(f"[task] 读取输出中断: {e}")
        rc = proc.wait()
        task.returncode = rc
        task.finished_at = time.time()
        if task._cancel_requested:
            task.state = "cancelled"
            task.log("[task] 已取消")
        elif rc == 0:
            task.state = "done"
        else:
            task.state = "error"
            if not task.error:
                task.error = f"进程退出码 {rc}"
        task._emit("state", task.snapshot())
        self._finish(task)

    def _finish(self, task):
        task._close_subs()
        with self._lock:
            if self._running is task:
                self._running = None

    @staticmethod
    def _handle_line(task, line):
        if line.startswith("@@EVENT "):
            try:
                ev = json.loads(line[8:])
                type_ = ev.get("type") or "event"
                data = ev.get("data")
            except Exception:
                task.log(line)
                return
            if type_ == "state":
                return  # state 只由 TaskManager 自己发，忽略子进程伪造
            if type_ == "progress" and isinstance(data, dict):
                task.progress = {"i": int(data.get("i") or 0), "n": int(data.get("n") or 0),
                                 "code": str(data.get("code") or "")}
            elif type_ == "phase":
                task.phase = data
            elif type_ == "result":
                task.result = data
            elif type_ == "error":
                task.error = (data or {}).get("message") if isinstance(data, dict) else str(data)
            task._emit(type_, data)
            return
        m = PROGRESS_RE.match(line)
        if m:
            task.progress = {"i": int(m.group(1)), "n": int(m.group(2)), "code": m.group(3).strip()}
            task._emit("progress", task.progress)
            return
        task.log(line)


def _is_win():
    import sys
    return sys.platform == "win32"
