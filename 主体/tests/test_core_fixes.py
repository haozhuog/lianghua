"""针对 9 项关键缺陷修复的回归单元测试。"""
from __future__ import annotations

import datetime as dt
import os
import subprocess
import sys
from unittest.mock import MagicMock

import numpy as np
import pandas as pd
import pytest


def _make_ohlcv(n=350, base=1.0, drift=0.0005, end_date=None, vol=500000):
    if end_date is None:
        end_date = dt.date.today()
    dates = pd.bdate_range(end=end_date, periods=n)
    rng = np.random.default_rng(42)
    rets = rng.normal(drift, 0.008, size=n)
    close = base * np.cumprod(1 + rets)
    high = close * 1.006
    low = close * 0.994
    open_ = np.roll(close, 1)
    open_[0] = close[0]
    return pd.DataFrame({
        "日期": dates.strftime("%Y-%m-%d"),
        "开盘": np.round(open_, 4),
        "最高": np.round(high, 4),
        "最低": np.round(low, 4),
        "收盘": np.round(close, 4),
        "成交量": vol,
    })


# ---------- 1 & 8: sina_today ----------

def test_sina_today_volume_not_overwritten_and_sym_prefix():
    from core import sina_today

    assert sina_today._sym("510300") == "sh510300"
    assert sina_today._sym("600000") == "sh600000"
    assert sina_today._sym("900901") == "sh900901"
    assert sina_today._sym("159915") == "sz159915"

    df = pd.DataFrame({
        "日期": ["2026-11-27"],
        "开盘": [2.0],
        "最高": [2.1],
        "最低": [1.95],
        "收盘": [2.500],
        "成交量": [100000],
        "原始收盘": [1.234],
        "复权": ["hfq"],
    })
    fields = [""] * 32
    fields[1] = "1.240"
    fields[2] = "1.234"
    fields[3] = "1.250"
    fields[4] = "1.260"
    fields[5] = "1.230"
    fields[8] = "9876543"
    fields[30] = "2026-11-30"
    fields[31] = "15:00:00"

    row, err = sina_today._row(fields, "2026-11-30", df)
    assert err == ""
    assert row["成交量"] == 9876543
    assert row["原始收盘"] == 1.250
    # 加法后复权 offset = 2.500 - 1.234 = 1.266
    assert row["收盘"] == pytest.approx(1.250 + 1.266, abs=1e-6)


def test_sina_today_fetch_quotes_checks_http_status(monkeypatch):
    from core import sina_today

    bad_resp = MagicMock()
    bad_resp.raise_for_status.side_effect = RuntimeError("502 Bad Gateway")
    monkeypatch.setattr(sina_today.requests, "get", lambda *a, **kw: bad_resp)
    monkeypatch.setattr(sina_today.time, "sleep", lambda *_: None)

    out = sina_today.fetch_quotes(["510300"])
    assert out == {}
    assert bad_resp.raise_for_status.call_count == sina_today.TRIES


