"""补充 core 覆盖（E-42 续）：analyzer / strategy2 / data_processor / watcher。"""
import os

import numpy as np
import pandas as pd
import pytest


def _ohlcv(n=320, base=1.0, drift=0.0008, seed=11, vol_scale=1.0):
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2024-01-01", periods=n)
    close = base * (1 + np.cumsum(rng.normal(drift, 0.010, n)))
    open_ = close * (1 + rng.normal(0, 0.002, n))
    high = np.maximum(open_, close) * (1 + abs(rng.normal(0, 0.004, n)))
    low = np.minimum(open_, close) * (1 - abs(rng.normal(0, 0.004, n)))
    vol = np.abs(rng.normal(1e6 * vol_scale, 2e5, n))
    return pd.DataFrame({
        "日期": dates.strftime("%Y-%m-%d"),
        "开盘": open_, "最高": high, "最低": low, "收盘": close,
        "成交量": vol, "原始收盘": close * 0.9,
        "清洗": "ok", "复权": "hfq", "来源": "test",
    })


# ---------------- analyzer ----------------

def test_analyzer_indicators_and_scores():
    from core import analyzer as an

    df = an.add_indicators(_ohlcv(200))
    for col in ("MA5", "MA10", "MA20", "MA60", "DIF", "DEA", "MACD",
                "RSI", "BOLL_UP", "BOLL_DN", "BOLL_POS", "ATR", "VOL_MA5", "VOL_MA20"):
        assert col in df.columns

    row = df.iloc[-1]
    tech = an.calc_tech_score(row, df)
    assert 0 <= tech <= 100
    assert 0 <= an.calc_tech_score(row) <= 100        # 无 df 走 row 分支

    # 均线不足（MA60 为 NaN）直接 0
    short = an.add_indicators(_ohlcv(30))
    assert an.calc_tech_score(short.iloc[-1], short) == 0

    prev = df["收盘"].iloc[-2]
    assert 0 <= an.calc_fund_score(row, prev) <= 75
    assert an.calc_fund_score(row, None) in (30, 75)

    fund_na = row.copy()
    fund_na["VOL_MA20"] = np.nan
    assert an.calc_fund_score(fund_na, prev) == 50


def test_analyzer_ma_macd_rsi_boll_branches():
    from core import analyzer as an

    assert an._ma_score(4, 3, 2, 1) == 40
    assert an._ma_score(4, 3, 2, np.nan) == 0
    assert an._ma_score(3, 1, 2, 0.5) == 20
    assert an._ma_score(2, 1, 0.5, 0.4) == 40
    assert an._ma_score(3, 2.5, 2, 2.2) == 30
    assert an._ma_score(1, 2, 3, 4) == 5

    assert an._rsi_score(80) == 5
    assert an._rsi_score(65) == 10
    assert an._rsi_score(52) == 15
    assert an._rsi_score(40) == 15
    assert an._rsi_score(35) == 10
    assert an._rsi_score(20) == 5
    assert an._rsi_score(np.nan) == 0

    assert an._boll_score(1.1) == 0
    assert an._boll_score(0.85) == 5
    assert an._boll_score(0.75) == 10
    assert an._boll_score(0.5) == 15
    assert an._boll_score(0.25) == 10
    assert an._boll_score(0.15) == 5
    assert an._boll_score(0.05) == 0
    assert an._boll_score(np.nan) == 0


