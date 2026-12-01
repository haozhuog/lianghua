"""E-48 / E-49 / E-53 / E-54 / E-62 / E-63 / E-64 / E-65 的回归护栏。"""
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_e48_logging_rotates_and_echoes(home, monkeypatch):
    """日志落地 + 轮转配置 + echo 同时写 stdout 与文件"""
    from config import settings as cfg
    from core import logging_setup as ls

    monkeypatch.setattr(cfg, "CACHE_DIR", str(home / "data" / "cache"), raising=False)
    monkeypatch.setattr(ls, "_CONFIGURED", False, raising=False)
    path = ls.setup(cache_dir=str(home / "data" / "cache"), force=True)

    root = logging.getLogger()
    fhs = [h for h in root.handlers if isinstance(h, logging.handlers.RotatingFileHandler)]
    assert fhs, "必须挂上 RotatingFileHandler"
    assert fhs[0].maxBytes == ls.MAX_BYTES == 5 * 1024 * 1024
    assert fhs[0].backupCount == ls.BACKUP_COUNT == 3

    ls.echo("轮转测试行", "warning")
    assert any("轮转测试行" in line for line in ls.tail(20, cache_dir=str(home / "data" / "cache")))
    assert os.path.isfile(path)


def test_e48_setup_is_idempotent(home):
    from core import logging_setup as ls

    a = ls.setup(cache_dir=str(home / "cache"), force=True)
    b = ls.setup(cache_dir=str(home / "cache"))
    assert a == b
    assert len([h for h in logging.getLogger().handlers
                if isinstance(h, logging.handlers.RotatingFileHandler)]) == 1


def test_e53_plan_for_keeps_odds_basis():
    """E-53：服务层不能把 odds_basis 白名单丢掉，否则前端赔率口径永远显示为空"""
    import inspect

    from server import services

    src = inspect.getsource(services.plan_for)
    assert '"odds_basis"' in src
    assert '"price_basis"' in src


def test_e49_bad_config_is_reported_not_swallowed(home, monkeypatch, capsys):
    """坏 JSON 必须打印原因（E-49），缺文件则静默"""
    from config import app_paths

    monkeypatch.setenv("QUANT_HOME", str(home))
    cfg_path = Path(app_paths.config_file())
    cfg_path.parent.mkdir(parents=True, exist_ok=True)

    capsys.readouterr()
    app_paths.load_app_config()                      # 缺文件：不该刷屏
    assert "读取" not in capsys.readouterr().out

    cfg_path.write_text("{ this is not json", encoding="utf-8")
    cfg = app_paths.load_app_config()
    assert "已回退默认值" in capsys.readouterr().out
    assert cfg["port"] == app_paths.DEFAULTS["port"]


def test_e53_odds_fields_present_in_pipeline(home, monkeypatch):
    """策略1/策略2 结果都必须带口径字段，report 展示时标注"""
    from core import analyzer, strategy2, report

    assert analyzer.ODDS_BASIS != strategy2.ODDS_BASIS
    assert analyzer.analyze_all.__doc__ and "odds_s1" in analyzer.analyze_all.__doc__
    assert report.ODDS_LABELS[analyzer.ODDS_BASIS]
    assert report.ODDS_LABELS[strategy2.ODDS_BASIS]


