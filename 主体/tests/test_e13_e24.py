"""E-13 ~ E-24 中危问题回归测试。"""
import types
import importlib
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time

import numpy as np
import pandas as pd
import pytest


def test_e13_app_lazy_getattr_and_desktop_join_and_probe(monkeypatch):
    import server.app as app_mod
    import desktop

    # 1) server.app 默认不立即挂实例，仅在访问 .app 时按需创建
    monkeypatch.setattr(app_mod, "_DEFAULT_APP", None)
    app_mod.__dict__.pop("app", None)
    calls = []
    real_create = app_mod.create_app

    def _spy():
        calls.append(1)
        return real_create()

    monkeypatch.setattr(app_mod, "create_app", _spy)
    assert app_mod._DEFAULT_APP is None
    a1 = app_mod.app
    a2 = app_mod.app
    assert a1 is a2
    assert len(calls) == 1

    # 2) _probe 只认 ok=True
    class _FakeResp:
        def __init__(self, data):
            self._data = data

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps(self._data).encode("utf-8")

    monkeypatch.setattr(desktop.urllib.request, "urlopen", lambda *a, **k: _FakeResp({"status": "up"}))
    assert desktop._probe(8765) is None
    monkeypatch.setattr(desktop.urllib.request, "urlopen", lambda *a, **k: _FakeResp({"ok": True}))
    assert desktop._probe(8765) == {"ok": True}

    # 3) run_desktop 退出时等待服务线程 join，并在 started=True 后写端口锁
    joined = []
    written = []
    port_file_path = []

    class _FakeServer:
        def __init__(self, config):
            self.started = False
            self.should_exit = False

        def run(self, sockets=None):   # E-59：uvicorn 现在接收已绑定的 socket
            self.started = True
            while not self.should_exit:
                time.sleep(0.01)

    orig_thread = threading.Thread

    class _SpyThread(orig_thread):
        def join(self, timeout=None):
            joined.append(timeout)
            return super().join(timeout=timeout)

    monkeypatch.setattr(app_mod, "read_port_file", lambda: None)
    monkeypatch.setattr(app_mod, "write_port_file", lambda p: written.append(p))
    monkeypatch.setattr(desktop, "_bind_port", lambda p: types.SimpleNamespace(
        getsockname=lambda: ("127.0.0.1", 18765), close=lambda: None))
    monkeypatch.setattr(desktop, "_open_window", lambda url: True)
    import uvicorn
    monkeypatch.setattr(uvicorn, "Server", _FakeServer)
    monkeypatch.setattr(desktop.threading, "Thread", _SpyThread)

    assert desktop.run_desktop(port=18765, no_window=False) == 0
    assert written == [18765]
    assert len(joined) == 1 and joined[0] == 3
    assert port_file_path == []