def test_analyzer_market_sentiment_and_risk():
    from core import analyzer as an

    up = {"a": _ohlcv(10, drift=0.01, seed=1), "b": _ohlcv(10, drift=0.01, seed=2)}
    down = {"a": _ohlcv(10, drift=-0.01, seed=3), "b": _ohlcv(10, drift=-0.01, seed=4)}
    assert an.calc_market_sentiment(up) > an.calc_market_sentiment(down)
    assert an.calc_market_sentiment({}) == 50
    assert an.calc_market_sentiment({"a": _ohlcv(1)}) == 50

    df = an.add_indicators(_ohlcv(200))
    row = df.iloc[-1]
    assert 0 <= an.calc_risk_score(row, 30, 4, 60) <= 100
    assert an.calc_risk_score(row, 90, 7, 90) <= 30

    levels = an.calc_risk_adjusted_levels(df, 20)
    assert levels["risk_level"] == "低" and levels["stop_loss"] < row["收盘"]
    assert an.calc_risk_adjusted_levels(df, 50)["risk_level"] == "中"
    assert an.calc_risk_adjusted_levels(df, 80)["risk_level"] == "高"

    no_atr = df.copy()
    no_atr.loc[no_atr.index[-1], "ATR"] = np.nan
    assert an.calc_risk_adjusted_levels(no_atr, 20) is None

    score, odds, stop, target = an.calc_odds_score(df)
    assert score > 0 and odds > 0 and stop < row["收盘"] < target
    no_atr2 = df.copy()
    no_atr2.loc[no_atr2.index[-1], "ATR"] = 0.0
    assert an.calc_odds_score(no_atr2) == (0, 0, 0, 0)


def test_analyzer_conditions_and_analyze_all():
    from core import analyzer as an

    data = {"510300": _ohlcv(300, seed=5), "512480": _ohlcv(300, seed=6)}
    results, senti, market = an.analyze_all(data)
    assert len(results) == 2 and 0 <= senti <= 100 and 0 <= market <= 100
    r = results[0]
    assert r["price_basis"] == "hfq"
    assert set(r["conditions"]) >= {"均线多头", "MACD金叉", "量价配合", "赔率≥2.5", "评分≥75", "市场≥60"}
    assert an.analyze_all({}) == ([], 50, 50)

    df = an.add_indicators(_ohlcv(300, seed=7))
    row = df.iloc[-1]
    sat, cond = an.check_conditions(row, df, 70, 3.0, 80,
                                    hist_stats={10: {"count": 8, "win_rate": 0.6, "avg_return": 0.01}})
    assert sat == sum(cond.values())
    assert cond["历史匹配"] is True

    sat2, cond2 = an.check_conditions(row, df.iloc[:30], 50, 1.0, 50)
    assert cond2["评分≥75"] is False and cond2["赔率≥2.5"] is False
    assert an._eval_hist_match(None) is False
    assert an._eval_hist_match(_ohlcv(30)) is False


# ---------------- strategy2 ----------------

def test_strategy2_plan_and_gate():
    from core import strategy2 as s2

    p = s2.make_plan(1.0, 0.03, 1.10, 3000)
    assert p and p["shares"] >= 100
    assert p["stop"] < 1.0 < p["target"] <= 1.10
    assert p["ok_odds"] is True
    assert s2.make_plan(1.0, 0.02, 1.005, 3000) is None      # 目标空间 <1.5%
    assert s2.make_plan(1.0, 0.03, 0.9, 3000) is None        # MA20 在下方
    assert s2.make_plan(0, 0.03, 1.1, 3000) is None
    assert s2.make_plan(1.0, 0, 1.1, 3000) is None
    assert s2.make_plan(1.0, 0.03, 1.1, 50) == {"shares": 0}  # 买不起 1 手

    txt = s2.plan_text(p)
    assert "止损" in txt and "放弃" in txt and "赔率" in txt

    assert s2.breakeven_price(1.0, 1000) >= 1.0
    assert s2.fee(1000) == s2.MIN_FEE
    assert s2.fee(100000) > s2.MIN_FEE

    assert s2.check_hammer_or_cross({"开盘": 1, "收盘": 1, "最低": 0.9}) is True
    assert s2.check_hammer_or_cross({"开盘": 1, "收盘": 1.1, "最低": 1.0}) is False


