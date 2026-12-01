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
    def _append_event_locked(self, type_, data):
        self._seq += 1
        ev = {"seq": self._seq, "ts": round(time.time(), 3), "type": type_, "data": data}
        self.events.append(ev)
        return ev, list(self._subs)

    def _emit(self, type_, data):
        with self._lock:
            ev, subs = self._append_event_locked(type_, data)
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
        with self._lock:
            self.logs.append(line)
            ev, subs = self._append_event_locked("log", {"line": line})
        for q in subs:
            self._put(q, ev)

    def _snapshot_unlocked(self, include_logs=False):
        d = {
            "id": self.id, "job": self.job, "label": self.label, "args": dict(self.args),
            "state": self.state, "progress": dict(self.progress), "phase": self.phase,
            "result": self.result, "error": self.error, "returncode": self.returncode,
            "created_at": self.created_at, "started_at": self.started_at,
            "finished_at": self.finished_at, "seq": self._seq,
        }
        if include_logs:
            d["logs"] = list(self.logs)
        return d

    def snapshot(self, include_logs=False):
        with self._lock:
            return self._snapshot_unlocked(include_logs=include_logs)

    def events_since(self, last_seq=0):
        with self._lock:
            evs = [ev for ev in self.events if ev["seq"] > last_seq]
            state = self.state
        return evs, state

    def current_state(self):
        with self._lock:
            return self.state

    # ---- 订阅（SSE）----
    def subscribe(self, q=None):
        """注册一个订阅队列（默认为线程安全的 queue.Queue；SSE 传入 asyncio 桥接对象）"""
        q = q if q is not None else queue.Queue(maxsize=1000)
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
        from . import job as jobmod

        # E-58：peek_job_lock 会开锁文件，属于文件 IO，不能放在 self._lock 里做
        exempt = job in getattr(jobmod, "LOCK_EXEMPT_JOBS", ())
        with self._lock:
            if self._running is not None:
                raise TaskBusy(self._running)
        if not exempt and jobmod.peek_job_lock():
            raise RuntimeError("外部计划任务或后台作业正在运行，请稍后重试")
        with self._lock:
            if self._running is not None:
                raise TaskBusy(self._running)
            if not exempt and jobmod.peek_job_lock():
                raise RuntimeError("外部计划任务或后台作业正在运行，请稍后重试")
            t = Task(job, args, label)
            self._tasks[t.id] = t
            self._running = t
            while len(self._tasks) > self.max_history:
                self._tasks.popitem(last=False)
        t._emit("state", t.snapshot())
        try:
            threading.Thread(target=self._run, args=(t,), name=f"task-{t.id}", daemon=True).start()
        except Exception as e:
            with self._lock:
                if self._running is t:
                    self._running = None
            t._set_state("error", error=f"启动任务线程失败: {e}")
            raise
        return t

    @staticmethod
    def _terminate_proc(proc):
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
                try:
                    if proc.stdout is not None:
                        proc.stdout.close()
                except Exception:
                    pass

        threading.Thread(target=_kill, daemon=True).start()

    def cancel(self, task_id):
        t = self.get(task_id)
        if t is None:
            return None
        with t._lock:
            if t.state not in ACTIVE_STATES:
                return t._snapshot_unlocked()
            t._cancel_requested = True
            proc = t._proc
            snap = t._snapshot_unlocked()
        if proc is not None:
            self._terminate_proc(proc)
        return snap

    # ---- 执行 ----
    def shutdown(self):
        """服务退出：取消正在跑的任务"""
        t = self.current()
        if t is not None:
            self.cancel(t.id)

    def _run(self, task):
        with task._lock:
            if task._cancel_requested:
                now = time.time()
                task.state = "cancelled"
                task.started_at = now
                task.finished_at = now
                task.logs.append("[task] 已取消")
                ev1, subs1 = task._append_event_locked("log", {"line": "[task] 已取消"})
                ev2, subs2 = task._append_event_locked("state", task._snapshot_unlocked())
                early_cancel = True
            else:
                task.state = "running"
                task.started_at = time.time()
                ev1, subs1 = task._append_event_locked("state", task._snapshot_unlocked())
                ev2, subs2 = None, []
                early_cancel = False
        for q in subs1:
            task._put(q, ev1)
        if ev2 is not None:
            for q in subs2:
                task._put(q, ev2)
        if early_cancel:
            self._finish(task)
            return

        try:
            proc = subprocess.Popen(
                paths.job_command(task.job, task.args),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, cwd=paths.job_cwd(), env=paths.job_env(),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if _is_win() else 0,
            )
        except Exception as e:
            err_msg = f"启动失败: {e}"
            with task._lock:
                task.state = "error"
                task.error = err_msg
                task.finished_at = time.time()
                task.logs.append(err_msg)
                ev_log, subs_log = task._append_event_locked("log", {"line": err_msg})
                ev_st, subs_st = task._append_event_locked("state", task._snapshot_unlocked())
            for q in subs_log:
                task._put(q, ev_log)
            for q in subs_st:
                task._put(q, ev_st)
            self._finish(task)
            return

        with task._lock:
            task._proc = proc
            cancel_now = task._cancel_requested
        if cancel_now:
            self._terminate_proc(proc)
        try:
            for raw in proc.stdout:
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if line:
                    self._handle_line(task, line)
        except Exception as e:
            task.log(f"[task] 读取输出中断: {e}")
        finally:
            # E-57：子进程/孙进程若继承了 stdout，等待退出期间管道可能一直不关；
            # 主动关闭读端，避免 for 循环与后续任务被永久阻塞。
            try:
                if proc.stdout is not None:
                    proc.stdout.close()
            except Exception:
                pass
        rc = proc.wait()
        with task._lock:
            task.returncode = rc
            task.finished_at = time.time()
            ev_log = None
            subs_log = []
            if task._cancel_requested:
                task.state = "cancelled"
                task.logs.append("[task] 已取消")
                ev_log, subs_log = task._append_event_locked("log", {"line": "[task] 已取消"})
            elif rc == 0:
                task.state = "done"
            else:
                task.state = "error"
                if not task.error:
                    task.error = f"进程退出码 {rc}"
            ev_st, subs_st = task._append_event_locked("state", task._snapshot_unlocked())
        if ev_log is not None:
            for q in subs_log:
                task._put(q, ev_log)
        for q in subs_st:
            task._put(q, ev_st)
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
            with task._lock:
                if type_ == "progress" and isinstance(data, dict):
                    task.progress = {"i": int(data.get("i") or 0), "n": int(data.get("n") or 0),
                                     "code": str(data.get("code") or "")}
                elif type_ == "phase":
                    task.phase = data
                elif type_ == "result":
                    task.result = data
                elif type_ == "error":
                    task.error = (data or {}).get("message") if isinstance(data, dict) else str(data)
                ev_out, subs = task._append_event_locked(type_, data)
            for q in subs:
                task._put(q, ev_out)
            return
        m = PROGRESS_RE.match(line)
        if m:
            with task._lock:
                task.progress = {"i": int(m.group(1)), "n": int(m.group(2)), "code": m.group(3).strip()}
                ev_out, subs = task._append_event_locked("progress", dict(task.progress))
            for q in subs:
                task._put(q, ev_out)
            return
        task.log(line)


def _is_win():
    import sys
    return sys.platform == "win32"