def test_e14_settings_atomic_validation_scheduler_sync_and_kline(home, monkeypatch):
    from config import settings as cfg
    from server import scheduler, services

    orig_cap = cfg.CAPITAL
    orig_dt = cfg.DAILY_TIME
    try:
        # 1) 非法 port 不应让前置 capital 落盘
        cfg.set_capital(3000)
        with pytest.raises(ValueError, match="端口"):
            services.apply_settings({"capital": 8800, "port": 80})
        assert cfg.CAPITAL == 3000

        # 2) PUSHPLUS_TOKEN 与 QUANT_SECRET 互斥检查
        monkeypatch.setenv("PUSHPLUS_TOKEN", "env-tok")
        gs = services.get_settings()
        assert gs["pushplus_from_env"] is True
        with pytest.raises(ValueError, match="PUSHPLUS_TOKEN"):
            services.apply_settings({"pushplus_token": "abc"})
        monkeypatch.delenv("PUSHPLUS_TOKEN", raising=False)

        monkeypatch.setenv("QUANT_SECRET", str(home / "custom_secret.json"))
        gs2 = services.get_settings()
        assert gs2["pushplus_from_quant_secret"] is True
        monkeypatch.delenv("QUANT_SECRET", raising=False)

        # 3) 修改 daily_time 时同步已注册的计划任务
        synced = []
        monkeypatch.setattr(scheduler, "supported", lambda: True)
        monkeypatch.setattr(scheduler, "query", lambda: {"registered": True, "time": "15:40", "stale": False})
        monkeypatch.setattr(scheduler, "register", lambda t=None: synced.append(t) or (True, "ok"))
        r = services.apply_settings({"daily_time": "15:45"})
        assert synced == ["15:45"]
        assert r["scheduler_sync"]["ok"] is True

        # 4) kline 排序且将 inf 转成 None
        etf_dir = home / "data" / "ETF"
        csv_path = etf_dir / "510300_沪深300.csv"
        pd.DataFrame({
            "日期": ["2026-11-25", "2026-11-24", "2026-11-26"],
            "开盘": [3.0, 2.9, np.inf],
            "收盘": [3.05, 2.95, 3.10],
            "最高": [3.08, 2.98, 3.12],
            "最低": [2.99, 2.88, 3.05],
            "成交量": [1000, 900, 1100],
            "原始收盘": [3.05, 2.95, 3.10],
        }).to_csv(csv_path, index=False, encoding="utf-8-sig")
        kl = services.kline("510300", days=10)
        assert kl["dates"] == ["2026-11-24", "2026-11-25", "2026-11-26"]
        assert kl["open"][2] is None
        json.dumps(kl, allow_nan=False)

        # 5) open_folder 缺命令时抛 ValueError 而非 500
        monkeypatch.setattr(services.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("xdg-open")))
        with pytest.raises(ValueError, match="无法打开目录"):
            services.open_folder("data")
    finally:
        cfg.set_capital(orig_cap)
        cfg.set_daily_time(orig_dt)


def test_e15_scheduler_same_dir_dev_and_unquoted_paths(home, monkeypatch):
    from server import paths, scheduler

    # 模拟开发态：python 在 /venv/bin/python，desktop.py 在 home/desktop.py
    monkeypatch.setattr(paths, "is_frozen", lambda: False)
    monkeypatch.setattr(paths, "exe_path", lambda: "/venv/bin/python")
    monkeypatch.setattr(paths, "source_root", lambda: str(home))

    good_cmd = f'"/venv/bin/python" "{home / "desktop.py"}" --job daily'
    moved_proj_cmd = '"/venv/bin/python" "/other_dir/desktop.py" --job daily'
    unquoted_cmd = f'/venv/bin/python {home / "desktop.py"} --job daily'
    win_unquoted = r'C:\Python313\python.exe C:\app\desktop.py --job daily'

    assert scheduler._same_dir(good_cmd) is True
    assert scheduler._same_dir(moved_proj_cmd) is False
    assert scheduler._same_dir(unquoted_cmd) is True

    monkeypatch.setattr(paths, "exe_path", lambda: r"C:\Python313\python.exe")
    monkeypatch.setattr(paths, "source_root", lambda: r"C:\app")
    assert scheduler._same_dir(win_unquoted) is True
    assert scheduler._same_dir(r'C:\Python313\python.exe D:\moved\desktop.py --job daily') is False


def test_e16_portfolio_api_strict_validation(client):
    for bad in (
        {"code": "512670", "price": 1.2, "shares": 100.5},
        {"code": "512670", "price": 1.2, "shares": True},
        {"code": "512670", "price": 1.2, "shares": 100, "day": "2026/11/24"},
        {"code": "512670", "price": 1.2, "shares": 100, "plan": "bad"},
        {"code": "512670", "price": -1, "shares": 100},
    ):
        r = client.post("/api/holdings/buy", json=bad)
        assert r.status_code == 400

    assert client.post("/api/holdings/buy", json={"code": "512670", "price": 1.2, "shares": 200, "day": "2026-11-24"}).status_code == 200
    for bad_sell in (
        {"code": "512670", "price": 0},
        {"code": "512670", "price": -1.5},
        {"code": "512670", "price": 1.3, "day": "bad-date"},
    ):
        assert client.post("/api/holdings/sell", json=bad_sell).status_code == 400