def test_sina_today_append_today_dedup_and_sort(home, monkeypatch):
    from core import sina_today

    etf_dir = str(home / "data" / "ETF")
    # 同一代码新旧两个文件（含逆序日期），应只保留最新文件且按日期排序取末行
    old_df = pd.DataFrame({
        "日期": ["2026-11-27", "2026-11-25"],
        "开盘": [1.0, 1.0],
        "最高": [1.1, 1.1],
        "最低": [0.9, 0.9],
        "收盘": [1.05, 1.01],
        "成交量": [1000, 1000],
        "原始收盘": [1.05, 1.01],
        "复权": ["hfq", "hfq"],
    })
    new_df = pd.DataFrame({
        "日期": ["2026-11-27", "2026-11-26"],
        "开盘": [1.0, 1.0],
        "最高": [1.1, 1.1],
        "最低": [0.9, 0.9],
        "收盘": [1.10, 1.02],
        "成交量": [1000, 1000],
        "原始收盘": [1.10, 1.02],
        "复权": ["hfq", "hfq"],
    })
    p_old = os.path.join(etf_dir, "510300_旧名称.csv")
    p_new = os.path.join(etf_dir, "510300_沪深300.csv")
    old_df.to_csv(p_old, index=False, encoding="utf-8-sig")
    new_df.to_csv(p_new, index=False, encoding="utf-8-sig")
    os.utime(p_old, (1000, 1000))
    os.utime(p_new, (2000, 2000))

    fields = [""] * 32
    fields[1:6] = ["1.10", "1.10", "1.12", "1.13", "1.09"]
    fields[8] = "234567"
    fields[30] = "2026-11-30"
    fields[31] = "15:00:00"
    monkeypatch.setattr(sina_today, "fetch_quotes", lambda codes: {"510300": fields})

    res, _ = sina_today.append_today(dt.date(2026, 11, 30))
    assert res["added"] == ["510300"]
    got_new = pd.read_csv(p_new, encoding="utf-8-sig")
    got_old = pd.read_csv(p_old, encoding="utf-8-sig")
    assert len(got_new) == 3
    assert got_new["日期"].iloc[-1] == "2026-11-30"
    assert int(got_new["成交量"].iloc[-1]) == 234567
    assert len(got_old) == 2


# ---------- 2: analyzer ----------

def test_analyzer_zero_vol_no_nan_and_sentiment_range_and_hist_match():
    from core import analyzer

    flat = pd.DataFrame({
        "日期": pd.bdate_range("2026-01-01", periods=70),
        "开盘": [2.0] * 70,
        "最高": [2.0] * 70,
        "最低": [2.0] * 70,
        "收盘": [2.0] * 70,
        "成交量": [100000] * 70,
    })
    ind_flat = analyzer.add_indicators(flat)
    assert ind_flat["RSI"].iloc[-1] == 50.0
    assert ind_flat["BOLL_POS"].iloc[-1] == 0.5
    assert np.isfinite(ind_flat[["RSI", "BOLL_POS"]].iloc[-1]).all()

    up = flat.copy()
    up["收盘"] = np.linspace(1.0, 3.0, 70)
    up["最高"] = up["收盘"]
    up["最低"] = up["收盘"]
    up["开盘"] = up["收盘"]
    ind_up = analyzer.add_indicators(up)
    assert ind_up["RSI"].iloc[-1] == 100.0

    # 市场情绪满分可达 100，全跌可达 0
    bull_df = pd.DataFrame({"收盘": [1.0, 1.02]})
    bear_df = pd.DataFrame({"收盘": [1.0, 0.98]})
    assert analyzer.calc_market_sentiment({f"51000{i}": bull_df for i in range(5)}) == 100
    assert analyzer.calc_market_sentiment({f"51000{i}": bear_df for i in range(5)}) == 0

    # 历史匹配不再硬编码 True：不足数据或显式负面 hist_stats 应判 False
    short_ind = analyzer.add_indicators(_make_ohlcv(70, drift=-0.005))
    _, cond_bad = analyzer.check_conditions(
        short_ind.iloc[-1], short_ind, market_score=80, odds=3.0, min_score=80
    )
    assert cond_bad["历史匹配"] is False

    _, cond_stats_bad = analyzer.check_conditions(
        ind_flat.iloc[-1], ind_flat, market_score=80, odds=3.0, min_score=80,
        hist_stats={10: {"count": 10, "win_rate": 0.3, "avg_return": -0.02}},
    )
    assert cond_stats_bad["历史匹配"] is False

    # 金叉分值单调递增：零轴下(20) < 红柱(25) < 红柱放大(30)
    base_ind = analyzer.add_indicators(_make_ohlcv(120, base=1.0, drift=0.002)).iloc[-10:].copy()
    base_ind["MA5"] = 1.2
    base_ind["MA10"] = 1.1
    base_ind["MA20"] = 1.0
    base_ind["MA60"] = 0.9
    base_ind["DIF"] = 0.05
    base_ind["DEA"] = 0.02
    base_ind["MACD"] = [-0.01, -0.02, -0.03] + [-0.01] * 7
    s_neg = analyzer.calc_tech_score(base_ind.iloc[-1], base_ind)
    base_ind["MACD"] = [0.05, 0.04, 0.03] * 3 + [0.02]
    s_pos = analyzer.calc_tech_score(base_ind.iloc[-1], base_ind)
    base_ind["MACD"] = [0.01] * 7 + [0.01, 0.02, 0.03]
    s_exp = analyzer.calc_tech_score(base_ind.iloc[-1], base_ind)
    assert s_neg < s_pos < s_exp


