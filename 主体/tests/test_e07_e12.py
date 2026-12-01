"""E-07 ~ E-12 回归测试：Task/SSE 并发与泄漏、跨进程互斥锁、按需持仓/并发盯盘、盯盘状态回滚及前端构建校验。"""
import asyncio
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pandas as pd
import pytest

from conftest import make_csv
from server import job, tasks


def test_e07_task_concurrency_and_sse_no_leak(home):
    t = tasks.Task("strategy2", {}, "并发测试")
    errors = []

    def writer():
        try:
            for i in range(400):
                t.log(f"line-{i}")
                if i % 5 == 0:
                    tasks.TaskManager._handle_line(t, f"@@PROGRESS {i}/400 510300")
        except Exception as e:
            errors.append(e)

    def reader():
        try:
            for _ in range(300):
                snap = t.snapshot(include_logs=True)
                evs, _state = t.events_since(0)
                assert isinstance(snap["logs"], list)
                assert isinstance(evs, list)
        except Exception as e:
            errors.append(e)

    w = threading.Thread(target=writer)
    r = threading.Thread(target=reader)
    w.start()
    r.start()
    w.join()
    r.join()
    assert not errors

    # 验证 SSE 端点在生成器未消费前关闭不会在 task._subs 残留订阅队列
    from server.api import tasks as api_tasks

    class DummyApp:
        state = SimpleNamespace(tasks=SimpleNamespace(get=lambda tid: t if tid == t.id else None))

    class DummyReq:
        app = DummyApp()
        headers = {}

        async def is_disconnected(self):
            return True

    async def _run_sse():
        resp = await api_tasks.task_events(DummyReq(), t.id)
        # 尚未消费 body_iterator 时，不应提前订阅
        assert len(t._subs) == 0
        # 读取首个事件后主动 aclose，finally 必须退订
        gen = resp.body_iterator
        chunk = await gen.__anext__()
        assert "data:" in chunk
        await gen.aclose()
        assert len(t._subs) == 0

    asyncio.run(_run_sse())


def test_e08_cross_process_job_lock_and_task_manager(home, client):
    root = pathlib.Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["QUANT_HOME"] = str(home)
    env["PYTHONPATH"] = os.pathsep.join([str(root / "main_body"), str(root)])

    ready_file = home / "lock_ready"
    release_file = home / "lock_release"

    holder_code = f"""
import pathlib, time
from server import job
ready = pathlib.Path({str(ready_file)!r})
rel = pathlib.Path({str(release_file)!r})
with job.job_process_lock("daily"):
    ready.write_text("1")
    for _ in range(100):
        if rel.exists():
            break
        time.sleep(0.05)
"""
    p1 = subprocess.Popen([sys.executable, "-c", holder_code], env=env)
    try:
        for _ in range(60):
            if ready_file.exists():
                break
            time.sleep(0.05)
        assert ready_file.exists()

        # 外部锁被持有时：peek_job_lock() 为 True；API 创建非豁免任务返回 409；watch_loop 仍允许
        assert job.peek_job_lock() is True
        r409 = client.post("/api/tasks", json={"job": "holdings_check"})
        assert r409.status_code == 409
        assert "外部计划任务" in r409.json()["detail"]

        # 另一进程非阻塞获取锁应立即失败；放行后应成功串行获取
        nonblock_code = """
from server import job
try:
    with job.job_process_lock("fetch_data", blocking=False):
        raise SystemExit(2)
except RuntimeError:
    raise SystemExit(0)
"""
        r_nb = subprocess.run([sys.executable, "-c", nonblock_code], env=env, timeout=10)
        assert r_nb.returncode == 0
    finally:
        release_file.write_text("1")
        p1.wait(timeout=10)

    assert job.peek_job_lock() is False
    # clear_cache 不得删除 .job.lock
    lock_path = pathlib.Path(job._job_lock_file())
    lock_path.write_text(" ", encoding="utf-8")
    ctx = job.JobContext()
    job.job_clear_cache(ctx, {})
    assert lock_path.exists()