def test_e17_e18_e19_frontend_fixes_and_built_dist():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    web_src = os.path.join(root, "web", "src")

    watch = open(os.path.join(web_src, "pages", "watch.jsx"), encoding="utf-8").read()
    assert "a.state" not in watch
    assert "orb_state" in watch and "mom_tag" in watch
    assert "syncFromStore" in watch

    holdings = open(os.path.join(web_src, "pages", "holdings.jsx"), encoding="utf-8").read()
    # 份额必须是 >=100 的整数：React 版在提交前校验，避免原生 step 拦截 150 股等合法手数
    assert "Number.isInteger(shares)" in holdings and "shares < 100" in holdings
    assert "formatLedgerCell" in holdings

    settings_vue = open(os.path.join(web_src, "pages", "settings.jsx"), encoding="utf-8").read()
    # token 只显示掩码/占位，不回填明文；来自环境变量或 secret 文件时只读
    assert "pushplus_from_quant_secret" in settings_vue
    assert "pushplus_masked" in settings_vue and "tokenLocked" in settings_vue

    data_vue = open(os.path.join(web_src, "pages", "data.jsx"), encoding="utf-8").read()
    assert data_vue.count("disabled={running}") >= 3

    strategy_vue = open(os.path.join(web_src, "pages", "strategy.jsx"), encoding="utf-8").read()
    assert "const cur = selected ? all.find((s) => String(s.code) === selected) : null" in strategy_vue

    store_js = open(os.path.join(web_src, "store.js"), encoding="utf-8").read()
    assert "_watchTaskId" in store_js

    # Node 校验 dist 已同步构建且不含旧缺陷标识符
    dist_assets = os.path.join(root, "web", "dist", "assets")
    bundle_text = "\n".join(
        open(os.path.join(dist_assets, f), encoding="utf-8").read()
        for f in os.listdir(dist_assets)
        if f.endswith(".js")
    )
    assert "pushplus_from_quant_secret" in bundle_text
    assert "orb_state" in bundle_text
    assert "_watchTaskId" in bundle_text


def test_e20_report_name_cache_refreshes_on_new_file(home):
    from core import report

    etf_dir = home / "data" / "ETF"
    assert report.get_etf_name("599999") == "599999"
    (etf_dir / "599999_测试新ETF.csv").write_text("日期,收盘\n2026-11-25,1.0\n", encoding="utf-8")
    # 触发 mtime_ns 变化后应自动失效缓存
    assert report.get_etf_name("599999") == "测试新ETF"


def test_e21_tkinter_panel_bom_watch_init_and_atomic_ui_state(home):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    panel_path = os.path.join(root, "操控面板", "分析面板.py")
    src = open(panel_path, encoding="utf-8").read()
    assert 'lstrip("\\ufeff")' in src
    assert 'lstrip("\\\\ufeff")' not in src
    assert "self._watch_buf = []" in src
    assert "os.replace(tmp, path)" in src

    # 解析 _watch_run AST 确保不再重复 pre-refresh
    import ast
    tree = ast.parse(src)
    methods = {
        n.name: ast.get_source_segment(src, n)
        for cls in ast.walk(tree) if isinstance(cls, ast.ClassDef) and cls.name == "QuantPanel"
        for n in cls.body if isinstance(n, ast.FunctionDef)
    }
    assert "watcher.refresh" not in methods["_watch_run"]
    assert "flag[\"stop\"] = True" in methods["_on_close"]