# ---------- 3: strategy2 & backtest ----------

def test_strategy2_make_plan_reserves_fee():
    from core import strategy2

    # price=1.0, capital=3000 最多买 3000 股，但需 5 元佣金 -> 应退到 2900 股
    plan = strategy2.make_plan(price=1.0, atr=0.03, ma20=1.10, capital=3000.0)
    assert plan is not None
    assert plan["shares"] == 2900
    assert plan["amount"] + strategy2.fee(plan["amount"]) <= 3000.0

    # 刚好不够 100 股 + 5 元佣金（capital=104, price=1.0 -> 100+5=105 > 104）
    plan_small = strategy2.make_plan(price=1.0, atr=0.03, ma20=1.10, capital=104.0)
    assert plan_small == {"shares": 0}


def test_backtest_empty_csv_reserves_fee_and_no_trailing_lookahead(tmp_path):
    from core import backtest

    # 空 CSV（仅表头）与有效 CSV 共存不应抛 IndexError
    empty_csv = tmp_path / "159999_空文件.csv"
    empty_csv.write_text("日期,开盘,最高,最低,收盘,成交量,清洗\n", encoding="utf-8-sig")
    ok_df = _make_ohlcv(120, base=1.0, drift=0.002)
    ok_df["清洗"] = "ok"
    ok_df.to_csv(tmp_path / "510300_测试.csv", index=False, encoding="utf-8-sig")

    panel = backtest.load_panel(str(tmp_path), backtest.Params())
    assert panel.codes == ["510300"]

    # trailing 模式：第 25 天出信号（当时 MA20=1.03），第 26 天开盘 1.00 买入（target=1.03）
    # 第 28 天盘中最高 1.04 >= 1.03，但收盘暴涨到 2.00；不能用第 28 天收盘算出的 MA20 去抬升第 28 天的 target
    dates = pd.bdate_range("2025-01-02", periods=30)
    close_vals = np.array([1.04] * 15 + [1.015] * 10 + [1.00, 1.00, 1.00, 2.00, 1.00])
    open_vals = np.full(30, 1.00)
    high_vals = np.full(30, 1.01)
    high_vals[28] = 1.04
    low_vals = np.full(30, 0.99)
    vol_vals = np.full(30, 100000.0)
    panel_t = backtest.Panel(
        open=pd.DataFrame({"510300": open_vals}, index=dates),
        high=pd.DataFrame({"510300": high_vals}, index=dates),
        low=pd.DataFrame({"510300": low_vals}, index=dates),
        close=pd.DataFrame({"510300": close_vals}, index=dates),
        volume=pd.DataFrame({"510300": vol_vals}, index=dates),
    )
    ma20_25 = float(panel_t.close["510300"].rolling(20).mean().iloc[25])
    sig = pd.DataFrame([{
        "date": dates[25],
        "code": "510300",
        "ma20": ma20_25,
        "atr": 0.02,
        "dev": -0.02,
        "pct": 0.01,
        "odds_ref": 2.0,
    }])

    res = backtest.run(
        panel_t, sig,
        backtest.Params(capital=3000.0, slippage_bps=0.0, target_mode="trailing", time_stop_days=10),
    )
    assert len(res["trades"]) == 1
    tr = res["trades"][0]
    assert tr.shares == 2900
    assert tr.exit_date == dates[28]
    assert tr.reason == "target"
    assert (res["equity"] >= 0).all()