def test_e54_sensitive_scan_tool_runs():
    """敏感串扫描脚本可用，覆盖根仓中文路径且无误报"""
    import importlib.util

    r_staged = subprocess.run([sys.executable, str(ROOT / "tools" / "sensitive_scan.py"), "--staged"],
                              cwd=str(ROOT), capture_output=True, text=True)
    assert r_staged.returncode == 0, r_staged.stdout + r_staged.stderr
    assert "未命中" in r_staged.stdout

    # 运行全树扫描（允许命中尚未提交删除的 HEAD 已知文件，但不得因中文路径崩溃）
    r_head = subprocess.run([sys.executable, str(ROOT / "tools" / "sensitive_scan.py")],
                            cwd=str(ROOT), capture_output=True, text=True)
    assert r_head.returncode in (0, 1), r_head.stderr
    assert "敏感串扫描：" in r_head.stdout

    # 正则不得把 semver ^10.6.0 / SVG 10.15.46 误报为内网 IP，且必须能命中 4 段内网 IP 与 ssh 路径
    spec = importlib.util.spec_from_file_location("sensitive_scan", str(ROOT / "tools" / "sensitive_scan.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    hits = []
    mod._scan_text("package-lock.json", '"node": "^10.6.0", "d": "10.15.46"', hits)
    assert hits == []
    mod._scan_text(
        "leak.txt",
        "ssh " + "-i ~/.ssh/" + "id_rsa user@" + "192.168." + "1.10\n" + "10.0." + "0.1",
        hits,
    )
    assert len(hits) == 3


def test_e62_ruff_is_clean():
    """ruff（F,E9,B）必须零告警；没装 ruff 就跳过（CI 会装）"""
    exe = shutil_which("ruff")
    if not exe:
        pytest.skip("未安装 ruff")
    r = subprocess.run([exe, "check", "."], cwd=str(ROOT), capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-3000:]


def shutil_which(name):
    from shutil import which
    return which(name)


def test_e63_chart_renders_name_and_escapes():
    import pandas as pd
    from core import chart

    n = 30
    df = pd.DataFrame({
        "日期": pd.bdate_range("2025-01-01", periods=n).strftime("%Y-%m-%d"),
        "开盘": [1.0] * n, "最高": [1.01] * n, "最低": [0.99] * n, "收盘": [1.0] * n,
        "成交量": [1e6] * n,
    })
    html = chart.make_kline_html(df, "510300", "沪深300ETF")
    assert "沪深300ETF" in html and "510300" in html
    escaped = chart.make_kline_html(df, "510300", "A<B>&C")
    assert "A&lt;B&gt;&amp;C" in escaped


def test_e64_packaging_collects_server_submodules():
    spec = (ROOT / "packaging" / "quant.spec").read_text(encoding="utf-8")
    assert "collect_submodules" in spec
    # E-64：server 必须整包收集（按包名循环，不是逐个手写）
    assert '"server"' in spec.split("for pkg in (", 1)[1].split(")", 1)[0]


def test_e65_smoke_test_skips_without_data(tmp_path):
    """无数据目录时 smoke_test 必须 SKIP 而不是 FAIL"""
    env = dict(os.environ, QUANT_HOME=str(tmp_path / "home"))
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "smoke_test.py")],
                       cwd=str(ROOT), capture_output=True, text=True, env=env, timeout=180)
    assert "失败 0" in r.stdout, r.stdout[-2000:]
    assert "SKIP" in r.stdout or "跳过" in r.stdout


def test_e45_dist_version_checker():
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "check_dist_version.py")],
                       cwd=str(ROOT), capture_output=True, text=True)
    # 非严格模式允许 web/src 有未提交改动时返回 0（提示跳过）；否则构建同步时返回 0、落后时返回 1
    assert r.returncode in (0, 1)
    assert ("dist" in r.stdout) or ("version.json" in r.stdout)
    r_strict = subprocess.run([sys.executable, str(ROOT / "tools" / "check_dist_version.py"), "--strict"],
                              cwd=str(ROOT), capture_output=True, text=True)
    dirty_src = subprocess.run(["git", "status", "--porcelain", "--", "web/src"],
                               cwd=str(ROOT), capture_output=True, text=True).stdout.strip()
    if dirty_src:
        assert r_strict.returncode == 1
    else:
        assert r_strict.returncode == 0, r_strict.stdout + r_strict.stderr


