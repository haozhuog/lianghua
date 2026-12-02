"""E-25 ~ E-28 低危工程债务回归测试：惰性 SVG/原子写、A股交易日历与真实删除计数、死配置与配置锁、统一策略跑批。"""
import datetime as dt
import importlib.util
import json
import os
import pathlib
import threading

import numpy as np
import pandas as pd

from config import app_paths, settings as cfg


def _load_module(name, rel_path):
    root = pathlib.Path(__file__).resolve().parents[1]
    p = root / rel_path
    spec = importlib.util.spec_from_file_location(name, str(p))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _sample_df(code="510300", rows=60, start="2026-09-01"):
    dates = pd.bdate_range(start, periods=rows)
    close = np.linspace(1.0, 1.3, rows)
    return pd.DataFrame({
        "日期": dates,
        "开盘": close,
        "最高": close * 1.01,
        "最低": close * 0.99,
        "收盘": close,
        "成交量": np.full(rows, 100000.0),
        "原始收盘": close,
    })


# ---------- E-25: report 惰性 K 线 SVG 与原子 save_push_cache ----------

def test_e25_report_lazy_kline_and_atomic_save_push_cache(home, monkeypatch):
    from core import report

    (home / "data" / "ETF" / "510300_沪深300ETF.csv").write_text("日期\n", encoding="utf-8")
    df = _sample_df()
    data_dict = {"510300": df}
    row = {
        "code": "510300",
        "price": 1.3,
        "score": 88.0,
        "satisfied": 7,
        "cond_total": 7,
        "buy_score": 4,
        "levels": {"stop_loss": 1.24, "target": 1.39, "odds": 1.5, "risk_level": "正常"},
    }

    calls = []
    monkeypatch.setattr(report.chart, "make_kline_html", lambda *a, **k: calls.append(a[1]) or "<svg/>")
    monkeypatch.setattr(report.pm, "analyze_historical", lambda *a, **k: None)

    # 1) 默认 PUSH_KLINE_MAX_WATCH=0：观察池与推荐池都不生成无用 SVG
    assert report.PUSH_KLINE_MAX_WATCH == 0
    w_item = report.enrich(row, data_dict, is_watch=True)
    r_item = report.enrich(row, data_dict, is_watch=False)
    assert w_item["kline"] == "" and r_item["kline"] == ""
    assert calls == []
    assert w_item["name"] == "沪深300ETF"
    assert w_item["stop_loss"] is not None

    # 2) 开启 PUSH_KLINE_MAX_WATCH > 0 或显式 include_kline=True 才生成 SVG
    w_explicit = report.enrich(row, data_dict, is_watch=True, include_kline=True)
    assert w_explicit["kline"] == "<svg/>"
    assert len(calls) == 1

    monkeypatch.setattr(report, "PUSH_KLINE_MAX_WATCH", 1)
    w_auto = report.enrich(row, data_dict, is_watch=True)
    r_auto = report.enrich(row, data_dict, is_watch=False)
    assert w_auto["kline"] == "<svg/>"
    assert r_auto["kline"] == ""
    assert len(calls) == 2

    # 3) save_push_cache 原子写盘：os.replace 失败返回 False，不破坏原文件且无残留 .tmp
    cache_file = home / "data" / "cache" / "last_push.json"
    cache_file.write_text('{"strategy":"old"}', encoding="utf-8")

    monkeypatch.setattr(os, "replace", lambda *_a: (_ for _ in ()).throw(OSError("replace boom")))
    assert report.save_push_cache("策略2", [w_item], [], 50, 50, data_dict) is False

    assert json.loads(cache_file.read_text(encoding="utf-8")) == {"strategy": "old"}
    leftovers = [f for f in os.listdir(home / "data" / "cache") if f.startswith("last_push.json.")]
    assert leftovers == []


# ---------- E-26: A 股交易日历与 main.update_data 删除计数 ----------