# ---------- 4: data_processor ----------

def test_data_processor_holiday_staleness_qfq_cache_and_fix_breaks(home, monkeypatch):
    from core import data_processor as dp

    # 10 个工作日内（即使自然日超过 10 天，如春节/国庆长假）不应被 clean_data 误判为全库过期
    today = dt.date.today()
    last_bday = pd.bdate_range(end=today, periods=9)[0].date()
    df = _make_ohlcv(350, base=1.2, end_date=last_bday)
    cleaned = dp.clean_data(df)
    assert cleaned is not None

    # 显式传入 ref_date 为 last_bday + 15 天应判过期
    assert dp.clean_data(df, ref_date=last_bday + dt.timedelta(days=15)) is None

    # 同日更新价格后 get_qfq_display 缓存应失效重算
    hfq1 = df.copy()
    hfq1["原始收盘"] = hfq1["收盘"]
    q1 = dp.get_qfq_display("510300", hfq1)
    assert q1["收盘"].iloc[-1] == pytest.approx(hfq1["收盘"].iloc[-1])

    hfq2 = hfq1.copy()
    hfq2.loc[hfq2.index[-1], "收盘"] = float(hfq2["收盘"].iloc[-1]) + 0.25
    hfq2.loc[hfq2.index[-1], "原始收盘"] = float(hfq2["原始收盘"].iloc[-1]) + 0.15
    q2 = dp.get_qfq_display("510300", hfq2)
    assert q2["收盘"].iloc[-1] == pytest.approx(hfq2["原始收盘"].iloc[-1])

    # fix_breaks 遇到 0 / NaN / inf 不应产生 inf
    bad = df.iloc[:10].copy()
    bad.loc[2, "收盘"] = 0.0
    bad.loc[4, "收盘"] = np.nan
    fixed = dp.fix_breaks(bad)
    assert np.isfinite(fixed["收盘"].dropna()).all()

    # _etf_names_from_sina 不再使用 verify=False
    verify_calls = []

    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return [{"code": "510300", "name": "沪深300ETF"}]

    def _fake_get(*args, **kwargs):
        verify_calls.append(kwargs.get("verify", True))
        return _Resp()

    monkeypatch.setattr(dp.requests, "get", _fake_get)
    names = dp._etf_names_from_sina()
    assert names == {"510300": "沪深300ETF"}
    assert False not in verify_calls

    # fetch_sina 区分「无分红(ok=True)」与「接口失败(ok=False)」
    raw_mock = _make_ohlcv(10, base=1.0, end_date=today)
    monkeypatch.setattr(dp, "fetch_sina_raw", lambda sym: raw_mock.copy())
    monkeypatch.setattr(dp.time, "sleep", lambda *_: None)
    monkeypatch.setattr(dp, "_fetch_sina_adjust_factors", lambda sym, kind="hfq": ({}, True))
    _, adj_ok = dp.fetch_sina("510300")
    assert adj_ok is True
    monkeypatch.setattr(dp, "_fetch_sina_adjust_factors", lambda sym, kind="hfq": ({}, False))
    _, adj_fail = dp.fetch_sina("510300")
    assert adj_fail is False

    # load_all_clean 在长假区间保留全库，但剔除明显停牌/退市滞后的个别标的
    etf_dir = home / "data" / "ETF"
    fresh = _make_ohlcv(350, base=1.0, end_date=last_bday)
    stale_end = last_bday - dt.timedelta(days=25)
    stale = _make_ohlcv(350, base=1.0, end_date=stale_end)
    # 构造仅 1 只滞后标的情况确保其落入滞后过滤分支：
    # 用 clean_data 单测过长假，再用 monkeypatch clean_data 放行以验证 load_all_clean 的市场相对滞后剔除
    fresh.to_csv(etf_dir / "510300_正常.csv", index=False, encoding="utf-8-sig")
    stale.to_csv(etf_dir / "510999_滞后.csv", index=False, encoding="utf-8-sig")
    monkeypatch.setattr(dp, "clean_data", lambda d, ref_date=None: d.assign(日期=pd.to_datetime(d["日期"])))
    loaded = dp.load_all_clean()
    assert "510300" in loaded and "510999" not in loaded