def test_review_fixes_security_scheduler_and_tools(home, monkeypatch, client):
    """覆盖服务端 CSRF/testclient 防护、cron 引号与替换、watch 缓存、任务取消/二次确认、sensitive_scan。"""
    from fastapi.testclient import TestClient
    from core import watcher
    from server import app as app_mod, scheduler
    from server.api import portfolio

    # 1) 默认 create_app() 不允许未显式开启的 testserver 绕过
    prod_app = app_mod.create_app()
    with TestClient(prod_app) as prod_client:
        assert prod_client.get("/api/health").status_code == 403
        assert prod_client.get("/api/health", headers={"Host": "127.0.0.1:8765"}).status_code == 200
        csrf_resp = prod_client.get("/api/csrf", headers={"Host": "127.0.0.1:8765"})
        assert csrf_resp.status_code == 200
        assert csrf_resp.headers.get("cache-control") == "no-store"
        # /api/health 写请求不再豁免 CSRF
        assert prod_client.post(
            "/api/health", json={}, headers={"Host": "127.0.0.1:8765"}
        ).status_code == 403

    # 2) POST /api/tasks 高危作业必须传 confirm=true
    r_clear = client.post("/api/tasks", json={"job": "clear_data"})
    assert r_clear.status_code == 400
    r_restore = client.post("/api/tasks", json={"job": "backup_restore", "args": {"path": "/tmp/x"}})
    assert r_restore.status_code == 400

    # 3) /api/watch 部分失败不破坏健康缓存，refresh=true 全失败也能回退 stale
    import pandas as pd
    portfolio.clear_watch_cache()
    ok_df = pd.DataFrame({
        "时间": pd.date_range("2026-12-01 09:30", periods=10, freq="5min"),
        "开": [1.0] * 10, "收": [1.01] * 10, "高": [1.02] * 10, "低": [0.99] * 10,
        "量": [1000.0] * 10, "额": [1010.0] * 10,
    })
    state = {"fail_510300": False, "fail_all": False}

    def fake_refresh(code, **_k):
        if state["fail_all"] or (state["fail_510300"] and code == "510300"):
            raise RuntimeError("net err")
        return ok_df

    monkeypatch.setattr(watcher, "refresh", fake_refresh)
    r1 = client.get("/api/watch?codes=510300,510500").json()
    assert len(r1["items"]) == 2 and all("error" not in x for x in r1["items"])
    state["fail_510300"] = True
    r2 = client.get("/api/watch?codes=510300,510500&refresh=true").json()
    by_code = {x["code"]: x for x in r2["items"]}
    assert by_code["510300"].get("stale") is True
    assert "error" not in by_code["510500"]
    state["fail_all"] = True
    r3 = client.get("/api/watch?codes=510300,510500&refresh=true").json()
    assert r3.get("stale") is True and len(r3["items"]) == 2

    # 4) scheduler cron_line 安全引号、install_hint、且 register_cron 替换旧条目而非追加重复
    monkeypatch.setattr(scheduler, "backend", lambda: "cron")
    from config import settings as cfg
    monkeypatch.setattr(cfg, "CACHE_DIR", "/tmp/path with spaces/quant cache")
    line = scheduler.cron_line("15:30", "/opt/my py/python")
    assert "'/tmp/path with spaces/quant cache/cron.log'" in line
    assert "'/opt/my py/python'" in line
    hint = scheduler.install_hint("15:30", "/opt/my py/python")
    assert "printf '%s\\n'" in hint["commands"][0]

    crontab_store = {"text": '0 9 * * * /usr/bin/true\n0 15 * * 1-5 "/old/exe" --job daily >> /old/cron.log 2>&1\n'}

    def fake_run_cron(args, input_text=None, timeout=30):
        if args == ["crontab", "-l"]:
            return 0, crontab_store["text"], ""
        if args == ["crontab", "-"] and input_text is not None:
            crontab_store["text"] = input_text
            return 0, "", ""
        return 1, "", "unexpected"

    monkeypatch.setattr(scheduler, "_run_cron", fake_run_cron)
    ok, _msg = scheduler.register_cron("15:35", "/opt/my py/python")
    assert ok
    assert len([ln for ln in crontab_store["text"].splitlines() if "--job daily" in ln]) == 1
    assert "0 9 * * * /usr/bin/true" in crontab_store["text"]

    # crontab -l 出错时不得清空已有 crontab
    monkeypatch.setattr(scheduler, "_run_cron", lambda *_a, **_k: (1, "", "permission denied"))
    ok_err, err_msg = scheduler.register_cron("15:40", "/opt/py")
    assert ok_err is False and "permission denied" in err_msg

    # 5) sensitive_scan.py 从 主体/ 运行时必须覆盖根仓文件（含 .github/ 与 AI/）
    r_scan = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "sensitive_scan.py"), "--staged"],
        cwd=str(ROOT), capture_output=True, text=True,
    )
    assert r_scan.returncode == 0, r_scan.stdout + r_scan.stderr
    assert "敏感串扫描：" in r_scan.stdout