def test_e26_trade_calendar_target_date_and_main_deleted_count(home, monkeypatch, capsys):
    from core import data_processor as dp
    import main as main_mod

    # CI 不安装 akshare，不能依赖 akshare 包内的 calendar.json。这里显式写入
    # 覆盖断言所需日期的日历缓存，保证测试在任何 Python 环境都走同一套判定。
    calendar_file = home / "data" / "cache" / "trade_calendar.json"
    calendar_file.write_text(json.dumps({"dates": [
        "20260929", "20260930", "20261008", "20261009",
        "20261127", "20261130", "20261201", "20261204", "20261207",
    ]}), encoding="utf-8")

    # 1) 国庆长假期间（2026-10-05 16:00 周一休市）与节后首日盘中（2026-10-08 10:00）
    assert dp.get_target_date(dt.datetime(2026, 10, 5, 16, 0), refresh_online=False) == dt.date(2026, 9, 30)
    assert dp.get_target_date(dt.datetime(2026, 10, 8, 10, 0), refresh_online=False) == dt.date(2026, 9, 30)
    assert dp.get_target_date(dt.datetime(2026, 10, 8, 16, 0), refresh_online=False) == dt.date(2026, 10, 8)

    # 常规工作日收盘前后 & 周末
    assert dp.get_target_date(dt.datetime(2026, 12, 1, 10, 0), refresh_online=False) == dt.date(2026, 11, 30)
    assert dp.get_target_date(dt.datetime(2026, 12, 1, 16, 0), refresh_online=False) == dt.date(2026, 12, 1)
    assert dp.get_target_date(dt.datetime(2026, 12, 6, 10, 0), refresh_online=False) == dt.date(2026, 12, 4)

    # main.py 与 查看数据.py 均复用 dp.get_target_date
    view_tool = _load_module("quant_view_data_tool", "操控面板/程序工具/查看数据.py")
    assert main_mod.get_target_date(dt.datetime(2026, 10, 5, 16, 0)) == dt.date(2026, 9, 30)
    assert view_tool.get_target_date(dt.datetime(2026, 10, 5, 16, 0)) == dt.date(2026, 9, 30)

    # 2) 超出内置日历时按需走在线接口 + 缓存，失败时安全降级回常规工作日
    # 直接 patch dp._ak，避免测试环境必须安装 akshare。
    monkeypatch.setattr(dp, "_ak", lambda *_a, **_k: pd.DataFrame({"trade_date": ["2030-01-02"]}))
    assert dp.get_target_date(dt.datetime(2030, 1, 3, 10, 0), refresh_online=True) == dt.date(2030, 1, 2)
    assert calendar_file.is_file()

    monkeypatch.setattr(dp, "_ak", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("offline")))
    assert dp.get_target_date(dt.datetime(2035, 6, 4, 16, 0), refresh_online=True) == dt.date(2035, 6, 4)

    # 3) main.update_data 在回退跳过删除时不删文件且总结打印删除 0 只；safe_to_prune=True 时打印真实删除数
    etf_dir = home / "data" / "ETF"
    keep_df = _sample_df(rows=5, start="2026-11-24")
    keep_df["日期"] = pd.date_range("2026-11-24", periods=5).strftime("%Y-%m-%d")
    for fname in ("510300_沪深300.csv", "510500_中证500.csv"):
        keep_df.to_csv(etf_dir / fname, index=False, encoding="utf-8-sig")

    monkeypatch.setattr(main_mod, "get_target_date", lambda now=None: dt.date(2026, 11, 28))
    monkeypatch.setattr(dp, "get_all_etf_names", lambda: {"510300": "沪深300", "510500": "中证500"})
    monkeypatch.setattr(dp, "get_local_latest_date", lambda c: "20261128")
    monkeypatch.setattr(dp, "get_dynamic_etf_list", lambda return_source=True: (["510300"], "fallback"))
    capsys.readouterr()
    res_skip = main_mod.update_data()
    out_skip = capsys.readouterr().out
    assert res_skip["deleted"] == 0
    assert (etf_dir / "510500_中证500.csv").is_file()
    assert "0 只（回退模式跳过 1 只）" in out_skip

    monkeypatch.setattr(dp, "get_dynamic_etf_list", lambda return_source=True: (["510300"], "sina"))
    res_prune = main_mod.update_data()
    out_prune = capsys.readouterr().out
    assert res_prune["deleted"] == 1
    assert not (etf_dir / "510500_中证500.csv").exists()
    assert f"删除(不在前{cfg.DYNAMIC_ETF_COUNT}): 1 只" in out_prune


# ---------- E-27: 死配置清理、删除遗留 JSON 与配置并发锁原子写 ----------

def test_e27_clean_dead_settings_and_locked_atomic_config(home):
    root = pathlib.Path(__file__).resolve().parents[1]
    assert not hasattr(cfg, "ENABLE_SKIP_CHECK")
    assert not hasattr(cfg, "FORCE_REFRESH_EVERY")
    assert not (root / "main_body" / "config" / "asset_state.json").exists()

    errors = []

    def _worker(idx):
        try:
            for j in range(5):
                if idx % 2 == 0:
                    app_paths.save_app_config({"capital": 3000 + idx * 10 + j})
                else:
                    app_paths.write_secret({"PUSHPLUS_TOKEN": f"tok-{idx}-{j}"})
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    cfg_data = json.loads((home / "config" / "app_config.json").read_text(encoding="utf-8"))
    sec_data = json.loads((home / "config" / "secret.json").read_text(encoding="utf-8"))
    assert isinstance(cfg_data.get("capital"), int)
    assert str(sec_data.get("PUSHPLUS_TOKEN", "")).startswith("tok-")
    tmps = [f for f in os.listdir(home / "config") if f.endswith(".tmp")]
    assert tmps == []