# ---------- 5: forward_log ----------

def test_forward_log_timeout_day_and_breakeven(home):
    from core import forward_log as fl

    dates = pd.bdate_range("2026-09-01", periods=15).strftime("%Y-%m-%d").tolist()
    # 测试场景 A：保本触发（先涨过 be_trigger 1.035，再回落至 be_price 1.002，仍高于原始止损 0.96）
    closes_be = [1.00, 1.04, 1.001] + [1.001] * 12
    # 测试场景 B：未触及任何价位，共 15 天；time_stop_days=5 应在 dates[5] 超时而非 dates[-1]
    closes_to = [1.00, 1.01, 1.02, 1.01, 1.005, 1.015] + [0.80] * 9

    etf_dir = str(home / "data" / "ETF")
    pd.DataFrame({
        "日期": dates,
        "开盘": closes_be, "最高": closes_be, "最低": closes_be, "收盘": closes_be,
        "成交量": [100000] * 15, "原始收盘": closes_be,
    }).to_csv(os.path.join(etf_dir, "510300_300ETF.csv"), index=False, encoding="utf-8-sig")
    pd.DataFrame({
        "日期": dates,
        "开盘": closes_to, "最高": closes_to, "最低": closes_to, "收盘": closes_to,
        "成交量": [100000] * 15, "原始收盘": closes_to,
    }).to_csv(os.path.join(etf_dir, "510500_500ETF.csv"), index=False, encoding="utf-8-sig")

    d = {"signals": {
        dates[0]: [
            {
                "code": "510300", "name": "300ETF", "pool": "观察池", "date": dates[0],
                "close": 1.00, "stop": 0.96, "target": 1.08,
                "be_trigger": 1.035, "be_price": 1.002, "time_stop_days": 10,
                "status": "open", "returns": {},
            },
            {
                "code": "510500", "name": "500ETF", "pool": "推荐池", "date": dates[0],
                "close": 1.00, "stop": 0.90, "target": 1.20,
                "time_stop_days": 5, "status": "open", "returns": {},
            },
        ]
    }, "updated": None}
    fl.save(d)

    total, changed = fl.fill()
    assert total == 2
    assert changed > 0
    saved = fl.load()["signals"][dates[0]]
    s_be = next(x for x in saved if x["code"] == "510300")
    s_to = next(x for x in saved if x["code"] == "510500")

    assert s_be["status"] == "stopped"
    assert s_be["be_hit"] is True
    assert s_be["be_closed"] is True
    assert s_be["closed_day"] == dates[2]
    assert s_be["closed_price"] == 1.001

    assert s_to["status"] == "timeout"
    assert s_to["closed_day"] == dates[5]
    assert s_to["closed_price"] == 1.015


def test_forward_log_record_groups_by_signal_date(home):
    from core import forward_log as fl

    d1 = pd.DataFrame({"日期": ["2026-11-26"], "收盘": [1.0]})
    d2 = pd.DataFrame({"日期": ["2026-11-27"], "收盘": [2.0]})
    n, _ = fl.record(
        [{"code": "510300", "name": "A", "price": 1.0}],
        [{"code": "510500", "name": "B", "price": 2.0}],
        data_dict={"510300": d1, "510500": d2},
    )
    assert n == 2
    sigs = fl.load()["signals"]
    assert "2026-11-26" in sigs and len(sigs["2026-11-26"]) == 1
    assert "2026-11-27" in sigs and len(sigs["2026-11-27"]) == 1


# ---------- 6: holdings ----------