def test_e22_program_tools_and_backup_panel_cross_platform(home, monkeypatch):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    # 1) 查看结构.py 运行不再抛 AttributeError
    tree_script = os.path.join(root, "操控面板", "程序工具", "查看结构.py")
    res = subprocess.run(
        [sys.executable, tree_script],
        input="\n", text=True, capture_output=True, timeout=15,
    )
    assert res.returncode == 0, res.stderr
    assert "项目根目录:" in res.stdout

    # 2) 清空数据.py / 清空缓存.py 在未预设 主体/main_body 的 sys.path 下导入不报 No module named 'config'
    for fname in ("清空数据.py", "清空缓存.py"):
        fpath = os.path.join(root, "操控面板", "程序工具", fname)
        probe = subprocess.run(
            [sys.executable, "-c",
             f"import sys, importlib.util as iu; "
             f"sys.path=[p for p in sys.path if 'main_body' not in p and '主体' not in p]; "
             f"s=iu.spec_from_file_location('m', r'{fpath}'); "
             f"m=iu.module_from_spec(s); s.loader.exec_module(m); "
             f"assert hasattr(m, 'cfg')"],
            text=True, capture_output=True, timeout=15,
        )
        assert probe.returncode == 0, probe.stderr

    # 3) 备份面板.py 提供跨平台 _open_local_dir 且 on_open_dir 不硬编码 xdg-open
    bp_src = open(os.path.join(root, "操控面板", "备份面板.py"), encoding="utf-8").read()
    assert "def _open_local_dir(" in bp_src
    assert 'subprocess.Popen(["xdg-open", str(BDIR)])' not in bp_src