# ---------- E-28: 统一跑批编排（job / 分析面板 / 策略2.py）与剔除 matplotlib ----------

def test_e28_unified_runner_job_panel_cli_and_no_matplotlib(home, monkeypatch):
    root = pathlib.Path(__file__).resolve().parents[1]
    reqs = (root / "requirements.txt").read_text(encoding="utf-8")
    for pkg in ("matplotlib", "contourpy", "cycler", "fonttools", "kiwisolver", "pyparsing"):
        assert pkg not in reqs

    import core
    from server import job

    recorded = []
    saved_cache = []
    pushed_args = []
    cleaned = []

    fake_dp = type("DP", (), {
        "load_all_clean": staticmethod(lambda: {"510300": _sample_df()}),
        "clean_qfq_cache": staticmethod(lambda keep: cleaned.append(set(keep))),
    })()
    fake_s2 = type("S2", (), {
        "EXCLUDE_CODES": set(),
        "analyze_all": staticmethod(lambda d: ([{"code": "510300", "score": 90.0}], 60.0, 65.0)),
    })()
    fake_pm = type("PM", (), {
        "dedup_similar": staticmethod(lambda r, _fn: r),
        "split_pools": staticmethod(lambda r, *_a: ([], list(r))),
    })()
    fake_sh = type("SH", (), {
        "record_today": staticmethod(lambda name, codes: recorded.append(("history", name, codes))),
    })()
    fake_fl = type("FL", (), {
        "record": staticmethod(lambda wr, rr, dd: (recorded.append(("forward", [x["code"] for x in rr])) or (1, "记录 1 条"))),
    })()
    fake_rp = type("RP", (), {
        "get_etf_name": staticmethod(lambda c: "沪深300ETF"),
        "enrich": staticmethod(lambda r, dd, is_watch=False: {"code": r["code"], "name": "沪深300ETF"}),
        "print_pools": staticmethod(lambda *a: None),
        "save_push_cache": staticmethod(lambda title, w, r, ms, msc, dd: saved_cache.append((title, len(w), len(r)))),
        "push": staticmethod(lambda title, w, r, ms, msc: (pushed_args.append(title), (True, "ok"))[1]),
    })()

    monkeypatch.setattr(core, "data_processor", fake_dp, raising=False)
    monkeypatch.setattr(core, "strategy2", fake_s2, raising=False)
    monkeypatch.setattr(core, "pool_manager", fake_pm, raising=False)
    monkeypatch.setattr(core, "signal_history", fake_sh, raising=False)
    monkeypatch.setattr(core, "forward_log", fake_fl, raising=False)
    monkeypatch.setattr(core, "report", fake_rp, raising=False)

    # 1) job_strategy2 走统一 runner
    phases, results = [], []
    ctx = type("Ctx", (), {
        "log": lambda _s, *_a: None,
        "phase": lambda _s, name: phases.append(name),
        "event": lambda _s, kind, data: phases.append((kind, data.get("name"))),
        "result": lambda _s, r: results.append(r),
    })()
    job.job_strategy2(ctx, {"push": True})
    assert results and results[-1]["ok"] is True
    assert results[-1]["rec"] == ["510300"]
    assert phases == ["analyze", ("phase", "pools")]
    assert ("forward", ["510300"]) in recorded
    assert saved_cache[-1][0] == "策略2"

    # 2) 分析面板._run_strategy 走统一 runner
    panel = _load_module("quant_panel_test", "操控面板/分析面板.py")
    panel._run_strategy("策略2", fake_s2, "策略2 均线反转")
    assert saved_cache[-1][0] == "策略2 均线反转"

    # 3) 独立脚本 策略2.py 走统一 runner（补齐 forward_log.record）
    cli = _load_module("quant_cli_s2", "操控面板/策略/策略2/策略2.py")
    monkeypatch.setattr("builtins.input", lambda *_: "")
    before_fwd = sum(1 for item in recorded if item[0] == "forward")
    cli.main()
    after_fwd = sum(1 for item in recorded if item[0] == "forward")
    assert after_fwd == before_fwd + 1
    assert pushed_args[-1] == "策略2 均线反转"
    assert cleaned[-1] == {"510300"}