def test_holdings_validation_and_same_day_sell_no_overwrite(home):
    from core import holdings as hd

    assert hd.buy("510300", -1.0, 100)[0] is False
    assert hd.buy("510300", 0.0, 100)[0] is False
    assert hd.buy("510300", 1.2, 0.5)[0] is False
    assert hd.buy("510300", 1.2, 0)[0] is False
    assert hd.buy("510300", 1.2, 100, day="bad-date")[0] is False
    assert hd.buy("510300", 1.2, 100, day="2026-02-30")[0] is False
    assert hd.buy("510300", 1.2, 100, plan="not-a-dict")[0] is False

    ok1, _ = hd.buy("510300", 1.20, 1000, day="2026-11-26", note="一")
    assert ok1
    assert hd.sell("510300", price=-1.0, day="2026-11-26")[0] is False
    assert hd.sell("510300", price=1.25, day="2026-11-26")[0] is True

    ok2, _ = hd.buy("510300", 1.22, 1000, day="2026-11-26", note="二")
    assert ok2
    assert hd.sell("510300", price=1.30, day="2026-11-26")[0] is True

    closed = hd.load_closed()
    assert "510300@2026-11-26" in closed
    assert "510300@2026-11-26#2" in closed
    assert closed["510300@2026-11-26"]["notes"] == "一"
    assert closed["510300@2026-11-26#2"]["notes"] == "二"


# ---------- 7: pool_manager ----------

def test_pool_manager_longest_keyword_wins():
    from core import pool_manager

    assert pool_manager._get_name_keyword("创业板50ETF") == "创业板50"
    assert pool_manager._get_name_keyword("创业板ETF") == "创业板"
    assert pool_manager._get_name_keyword("中证房地产ETF") == "地产"
    assert pool_manager._get_name_keyword("地产ETF") == "地产"


# ---------- 9: tools/配对回测.py ----------

def test_pair_backtest_reserves_fee_and_deducts_entry_fee(tmp_path):
    # 生成一对满足均值回归条件的样本，检验 cash>=0 与 pnl==净值变化
    dates = pd.bdate_range("2023-01-03", periods=450)
    t = np.arange(len(dates), dtype=float)
    base = 1.0 + 0.0002 * t
    osc = 0.08 * np.sin(2 * np.pi * t / 40.0)
    c_a = base * np.exp(osc)
    c_b = base * np.exp(-osc)

    etf_dir = tmp_path / "ETF"
    etf_dir.mkdir()
    pd.DataFrame({"日期": dates.strftime("%Y-%m-%d"), "收盘": c_a}).to_csv(
        etf_dir / "510300_甲ETF.csv", index=False, encoding="utf-8-sig"
    )
    pd.DataFrame({"日期": dates.strftime("%Y-%m-%d"), "收盘": c_b}).to_csv(
        etf_dir / "510500_乙ETF.csv", index=False, encoding="utf-8-sig"
    )

    pair_file = tmp_path / "pairs.txt"
    pair_file.write_text("510300,510500,测试\n", encoding="utf-8")

    bt_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "配对回测.py")
    script = (
        "import sys\n"
        f"sys.argv = ['配对回测.py', {str(pair_file)!r}]\n"
        f"code = open({bt_path!r}, encoding='utf-8').read()\n"
        f"code = code.replace('D = os.path.join(BASE, \"data\", \"ETF\")', {f'D = {str(etf_dir)!r}'!r})\n"
        f"ns = {{'__name__': '__main__', '__file__': {bt_path!r}}}\n"
        "exec(code, ns)\n"
        "t = ns['t']; eq = ns['eq']\n"
        "assert not t.empty\n"
        "assert ns['cash'] >= -1e-9\n"
        "assert (eq >= 0).all()\n"
        "if ns['pos'] is None:\n"
        "    diff = abs(float(t['pnl'].sum()) - (float(eq.iloc[-1]) - ns['CAPITAL0']))\n"
        "    assert diff < 1e-6, f'pnl sum mismatch: {diff}'\n"
    )
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