def test_review_fixes_core_consistency_and_io(home, monkeypatch):
    """覆盖 report 加法前复权、watcher 日志与除零、analyzer/pattern_match 同源、backtest/forward_log 与 logging/desktop 清理。"""
    import io
    import numpy as np
    import pandas as pd
    from core import (
        analyzer,
        backtest,
        data_processor as dp,
        forward_log as fl,
        logging_setup as ls,
        pattern_match as pm,
        report,
        strategy2 as s2,
        watcher,
    )
    import desktop

    # 1) report.enrich hfq 口径必须与 dp.to_qfq 同为减法 offset
    dates = pd.bdate_range("2025-01-01", periods=30)
    raw = np.linspace(1.0, 1.2, 30)
    df = pd.DataFrame({
        "日期": dates.strftime("%Y-%m-%d"),
        "开盘": raw + 0.8, "最高": raw + 0.82, "最低": raw + 0.78, "收盘": raw + 0.8,
        "成交量": np.full(30, 1e5), "原始收盘": raw,
    })
    monkeypatch.setattr(report.chart, "make_kline_html", lambda *a, **k: "")
    monkeypatch.setattr(report.pm, "analyze_historical", lambda *a, **k: None)
    row = {
        "code": "510300", "price": 2.0, "price_basis": "hfq",
        "levels": {"stop_loss": 1.9, "target": 2.2},
    }
    enriched = report.enrich(row, {"510300": df}, is_watch=False)
    assert enriched["price"] == pytest.approx(1.2, abs=0.002)
    assert enriched["stop_loss"] == pytest.approx(1.1, abs=0.002)
    assert enriched["target_price"] == pytest.approx(1.4, abs=0.002)

    # 2) watcher _log 函数调用不再抛 AttributeError，price==0 安全拦截
    assert watcher._log().name == "watch_alert"
    watcher.save_state({"last_error": object()})  # 触发 warning 分支，不应抛 AttributeError
    zero_df = pd.DataFrame({
        "时间": pd.date_range("2026-12-01 09:30", periods=5, freq="5min"),
        "开": [0.0] * 5, "收": [0.0] * 5, "高": [0.0] * 5, "低": [0.0] * 5,
        "量": [100.0] * 5, "额": [0.0] * 5,
    })
    assert watcher.analyze("510300", zero_df) is None

    # 3) analyzer._eval_hist_match 与 pattern_match.hist_forward_edge 同源且 RSI 口径统一
    n = 260
    rng = np.random.default_rng(7)
    close = 1.0 + np.cumsum(rng.normal(0.0005, 0.01, n))
    hist_df = pd.DataFrame({
        "日期": pd.bdate_range("2025-01-01", periods=n).strftime("%Y-%m-%d"),
        "开盘": close, "最高": close + 0.01, "最低": close - 0.01, "收盘": close,
        "成交量": np.full(n, 1e5), "原始收盘": close,
    })
    hist_ind = analyzer.add_indicators(hist_df)
    pm_feats, _ = pm.feature_matrix(hist_df)
    assert np.allclose(pm_feats[20:, 2], hist_ind["RSI"].to_numpy(float)[20:] / 100.0, atol=1e-9)
    edge = pm.hist_forward_edge(hist_ind)
    assert edge is not None
    win_rate, avg_ret, _ = edge
    assert analyzer._eval_hist_match(hist_ind) is bool(win_rate >= 0.5 and avg_ret > 0)

    # 4) forward_log.fill 从第 1 天重放时重置 be_hit/eff_stop：即使旧记录带 be_hit=True，重放仍能抬高止损
    monkeypatch.setattr(fl, "FILE", str(home / "data" / "ledger" / "fwd.json"))
    dates_f = pd.bdate_range("2025-06-02", periods=6)
    df_f = pd.DataFrame({
        "日期": dates_f.strftime("%Y-%m-%d"),
        "开盘": [1.00, 1.00, 1.05, 1.00, 1.01, 1.01],
        "最高": [1.01, 1.01, 1.06, 1.02, 1.02, 1.02],
        "最低": [0.99, 0.99, 0.99, 0.99, 1.00, 1.00],
        "收盘": [1.00, 1.00, 1.05, 1.00, 1.01, 1.01],
        "成交量": np.full(6, 1000.0), "原始收盘": [1.00, 1.00, 1.05, 1.00, 1.01, 1.01],
    })
    monkeypatch.setattr(dp, "load_local_data", lambda _c: df_f)
    fl.save({
        "signals": {
            "2025-06-02": [
                {"code": "510300", "date": "2025-06-02", "close": 1.0, "stop": 0.95,
                 "target": 1.15, "be_trigger": 1.04, "be_price": 1.005,
                 "be_hit": True, "status": "open", "filled": {}},
                {"code": "510300", "date": "2025-06-02", "close": 1.0, "stop": 0.95,
                 "target": 1.15, "be_trigger": 1.20, "be_price": 1.005, "status": "open", "filled": {}},
            ]
        },
        "updated": None,
    })
    fl.fill()
    sigs = fl.load()["signals"]["2025-06-02"]
    assert sigs[0].get("be_hit") is True
    assert sigs[0]["status"] == "stopped" and sigs[0].get("be_closed") is True
    assert not sigs[1].get("be_hit") and sigs[1]["status"] == "open"

    # 5) strategy2 MIN_TARGET_PCT 边界不误拒 + backtest Params 跟随 SHRINK_TOL / MIN_ODDS
    assert s2.plan_levels(1.0, 0.02, 1.015) is not None
    bt_p = backtest.Params()
    assert bt_p.shrink_tol == s2.SHRINK_TOL and bt_p.min_odds == s2.MIN_ODDS

    # 6) logging_setup 无控制台 / echo 不往 stderr 重复打双份
    stderr_buf = io.StringIO()
    monkeypatch.setattr(ls.sys, "stderr", stderr_buf)
    ls.setup(cache_dir=str(home / "data" / "cache"), level=logging.INFO, force=True)
    ls.echo("只落盘和stdout一次")
    assert "只落盘和stdout一次" not in stderr_buf.getvalue()
    assert ls.tail(0, cache_dir=str(home / "data" / "cache")) == []
    monkeypatch.setattr(ls.sys, "stderr", None)
    ls.setup(cache_dir=str(home / "data" / "cache"), force=True)

    # 7) desktop 启动异常时关闭 socket 并移除端口文件
    closed = []
    removed = []

    class _FakeSock:
        def getsockname(self):
            return ("127.0.0.1", 18766)
        def close(self):
            closed.append(True)

    class _FakeServer:
        def __init__(self, _cfg):
            self.started = False
            self.should_exit = False

        def run(self, sockets=None):
            self.started = True
            while not self.should_exit:
                import time
                time.sleep(0.01)

    import uvicorn
    import server.app as sapp
    monkeypatch.setattr(uvicorn, "Server", _FakeServer)
    monkeypatch.setattr(desktop, "_bind_port", lambda _p: _FakeSock())
    monkeypatch.setattr(sapp, "write_port_file", lambda _p: None)
    monkeypatch.setattr(sapp, "remove_port_file", lambda: removed.append(True))
    monkeypatch.setattr(desktop, "_open_window", lambda _url: (_ for _ in ()).throw(RuntimeError("ui boom")))
    with pytest.raises(RuntimeError, match="ui boom"):
        desktop.run_desktop(port=18766, no_window=False)
    assert closed == [True] and removed == [True]