def test_strategy2_analyze_all_and_stats():
    from core import strategy2 as s2

    data = {"510300": _ohlcv(300, seed=8), "512480": _ohlcv(300, seed=9)}
    results, senti, market = s2.analyze_all(data, gate=False)
    assert results and 0 <= senti <= 100
    r = results[0]
    assert r["price_basis"] == "raw"
    assert set(r["gate"]) == set(s2.GATE_NAMES)
    assert s2.analyze_all({}) == ([], 50, 50)

    st = s2.build_stats(results, 3000)
    assert st["total"] == len(results)
    assert any(k in s2.format_stats(st) for k in s2.GATE_NAMES)
    assert s2.format_stats(None) == ""
    assert s2.last_stats(results)["total"] == len(results)

    d = s2.add_indicators(_ohlcv(300, seed=10))
    assert "乖离率" in d.columns
    assert s2.calc_deviation_percentile(d) is not None
    assert s2.calc_deviation_percentile(_ohlcv(10)) is None
    assert s2.check_market_ok(None) is False
    assert s2.check_market_ok(_ohlcv(30)) is False


# ---------------- data_processor ----------------

def test_data_processor_clean_and_csv_roundtrip(home, monkeypatch):
    from config import settings as cfg
    from core import data_processor as dp

    monkeypatch.setattr(cfg, "ETF_DATA_DIR", str(home / "data" / "ETF"))
    df = _ohlcv(350, seed=12)
    path = dp.save_etf_data("510300", df, name="沪深300", adjusted=True)
    assert path and path.endswith(".csv")
    files = dp.find_etf_files("510300")
    assert files
    back = dp.load_local_data("510300")
    assert len(back) == len(df) and "复权" in back.columns

    ref = str(pd.to_datetime(back["日期"]).max().date())      # 数据是历史样本，指定基准日
    cleaned = dp.clean_data(back, ref_date=ref)
    assert cleaned is not None and "清洗" in cleaned.columns
    assert dp.clean_data(pd.DataFrame()) is None
    assert dp.clean_data(back.drop(columns=["成交量"])) is None
    orig_clean = dp.clean_data
    monkeypatch.setattr(dp, "clean_data", lambda d, ref_date=ref: orig_clean(d, ref_date=ref_date))
    loaded = dp.load_codes_clean(["510300"])
    assert "510300" in loaded and len(loaded["510300"]) == len(df)
    assert dp.load_local_data("000000") is None


def test_data_processor_qfq_display_and_cache(home, monkeypatch):
    from config import settings as cfg
    from core import data_processor as dp

    monkeypatch.setattr(cfg, "ETF_DATA_DIR", str(home / "data" / "ETF"))
    df = _ohlcv(120, seed=13)
    df["原始收盘"] = df["收盘"] - 0.05
    q = dp.to_qfq(df)
    assert abs(float(q["收盘"].iloc[-1]) - float(df["原始收盘"].iloc[-1])) < 1e-6

    disp = dp.get_qfq_display("510300", df)
    assert disp is not None and len(disp) > 0
    assert (home / "data" / "cache" / "qfq").exists()

    dp.clean_qfq_cache({"510300"})
    dp.clean_qfq_cache([])


def test_data_processor_calendar_and_target(home, monkeypatch):
    from config import settings as cfg
    from core import data_processor as dp

    monkeypatch.setattr(cfg, "CACHE_DIR", str(home / "data" / "cache"))
    os.makedirs(cfg.CACHE_DIR, exist_ok=True)
    dates = {d.date() for d in pd.bdate_range("2025-01-01", "2025-12-31")}
    dp._save_cached_calendar(dates)
    got = dp.get_trade_calendar(refresh_online=False)
    assert len(got) > 100

    target = dp.get_target_date(now=pd.Timestamp("2025-06-07 12:00").to_pydatetime(),
                                refresh_online=False)
    assert target is not None
    assert str(target)[:10] <= "2025-06-07"

    assert dp._parse_trade_date("2025-06-06") is not None
    assert dp._parse_trade_date(None) is None
    assert dp._parse_trade_date("bad") is None
    assert dp._weekday_target_date(pd.Timestamp("2025-06-07").to_pydatetime()) is not None


