import io
import json
import os
import sys
import time
import types

import pytest

import core
import server.job as job
from server import paths
from server.job import JobContext, _Tee
from server.tasks import PROGRESS_RE, Task, TaskBusy, TaskManager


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


def test_tee_without_console():
    buf = io.StringIO()
    tee = _Tee(None, buf)
    tee.write("hello\n")
    tee.flush()
    assert buf.getvalue() == "hello\n"
    assert tee.isatty() is False


def test_daily_job_and_main_without_console(tmp_path, monkeypatch):
    monkeypatch.setattr(job.cfg, "CACHE_DIR", str(tmp_path))
    for name in ("job_fetch_data", "job_strategy2", "job_forward_fill", "job_holdings_check"):
        monkeypatch.setattr(job, name, lambda c, _a: c.result({"ok": True}))
    monkeypatch.setattr(core, "notifier", types.SimpleNamespace(
        send_pushplus_html=lambda *_a, **_k: None), raising=False)

    old_out, old_err = sys.stdout, sys.stderr
    try:
        sys.stdout = sys.stderr = None
        ctx = JobContext()
        job.job_daily(ctx, {})
        assert ctx.results[-1]["ok"] is True
        assert list(tmp_path.glob("daily_run_*.log"))

        monkeypatch.setitem(job.JOBS, "fake_no_console",
                            lambda c, _a: c.result({"ok": False, "message": "无控制台失败"}))
        assert job.main(["--job", "fake_no_console"]) == 1
    finally:
        sys.stdout, sys.stderr = old_out, old_err
    assert (tmp_path / "job_console.log").is_file()


def test_daily_marks_child_result_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(job.cfg, "CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(job, "job_fetch_data",
                        lambda c, _a: c.result({"ok": False, "message": "1 只抓取失败"}))
    for name in ("job_strategy2", "job_forward_fill", "job_holdings_check"):
        monkeypatch.setattr(job, name, lambda c, _a: c.result({"ok": True}))
    sent = []
    monkeypatch.setattr(core, "notifier", types.SimpleNamespace(
        send_pushplus_html=lambda html, **_k: sent.append(html)), raising=False)

    ctx = JobContext()
    job.job_daily(ctx, {})
    assert ctx.failed is True
    assert ctx.results[-1]["ok"] is False
    assert any("fetch_data" in item for item in ctx.results[-1]["failed"])
    assert sent and "每日任务失败" in sent[0]


def test_job_failure_is_sticky_and_main_returns_error(monkeypatch, capsys):
    ctx = JobContext()
    ctx.result({"ok": False, "message": "推送失败"})
    ctx.result({"ok": True})
    assert ctx.failed is True
    assert ctx.failure == "推送失败"
    assert len(ctx.results) == 2

    monkeypatch.setitem(job.JOBS, "fake_fail",
                        lambda c, _a: c.result({"ok": False, "message": "子任务失败"}))
    assert job.main(["--job", "fake_fail"]) == 1
    out = capsys.readouterr().out
    assert '"type": "error"' in out and "子任务失败" in out


def test_strategy2_push_failure_marks_result_failed(monkeypatch):
    fake_dp = types.SimpleNamespace(
        load_all_clean=lambda: {"510300": object()},
        clean_qfq_cache=lambda *_a, **_k: None)
    fake_strategy2 = types.SimpleNamespace(
        EXCLUDE_CODES=set(),
        analyze_all=lambda _d: ([{"code": "510300"}], 50.0, 60.0))
    fake_pool = types.SimpleNamespace(
        dedup_similar=lambda results, _f: results,
        split_pools=lambda *_a, **_k: ([{"code": "510300"}], []))
    fake_report = types.SimpleNamespace(
        get_etf_name=lambda _c: "沪深300",
        enrich=lambda r, _d, _t: {**r, "_name": "沪深300"},
        print_pools=lambda *_a, **_k: None,
        save_push_cache=lambda *_a, **_k: None,
        push=lambda *_a, **_k: (False, "token 无效"))
    fake_history = types.SimpleNamespace(record_today=lambda *_a, **_k: None)
    fake_forward = types.SimpleNamespace(record=lambda *_a, **_k: (1, "ok"))
    monkeypatch.setattr(core, "data_processor", fake_dp, raising=False)
    monkeypatch.setattr(core, "strategy2", fake_strategy2, raising=False)
    monkeypatch.setattr(core, "pool_manager", fake_pool, raising=False)
    monkeypatch.setattr(core, "report", fake_report, raising=False)
    monkeypatch.setattr(core, "signal_history", fake_history, raising=False)
    monkeypatch.setattr(core, "forward_log", fake_forward, raising=False)

    ctx = JobContext()
    job.job_strategy2(ctx, {"push": True})
    assert ctx.failed is True
    assert ctx.results[-1]["ok"] is False
    assert ctx.results[-1]["pushed"] is False
    assert "推送失败" in ctx.failure and "token 无效" in ctx.failure