def test_e09_holdings_lazy_load_and_watch_concurrent(home, client, monkeypatch):
    from core import data_processor as dp
    from core import holdings as hd
    from core import watcher

    etf_dir = home / "data" / "ETF"
    today_str = dt.date.today().strftime("%Y-%m-%d")
    rows = [(f"2026-01-{i:02d}", 1.0, 1.02, 0.99, 1.01, 1000) for i in range(1, 26)]
    rows.append((today_str, 1.01, 1.03, 1.00, 1.02, 1200))
    make_csv(etf_dir / "510300_沪深300.csv", rows)
    make_csv(etf_dir / "510500_中证500.csv", rows)

    assert hd.buy("510300", 1.0, 1000, day="2026-01-20", name="沪深300")[0]

    # 1) 证明 GET /api/holdings?check=true 绝不调用全库 load_all_clean()
    monkeypatch.setattr(dp, "load_all_clean", lambda: (_ for _ in ()).throw(AssertionError("should not load full universe")))
    res = client.get("/api/holdings?check=true")
    assert res.status_code == 200
    body = res.json()
    assert len(body["checks"]) == 1
    assert body["checks"][0]["code"] == "510300"

    # 2) 无持仓时不扫描 CSV
    assert hd.sell("510300", price=1.02, day=today_str)[0]
    res2 = client.get("/api/holdings?check=true")
    assert res2.status_code == 200
    assert res2.json()["checks"] == []

    # 3) GET /api/watch 并发抓取保持顺序、去重、容错
    seen_threads = set()
    df_sample = pd.DataFrame([
        {"时间": pd.Timestamp(f"{today_str} 09:35:00"), "开": 1.0, "高": 1.02, "低": 0.99, "收": 1.01, "量": 100.0, "额": 101.0},
        {"时间": pd.Timestamp(f"{today_str} 09:40:00"), "开": 1.01, "高": 1.03, "低": 1.00, "收": 1.02, "量": 120.0, "额": 122.4},
    ])

    def fake_refresh(code, days=2, tries=3, timeout=20):
        seen_threads.add(threading.get_ident())
        time.sleep(0.05)
        if code == "510500":
            raise RuntimeError("模拟超时")
        return df_sample.copy()

    monkeypatch.setattr(watcher, "refresh", fake_refresh)
    wr = client.get("/api/watch?codes=510300,510500,510300,159915")
    assert wr.status_code == 200
    items = wr.json()["items"]
    assert [x["code"] for x in items] == ["510300", "510500", "159915"]
    assert "模拟超时" in items[1]["error"]
    assert len(seen_threads) >= 2


def test_e10_watch_loop_single_initial_fetch_and_push_state_rollback(home, monkeypatch):
    from core import watcher

    now = dt.datetime.now()
    day_str = now.strftime("%Y-%m-%d")
    df_sample = pd.DataFrame([
        {"时间": pd.Timestamp(f"{day_str} 09:35:00"), "开": 1.0, "高": 1.02, "低": 0.99, "收": 1.05, "量": 100.0, "额": 105.0},
        {"时间": pd.Timestamp(f"{day_str} 09:40:00"), "开": 1.05, "高": 1.06, "低": 1.04, "收": 1.06, "量": 200.0, "额": 212.0},
    ])

    refresh_calls = []

    def fake_refresh(code, days=2, tries=3, timeout=20):
        refresh_calls.append(code)
        return df_sample.copy()

    monkeypatch.setattr(watcher, "refresh", fake_refresh)
    monkeypatch.setattr(watcher, "in_session", lambda _now=None: True)

    # 1) 推送失败时回滚 state 且不落盘 watch_state.json；第二轮推送成功才写入
    push_results = iter([(False, "网络错误"), (True, "ok")])
    pushed_count = {"n": 0}

    def fake_push(a, fired):
        pushed_count["n"] += 1
        return next(push_results)

    monkeypatch.setattr(watcher, "push_alerts", fake_push)

    def stop_after_two_rounds():
        return pushed_count["n"] >= 2

    monkeypatch.setattr(watcher.time, "sleep", lambda _s: None)
    watcher.loop(["510300"], {"510300": {"target": 1.04}}, interval=0, out=lambda *_: None,
                 push=True, should_stop=stop_after_two_rounds)

    state_file = home / "data" / "cache" / "watch_state.json"
    assert state_file.is_file()
    saved = json.loads(state_file.read_text(encoding="utf-8"))
    assert any("above_target" in k for k in saved)
    assert pushed_count["n"] == 2

    # 2) job_watch_loop 不应额外预拉取一遍，且应透传 push 参数
    refresh_calls.clear()
    seen_push = []

    def fake_loop(codes, levels=None, interval=60, out=print, should_stop=None,
                  push=True, days=2, on_data=None):
        seen_push.append(push)
        for c in codes:
            df = watcher.refresh(c)
            if on_data:
                on_data({"code": c, "price": 1.0}, df)

    monkeypatch.setattr(watcher, "loop", fake_loop)
    ctx = job.JobContext()
    job.job_watch_loop(ctx, {"codes": ["510300"], "push": True})
    assert refresh_calls == ["510300"]
    assert seen_push == [True]