def test_data_processor_helpers(home, monkeypatch):
    from core import data_processor as dp

    assert dp.ak_available() in (True, False)
    with pytest.raises(AttributeError):
        dp._ak(("不存在的函数",))
    assert isinstance(dp.get_all_etf_names(), dict)
    assert dp.apply_adjustment(_ohlcv(5), {}, "hfq").shape[0] == 5


# ---------------- watcher ----------------

def test_watcher_analyze_and_state(home, monkeypatch):
    from config import settings as cfg
    from core import watcher as w

    monkeypatch.setattr(cfg, "CACHE_DIR", str(home / "data" / "cache"))
    n = 240
    rng = np.random.default_rng(21)
    close = 1.0 * (1 + np.cumsum(rng.normal(0, 0.002, n)))
    df = pd.DataFrame({
        "时间": pd.date_range("2025-06-02 09:35", periods=n, freq="5min"),
        "开": close, "高": close * 1.001, "低": close * 0.999, "收": close,
        "量": 1000.0, "额": close * 1000.0,
    })
    a = w.analyze("510300", df, stop=0.5, target=2.0, name="沪深300")
    assert a["code"] == "510300"
    assert set(a) >= {"price", "score", "verdict", "chg_pct", "chg15", "chg30", "vwap"}
    assert w.verdict_of(3) == "强势上攻" and w.verdict_of(-5) == "弱势下探"
    assert isinstance(w.format_lines(a), list)

    state = {"510300": {"last_score": 50}}
    fired = w.check_alerts(a, state)
    assert isinstance(fired, list)
    assert isinstance(w.load_state(), dict)

    w.save_cache("510300", df)
    assert w.load_cache("510300") is not None
    assert w.in_session(pd.Timestamp("2025-06-02 10:00").to_pydatetime()) in (True, False)
    assert w._cache_root() and w._min_dir()


def test_watcher_analyze_degenerate(home, monkeypatch):
    from config import settings as cfg
    from core import watcher as w

    monkeypatch.setattr(cfg, "CACHE_DIR", str(home / "data" / "cache"))
    flat = pd.DataFrame({
        "时间": pd.date_range("2025-06-02 09:35", periods=5, freq="5min"),
        "开": [1.0] * 5, "高": [1.0] * 5, "低": [1.0] * 5, "收": [1.0] * 5,
        "量": [0.0] * 5, "额": [0.0] * 5,
    })
    a = w.analyze("510300", flat)
    assert isinstance(a["score"], float)


def test_e53_odds_bases_are_labelled():
    """E-53：两套赔率口径必须能从字段与展示上区分开"""
    from core import analyzer as an, strategy2 as s2, report

    data = {"510300": _ohlcv(300, seed=31), "512480": _ohlcv(300, seed=32)}
    s1_results, _, _ = an.analyze_all(data)
    s2_results, _, _ = s2.analyze_all(data, gate=False)

    assert s1_results[0]["odds_basis"] == an.ODDS_BASIS == "s1_2atr_stop_4atr_target"
    assert "odds_s1" in s1_results[0] and "base_odds" not in s1_results[0]
    assert s2_results[0]["odds_basis"] == s2.ODDS_BASIS == "s2_atr_clamped_net"
    assert s2_results[0]["odds_s2"] == s2_results[0]["odds_net"]

    assert report._fmt_odds(2.0, "s2_atr_clamped_net").endswith("（策略2 · 扣双边佣金）")
    assert report._fmt_odds(2.0, "s1_2atr_stop_4atr_target").endswith("（策略1 · 2ATR止损/4ATR目标）")
    assert report._fmt_odds(2.0) == "2.00 : 1"
    assert report._fmt_odds(None) == "-"
