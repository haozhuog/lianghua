import json
import os
import sys
import time

import pytest

from server import paths
from server.job import JobContext
from server.tasks import PROGRESS_RE, TaskBusy, TaskManager


FAKE_JOB = r"""
import sys, time, json
print("普通日志行")
print("@@EVENT " + json.dumps({"type": "phase", "data": {"name": "抓取"}}, ensure_ascii=False))
print("@@PROGRESS 1/3 512670")
sys.stdout.flush(); time.sleep(0.05)
print("@@PROGRESS 2/3 159652")
sys.stdout.flush(); time.sleep(0.05)
print("@@PROGRESS 3/3 完成")
print("@@EVENT " + json.dumps({"type": "result", "data": {"ok": True, "n": 3}}))
print("done")
"""

SLOW_JOB = "import time; print('start', flush=True); time.sleep(30)"


def wait_terminal(task, timeout=10):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if task.state in ("done", "error", "cancelled"):
            return task
        time.sleep(0.02)
    raise AssertionError(f"task {task.id} 未在 {timeout}s 内结束，state={task.state}")


@pytest.fixture
def fake_cmd(monkeypatch):
    def _set(script):
        monkeypatch.setattr(paths, "job_command", lambda job, args: [sys.executable, "-c", script])
        monkeypatch.setattr(paths, "job_env", lambda: {**os.environ, "PYTHONIOENCODING": "utf-8"})
    return _set


def test_job_context_protocol(capsys):
    ctx = JobContext()
    ctx.progress(2, 5, "512670")
    ctx.phase("抓取")
    ctx.result({"ok": True})
    ctx.log("hello")
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "@@PROGRESS 2/5 512670"
    m = PROGRESS_RE.match(out[0])
    assert m and m.group(1) == "2" and m.group(3) == "512670"
    ev = json.loads(out[1][len("@@EVENT "):])
    assert ev == {"type": "phase", "data": {"name": "抓取"}}
    assert json.loads(out[2][len("@@EVENT "):]) == {"type": "result", "data": {"ok": True}}
    assert out[3] == "hello"


def test_task_manager_parses_progress_and_events(fake_cmd):
    fake_cmd(FAKE_JOB)
    tm = TaskManager()
    t = wait_terminal(tm.create("fetch_data", {}, "测试"))
    assert t.state == "done" and t.returncode == 0
    assert t.progress == {"i": 3, "n": 3, "code": "完成"}
    assert t.phase == {"name": "抓取"}
    assert t.result == {"ok": True, "n": 3}
    assert "普通日志行" in t.logs and "done" in t.logs
    types = [e["type"] for e in t.events]
    assert types[0] == "state" and types[-1] == "state"
    assert "progress" in types and "phase" in types and "result" in types
    seqs = [e["seq"] for e in t.events]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    snap = t.snapshot(include_logs=True)
    assert snap["state"] == "done" and snap["progress"]["i"] == 3 and snap["logs"]


def test_task_manager_mutex_and_cancel(fake_cmd):
    fake_cmd(SLOW_JOB)
    tm = TaskManager()
    t = tm.create("watch_loop", {}, "慢任务")
    time.sleep(0.3)
    assert t.state == "running"
    with pytest.raises(TaskBusy):
        tm.create("holdings_check", {}, "应被拒绝")
    tm.cancel(t.id)
    assert wait_terminal(t).state == "cancelled"
    fake_cmd("print('second', flush=True)")
    t2 = tm.create("holdings_check", {}, "第二个")
    assert wait_terminal(t2).state == "done"
    assert tm.cancel("nope") is None


def test_task_manager_error_exit(fake_cmd):
    fake_cmd("import sys; print('boom', file=sys.stderr); sys.exit(3)")
    tm = TaskManager()
    t = wait_terminal(tm.create("fetch_data", {}, "失败"))
    assert t.state == "error" and t.returncode == 3 and "进程退出码 3" in (t.error or "")
    assert "boom" in t.logs


def test_task_api_and_sse_replay(client, fake_cmd):
    fake_cmd(FAKE_JOB)
    r = client.post("/api/tasks", json={"job": "fetch_data", "label": "api"})
    assert r.status_code == 200, r.text
    tid = r.json()["id"]
    tm = client.app.state.tasks
    wait_terminal(tm.get(tid))
    assert client.post("/api/tasks", json={"job": "nope"}).status_code == 400

    text = ""
    with client.stream("GET", f"/api/tasks/{tid}/events") as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        for chunk in resp.iter_bytes():
            text += chunk.decode("utf-8")
    assert text.rstrip().endswith("event: end\ndata: {}")
    datas = [json.loads(l[6:]) for l in text.splitlines()
             if l.startswith("data: ") and l != "data: {}"]
    assert any(e["type"] == "progress" and e["data"]["i"] == 2 for e in datas)
    assert any(e["type"] == "result" for e in datas)
    ids = [l for l in text.splitlines() if l.startswith("id: ")]
    assert ids == sorted(ids, key=lambda s: int(s[4:]))

    assert client.get("/api/tasks").json()["tasks"][0]["id"] == tid
    assert client.get(f"/api/tasks/{tid}?logs=1").json()["logs"]
    assert client.post(f"/api/tasks/{tid}/cancel").json()["ok"] is False
    assert client.get("/api/tasks/zzz").status_code == 404


def test_task_api_busy_returns_409(client, fake_cmd):
    fake_cmd(SLOW_JOB)
    r = client.post("/api/tasks", json={"job": "watch_loop"})
    assert r.status_code == 200
    time.sleep(0.3)
    assert client.post("/api/tasks", json={"job": "holdings_check"}).status_code == 409
    client.post(f"/api/tasks/{r.json()['id']}/cancel")
    wait_terminal(client.app.state.tasks.get(r.json()["id"]))