def test_fetch_data_reports_partial_failure(monkeypatch):
    fake = types.SimpleNamespace(update_data=lambda: {
        "ok": False, "failed": ["510300"], "success": 2, "raw_saved": 0, "stale": 0})
    spec = types.SimpleNamespace(loader=types.SimpleNamespace(exec_module=lambda _m: None))
    monkeypatch.setattr(job.importlib.util, "spec_from_file_location", lambda *_a: spec)
    monkeypatch.setattr(job.importlib.util, "module_from_spec", lambda _s: fake)
    monkeypatch.setattr(job, "_count_local", lambda: 3)

    ctx = JobContext()
    job.job_fetch_data(ctx, {})
    assert ctx.failed is True
    assert ctx.results[-1]["ok"] is False
    assert ctx.results[-1]["failed"] == ["510300"]
    assert "1 只抓取失败" in ctx.failure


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


def test_cancel_before_process_start(monkeypatch):
    tm = TaskManager()
    t = Task("clear_data")
    t._cancel_requested = True
    tm._tasks[t.id] = t
    tm._running = t
    called = []

    def forbidden(*_a, **_k):
        called.append(True)
        raise AssertionError("取消后不应启动子进程")

    monkeypatch.setattr("server.tasks.subprocess.Popen", forbidden)
    tm._run(t)
    assert not called
    assert t.state == "cancelled"
    assert tm.current() is None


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
    assert "event: end\ndata: " in text
    end_payload = json.loads(text.rstrip().split("event: end\ndata: ", 1)[1])
    assert end_payload["state"] == "done" and end_payload["returncode"] == 0
    datas = [json.loads(l[6:]) for l in text.splitlines()
             if l.startswith("data: ") and not l.startswith("data: {\"state\"")]
    assert any(e["type"] == "progress" and e["data"]["i"] == 2 for e in datas)
    assert any(e["type"] == "result" for e in datas)
    ids = [l for l in text.splitlines() if l.startswith("id: ")]
    assert ids == sorted(ids, key=lambda s: int(s[4:]))

    mid = datas[1]["seq"]
    text2 = ""
    with client.stream("GET", f"/api/tasks/{tid}/events",
                       headers={"Last-Event-ID": str(mid)}) as resp:
        assert resp.status_code == 200
        for chunk in resp.iter_bytes():
            text2 += chunk.decode("utf-8")
    datas2 = [json.loads(l[6:]) for l in text2.splitlines()
              if l.startswith("data: ") and not l.startswith("data: {\"state\"")]
    assert datas2 and all(e["seq"] > mid for e in datas2)
    assert "event: end\ndata: " in text2

    assert client.get("/api/tasks").json()["tasks"][0]["id"] == tid
    assert client.get(f"/api/tasks/{tid}?logs=1").json()["logs"]
    assert client.post(f"/api/tasks/{tid}/cancel", json={}).json()["ok"] is False
    assert client.get("/api/tasks/zzz").status_code == 404


def test_task_api_busy_returns_409(client, fake_cmd):
    fake_cmd(SLOW_JOB)
    r = client.post("/api/tasks", json={"job": "watch_loop"})
    assert r.status_code == 200
    time.sleep(0.3)
    assert client.post("/api/tasks", json={"job": "holdings_check"}).status_code == 409
    client.post(f"/api/tasks/{r.json()['id']}/cancel", json={})
    wait_terminal(client.app.state.tasks.get(r.json()["id"]))