def test_e11_e12_frontend_sse_recovery_and_numeric_level_built():
    root = pathlib.Path(__file__).resolve().parents[1]
    api_js = (root / "web" / "src" / "api.js").read_text(encoding="utf-8")
    store_js = (root / "web" / "src" / "store.js").read_text(encoding="utf-8")
    holdings_vue = (root / "web" / "src" / "pages" / "Holdings.vue").read_text(encoding="utf-8")
    watch_vue = (root / "web" / "src" / "pages" / "Watch.vue").read_text(encoding="utf-8")

    # 源码静态断言
    assert "failures" in api_js and "EventSource.CLOSED" in api_js
    assert "_onSseError" in store_js and "e?.status === 404" in store_js
    assert "Number(lv)" in holdings_vue and "n >= 3" in holdings_vue
    assert "pushAlert" in watch_vue and "push: pushAlert.value" in watch_vue

    # 若系统有 node，直接对编译后/提取逻辑做运行时行为验证
    node = subprocess.run(["which", "node"], capture_output=True, text=True)
    if node.returncode == 0:
        js_check = """
function levelType(lv) {
  if (lv === null || lv === undefined || lv === '') return 'info'
  const n = Number(lv)
  if (Number.isFinite(n)) {
    if (n >= 3) return 'danger'
    if (n >= 1) return 'warning'
    return 'success'
  }
  return 'success'
}
if (levelType(3) !== 'danger') throw new Error('level 3');
if (levelType(2) !== 'warning') throw new Error('level 2');
if (levelType(1) !== 'warning') throw new Error('level 1');
if (levelType(0) !== 'success') throw new Error('level 0');
if (levelType(undefined) !== 'info') throw new Error('level undef');
"""
        r = subprocess.run(["node", "-e", js_check], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr

        # 验证 api.js connectEvents 在 onerror 统计 failures / closed 并在 onopen/onmessage 清零
        api_url = (root / "web" / "src" / "api.js").as_uri()
        sse_check = f"""
globalThis.EventSource = class MockES {{
  static CLOSED = 2;
  constructor(url) {{ this.url = url; this.readyState = 0; this.listeners = {{}}; }}
  addEventListener(k, fn) {{ this.listeners[k] = fn; }}
  close() {{ this.readyState = 2; }}
}};
const {{ connectEvents }} = await import({api_url!r});
const seen = [];
const es = connectEvents('t1', {{ onEvent: () => {{}}, onError: (_e, m) => seen.push(m) }});
es.onerror({{}});
es.onerror({{}});
es.onopen();
es.readyState = 2;
es.onerror({{}});
if (seen.length !== 3 || seen[0].failures !== 1 || seen[1].failures !== 2 || seen[2].failures !== 1 || !seen[2].closed) {{
  throw new Error('unexpected sse meta: ' + JSON.stringify(seen));
}}
"""
        r2 = subprocess.run(["node", "--input-type=module", "-e", sse_check], capture_output=True, text=True)
        assert r2.returncode == 0, r2.stderr

    # 验证 web/dist 构建产物存在且已包含新逻辑
    dist_dir = root / "web" / "dist" / "assets"
    assert (root / "web" / "dist" / "index.html").is_file()
    joined = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in dist_dir.glob("*.js"))
    assert "事件流连接中断" in joined
    assert "数据异常" in joined
    assert "微信告警" in joined