def test_e23_watch_alert_saves_state_only_after_push_succeeds(monkeypatch):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    script = os.path.join(root, "tools", "watch_alert.py")
    spec = importlib.util.spec_from_file_location("watch_alert_tool", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    from core import watcher
    saved = []
    monkeypatch.setattr(watcher, "refresh", lambda code, days=2: pd.DataFrame([{"时间": "2026-11-26 10:00", "开": 1.0, "高": 1.02, "低": 0.99, "收": 1.01, "量": 100, "额": 101}]))
    monkeypatch.setattr(watcher, "analyze", lambda code, df, s, t, name="": {"code": code, "name": name or "X", "price": 1.01, "bars_total": 1, "bars_today": 1})
    monkeypatch.setattr(watcher, "format_lines", lambda a: ["ok"])
    monkeypatch.setattr(watcher, "load_state", lambda: {})
    monkeypatch.setattr(watcher, "check_alerts", lambda a, st: ["破止损"])
    monkeypatch.setattr(watcher, "save_state", lambda st: saved.append(dict(st)))

    monkeypatch.setattr(watcher, "push_alerts", lambda a, f: (False, "net err"))
    monkeypatch.setattr(sys, "argv", ["watch_alert.py", "--code", "510300", "--once"])
    mod.main()
    assert saved == []

    monkeypatch.setattr(watcher, "push_alerts", lambda a, f: (True, "ok"))
    mod.main()
    assert len(saved) == 1


def test_e24_pair_scanner_dedup_keywords_and_causal_evaluate(tmp_path):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    script = os.path.join(root, "tools", "配对扫描.py")
    spec = importlib.util.spec_from_file_location("pair_scan_tool", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # 1) 关键词无重复且长词优先
    assert len(mod.KEYWORDS) == len(set(mod.KEYWORDS))
    assert mod.kw("消费50ETF") == "消费50"
    assert mod.kw("生物医药ETF") == "生物医药"
    assert mod.kw("香港证券ETF") == "香港证券"

    # 2) 同代码旧文件名去重，保留最新日期/mtime 文件
    dates = pd.bdate_range("2020-01-02", periods=1050)
    old_df = pd.DataFrame({
        "日期": dates[:-10].strftime("%Y-%m-%d"),
        "收盘": np.linspace(1.0, 1.2, len(dates) - 10),
        "成交量": 1e6,
    })
    new_df = pd.DataFrame({
        "日期": dates.strftime("%Y-%m-%d"),
        "收盘": np.linspace(2.0, 2.5, len(dates)),
        "成交量": 1e6,
    })
    old_df.to_csv(tmp_path / "510300_旧名ETF.csv", index=False, encoding="utf-8-sig")
    new_df.to_csv(tmp_path / "510300_新名ETF.csv", index=False, encoding="utf-8-sig")
    names, closes = mod._load_close_universe(str(tmp_path))
    assert names["510300"] == "新名ETF"
    assert abs(float(closes["510300"].iloc[-1]) - 2.5) < 1e-6

    # 3) 因果切分：修改样本外尾部价格，不应改变样本内 corr / hl / drift_ratio
    rng = np.random.default_rng(7)
    n = 700
    idx = pd.bdate_range("2020-01-02", periods=n)
    base = np.cumsum(rng.normal(0, 0.01, n))
    spread = np.zeros(n)
    for i in range(1, n):
        spread[i] = 0.78 * spread[i - 1] + rng.normal(0, 0.015)
    sa = pd.Series(np.exp(base + 0.5 * spread), index=idx)
    sb = pd.Series(np.exp(base - 0.5 * spread), index=idx)
    sb_tail_changed = sb.copy()
    sb_tail_changed.iloc[-40:] = sb_tail_changed.iloc[-40:] * 1.15

    r1 = mod.evaluate(sa, sb)
    r2 = mod.evaluate(sa, sb_tail_changed)
    assert r1 is not None and r2 is not None
    assert abs(r1["corr"] - r2["corr"]) < 1e-12
    assert abs(r1["hl"] - r2["hl"]) < 1e-12
    assert abs(r1["drift_ratio"] - r2["drift_ratio"]) < 1e-12


def test_e56_watch_cache_avoids_repeat_fetch(client, monkeypatch):
    """E-56：同参数 60 秒内只取一次；全失败时回退 stale 值"""
    from core import watcher
    from server.api import portfolio as api_portfolio

    api_portfolio.clear_watch_cache()
    calls = []

    def fake_refresh(code, tries=1, timeout=5):
        calls.append((code, tries, timeout))
        raise RuntimeError("boom")

    monkeypatch.setattr(watcher, "refresh", fake_refresh)
    r1 = client.get("/api/watch", params={"codes": "510300,510500"})
    assert r1.status_code == 200 and r1.json().get("items")
    assert calls and all((t, to) == (1, 5) for _, t, to in calls)

    # 全部失败时不会把空结果写缓存，但也不会无限重试：再来一次仍然只有 2 次调用
    r2 = client.get("/api/watch", params={"codes": "510300,510500"})
    assert r2.status_code == 200
    assert len(calls) == 4


def test_e56_watch_cache_hits_and_refresh(client, monkeypatch):
    from core import watcher
    from server.api import portfolio as api_portfolio

    api_portfolio.clear_watch_cache()
    calls = []

    def fake_refresh(code, tries=1, timeout=5):
        calls.append(code)
        import pandas as pd
        # watcher 用新浪 5 分钟线的中文单字列名
        return pd.DataFrame({
            "时间": pd.to_datetime(["2026-12-01 10:00", "2026-12-01 10:05"]),
            "开": [1.0, 1.01], "高": [1.02, 1.03], "低": [0.99, 1.0],
            "收": [1.01, 1.02], "量": [100, 120], "额": [1012.0, 1218.0],
        })

    monkeypatch.setattr(watcher, "refresh", fake_refresh)
    first = client.get("/api/watch", params={"codes": "510300"}).json()
    assert first["cached"] is False and len(calls) == 1
    second = client.get("/api/watch", params={"codes": "510300"}).json()
    assert second["cached"] is True and len(calls) == 1
    third = client.get("/api/watch", params={"codes": "510300", "refresh": "true"}).json()
    assert third["cached"] is False and len(calls) == 2
