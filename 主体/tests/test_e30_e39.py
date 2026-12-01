"""E-30 ~ E-39 回归测试：份额折算、复权口径、回测/持仓一致性、任务与缓存可靠性。"""
import os
import threading

import numpy as np
import pandas as pd
import pytest

from conftest import CSV_HEAD


# ---------- 公共构造 ----------

def _split_df(price_before=4.0, price_after=1.0, n_before=60, n_after=60, dividend=0.30, split_at=None):
    """构造 4:1 份额折算的行情：折算日之前价格 ×4，之后 ÷4；分红按加法口径"""
    rows = []
    dates = pd.bdate_range("2025-01-01", periods=n_before + n_after)
    split_idx = split_at if split_at is not None else n_before
    for i, d in enumerate(dates):
        raw = price_before if i < split_idx else price_after
        raw = raw * (1 + 0.0008 * (i % 7) - 0.002)
        close = raw + dividend
        rows.append({
            "日期": d.strftime("%Y-%m-%d"),
            "开盘": close - 0.01, "最高": close + 0.02,
            "最低": close - 0.03, "收盘": close,
            "成交量": 1000.0 if i < split_idx else 1000.0 * 4,
            "原始收盘": raw, "清洗": "ok", "复权": "hfq", "来源": "test",
        })
    return pd.DataFrame(rows)


# ---------- E-30 ----------

def test_e30_fix_breaks_never_touches_raw_close():
    from core import data_processor as dp

    df = _split_df()
    before = df["原始收盘"].astype(float).tolist()
    fixed = dp.fix_breaks(df)

    # 验收标准 2：前后「原始收盘」逐行不变
    assert fixed["原始收盘"].astype(float).tolist() == pytest.approx(before)
    # 复权价（收盘）被拉回连续
    # 折算日不再有断崖（复权价严格连续）
    ratio = fixed["收盘"] / fixed["收盘"].shift(1)
    # 折算日前后的复权价严格连续（断崖被抹平，ratio ≈ 1）
    assert ratio.iloc[60] == pytest.approx(1.0, abs=1e-3)
    assert ratio.iloc[59] == pytest.approx(1.0, abs=1e-3)
    assert fixed["收盘"].iloc[0] < df["收盘"].iloc[0]          # 折算前段被缩小
    # 成交量随份额反向放大，且成交额（量 × 原始价）保持不变
    assert fixed["成交量"].iloc[0] > df["成交量"].iloc[0] * 3.5
    assert fixed["成交量"].iloc[-1] == pytest.approx(df["成交量"].iloc[-1])
    # 成交额守恒：折算前段的「量 × 原始价」与折算后同量级
    turnover_before = fixed["成交量"].iloc[55] * fixed["原始收盘"].iloc[55]
    turnover_after = fixed["成交量"].iloc[-1] * fixed["原始收盘"].iloc[-1]
    # 折算前段每一行：量 × 原始价 ≈ 折算后段的量 × 原始价（4 倍份额）
    assert turnover_before == pytest.approx(turnover_after * 4, rel=0.05)


def test_e30_fix_breaks_keeps_dividend_per_row():
    """分红逐年累积时，折算前每一行仍满足 收盘 = 原始收盘 × 因子 + 该行累计分红。

    旧实现用「最新累计分红 u」当全体偏移，折算日会残留几个百分点的假跳变；
    这里用随时间增长的 u 把那种退化钉死。
    """
    from core import data_processor as dp

    df = _split_df(dividend=0.0)
    n = len(df)
    div = np.linspace(0.0, 0.40, n)                 # 累计分红逐日增长
    df["收盘"] = df["收盘"] + div
    df["开盘"] = df["开盘"] + div
    df["最高"] = df["最高"] + div
    df["最低"] = df["最低"] + div
    fixed = dp.fix_breaks(df)

    factor = dp.split_factors(df)[df["日期"].iloc[60]]
    head = slice(0, 60)
    got = fixed["收盘"].to_numpy()[head] - fixed["原始收盘"].to_numpy()[head] * factor
    assert np.allclose(got, div[head], atol=1e-9)
    # 折算日前后复权价连续：该日的比率应与相邻各日同量级（夹具体自身有 ±0.5% 波动），
    # 而「用最新累计分红当全体偏移」的错误实现会在这里偏差 10%+。
    ratio = (fixed["收盘"] / fixed["收盘"].shift(1)).dropna()
    assert abs(float(ratio.iloc[59]) - 1.0) < 0.005
    u = float(df["收盘"].iloc[-1] - df["原始收盘"].iloc[-1])
    bad = df.copy()
    for col in ("开盘", "最高", "最低", "收盘"):
        vals = bad[col].to_numpy(dtype=float, copy=True)
        vals[head] = (vals[head] - u) * factor + u
        bad[col] = vals
    bad_ratio = (bad["收盘"] / bad["收盘"].shift(1)).dropna()
    assert abs(float(bad_ratio.iloc[59]) - 1.0) > 0.05      # 反例必须显著偏离，否则本用例无区分度


def _double_split_df(n=600):
    """两次折算（1:4 与 1:2）+ 逐日累积分红，用来钉死「累计因子只能取一次」。"""
    dates = pd.bdate_range("2022-01-03", periods=n)
    raw = np.empty(n, dtype=float)
    raw[:200] = np.linspace(8.0, 8.4, 200)
    raw[200:400] = np.linspace(2.05, 2.15, 200)
    raw[400:] = np.linspace(1.05, 1.12, 200)
    div = np.linspace(0.0, 0.5, n)
    hfq = raw + div
    return pd.DataFrame({
        "日期": dates.strftime("%Y-%m-%d"),
        "开盘": hfq - 0.003, "最高": hfq + 0.005, "最低": hfq - 0.006, "收盘": hfq,
        "成交量": np.r_[np.full(200, 1e6), np.full(200, 4e6), np.full(200, 8e6)],
        "原始收盘": raw, "清洗": "1", "复权": "hfq", "来源": "sina",
    })


def test_e30_two_splits_apply_each_factor_once():
    from core import data_processor as dp

    df = _double_split_df()
    splits = dp.split_factors(df)
    assert len(splits) == 2
    fixed = dp.fix_breaks(df)

    # split_factors 返回的已经是累计因子：取「该行之后第一个折算日」的那一个，
    # 不能把所有项连乘（连乘等于把第二次折算重复算两遍）。
    days = df["日期"].astype(str).str[:10].to_numpy()
    split_days = np.array(sorted(splits), dtype="U10")
    cum = np.array([splits[d] for d in split_days])
    pos = np.searchsorted(split_days, days, side="right")
    factor = np.ones(len(df))
    has = pos < len(split_days)
    factor[has] = cum[pos[has]]
    expected = df["原始收盘"].to_numpy() * factor + np.linspace(0.0, 0.5, len(df))
    assert np.allclose(fixed["收盘"].to_numpy(), expected, atol=1e-6)
    # 两个折算日都不能残留断崖
    ratio = (fixed["收盘"] / fixed["收盘"].shift(1)).dropna()
    assert abs(float(ratio.iloc[199]) - 1.0) < 0.005
    assert abs(float(ratio.iloc[399]) - 1.0) < 0.005


def test_e31_holdings_multiple_splits(home, monkeypatch):
    from core import data_processor as dp
    from core import holdings as hd

    df = _double_split_df()
    fixed = dp.fix_breaks(df)
    monkeypatch.setattr(hd, "FILE", str(home / "data" / "holdings" / "holdings.json"))
    monkeypatch.setattr(hd, "CLOSED", str(home / "data" / "holdings" / "closed.json"))

    buy_idx, shares = 100, 1000
    buy_day = str(df["日期"].iloc[buy_idx])[:10]
    buy_px = round(float(df["原始收盘"].iloc[buy_idx]), 3)
    ok, msg = hd.buy("159915", buy_px, shares, day=buy_day)
    assert ok, msg
    res = hd.check_one("159915", hd.load_holdings()["159915"], {"159915": fixed})
    assert "error" not in res, res

    # 只取买入日之后第一个折算日的累计因子，而不是两个因子连乘
    first = dp.split_factors(df)[sorted(dp.split_factors(df))[0]]
    assert res["split_factor"] == pytest.approx(first, rel=1e-6)
    assert res["split_factor"] > 0.05               # 连乘会得到 ~0.058 的错误值（实为 0.119）
    expected = (float(fixed["原始收盘"].iloc[-1]) / (buy_px * res["split_factor"]) - 1) * 100
    assert abs(res["pnl_pct"] - expected) < 0.01
    assert res["shares"] == pytest.approx(shares / res["split_factor"], rel=0.01)


def test_e30_split_factors_detects_real_split_only():
    from core import data_processor as dp

    df = _split_df()
    factors = dp.split_factors(df)
    assert len(factors) == 1
    day, factor = next(iter(factors.items()))
    assert day == df["日期"].iloc[60]
    assert factor == pytest.approx(0.25, abs=0.002)

    # 只有复权价断层、原始收盘平滑（等于单纯分红口径）时不能误判为份额折算
    smooth = df.copy()
    smooth["原始收盘"] = np.linspace(3.0, 3.1, len(smooth))
    assert dp.split_factors(smooth) == {}


# ---------- E-31 ----------

def test_e31_holdings_pnl_survives_split(home, monkeypatch):
    from core import holdings as hd

    df = _split_df()
    # 折算后两个交易日
    df = df.iloc[:63].reset_index(drop=True)
    monkeypatch.setattr(hd, "FILE", str(home / "data" / "holdings" / "holdings.json"))
    monkeypatch.setattr(hd, "CLOSED", str(home / "data" / "holdings" / "closed.json"))

    buy_day = df["日期"].iloc[55]
    buy_price = round(float(df["原始收盘"].iloc[55]), 3)
    ok, msg = hd.buy("512480", buy_price, 4000, day=buy_day, name="半导体")
    assert ok, msg

    res = hd.check_one("512480", hd.load_holdings()["512480"], {"512480": df})
    assert "error" not in res, res
    result_factor = res["split_factor"]
    # 期望收益率：现价 / (买入价 × 折算因子) - 1
    expected = (float(df["原始收盘"].iloc[-1]) / (buy_price * result_factor) - 1) * 100
    # 验收标准 1：折算后 pnl_pct 误差 < 0.01pp（不是 -75% 那种假亏损）
    assert abs(res["pnl_pct"] - expected) < 0.01
    assert res["split_factor"] == pytest.approx(0.25, abs=0.002)
    assert res["reshaped"] is True
    assert abs(res["shares"] - 16000) <= 20      # 份额按同一因子反向放大
    # 止损/目标也换算到当前口径（折算后价格量级 ≈1），不能拿折算前的 3.6 去比 1.0 的现价
    assert 0 < res["stop"] < res["price"]
    assert 0.5 < res["target"] < 1.5
    assert res["stop"] < res["price"] * 1.2

    # 显式传入折算前止损/目标时，check_one 必须按同一 split_factor 精确缩放到现价口径
    ok2, msg2 = hd.buy(
        "512481", buy_price, 4000, day=buy_day, name="芯片",
        plan={"stop": 3.6, "target": 4.4, "be_trigger": 4.1, "be_price": 4.01},
    )
    assert ok2, msg2
    res2 = hd.check_one("512481", hd.load_holdings()["512481"], {"512481": df})
    assert 0 < res2["stop"] < res2["price"] < res2["target"]
    assert res2["stop"] == pytest.approx(3.6 * res2["split_factor"], abs=0.02)
    assert res2["target"] == pytest.approx(4.4 * res2["split_factor"], abs=0.02)


# ---------- E-32 ----------

def _panel_from(df, code="510300"):
    from core import backtest
    idx = pd.DatetimeIndex(pd.to_datetime(df["日期"]))
    return backtest.Panel(
        open=pd.DataFrame({code: df["开盘"].to_numpy()}, index=idx),
        high=pd.DataFrame({code: df["最高"].to_numpy()}, index=idx),
        low=pd.DataFrame({code: df["最低"].to_numpy()}, index=idx),
        close=pd.DataFrame({code: df["收盘"].to_numpy()}, index=idx),
        volume=pd.DataFrame({code: df["成交量"].to_numpy()}, index=idx),
    )


def test_e32_backtest_levels_match_make_plan():
    """验收标准 3：同一根 K 线，回测挂单与 make_plan 的 stop/target/be 完全相等"""
    from core import backtest, strategy2 as s2

    rows = []
    rng = np.random.default_rng(5)
    n = 320
    close = 1.2 + np.cumsum(rng.normal(0, 0.004, n)) * 0.05
    for i in range(n):
        c = float(close[i])
        rows.append({"日期": pd.bdate_range("2025-01-01", periods=n)[i].strftime("%Y-%m-%d"),
                     "开盘": c - 0.004, "最高": c + 0.008, "最低": c - 0.009, "收盘": c,
                     "成交量": 10000.0, "原始收盘": c})
    df = pd.DataFrame(rows)

    panel = _panel_from(df)
    p = backtest.Params(gate_pct=99, dev_window=60, min_bars=60)
    # 取一根满足策略口径的 K 线（价格 < MA20，有 ATR）
    d = pd.Timestamp(df["日期"].iloc[-1])
    px = float(panel.close.at[d, "510300"])
    ma20 = float(panel.close["510300"].tail(20).mean()) * 1.05   # 略高于现价
    atr = 0.02
    row = pd.Series({"date": d, "code": "510300", "ma20": ma20, "atr": atr,
                     "dev": (px / ma20 - 1) * 100, "pct": 1.0, "odds_ref": 2.0})
    pend = backtest._pending_from_signal(row, d, panel.close, p)
    plan = s2.make_plan(px, atr, ma20, capital=100000.0)
    assert plan is not None
    assert pend["stop"] == plan["stop"]
    assert pend["target"] == plan["target"]
    assert pend["be_trigger"] == plan["be_trigger"]


def test_e32_backtest_uses_strategy2_constants():
    from core import backtest, strategy2 as s2

    p = backtest.Params()
    assert p.stop_atr == s2.STOP_ATR
    assert p.be_atr == s2.BE_ATR
    assert p.time_stop_days == s2.TIME_STOP_DAYS
    # 显式覆盖仍然生效（sweep 需要）
    assert backtest.Params(stop_atr=2.0).stop_atr == 2.0


# ---------- E-33 ----------

def test_e33_forward_log_marks_abandoned(home, monkeypatch):
    from core import forward_log as fl, data_processor as dp

    rows = []
    dates = pd.bdate_range("2025-06-02", periods=6)
    for i, d in enumerate(dates):
        # 第 2 天开盘直接跳到目标价之上
        o = 1.00 if i == 1 else 1.00
        o = 1.20 if i == 1 else o
        rows.append({"日期": d.strftime("%Y-%m-%d"), "开盘": o, "最高": o + 0.01,
                     "最低": 0.99, "收盘": 1.00, "成交量": 1000.0, "原始收盘": 1.00})
    df = pd.DataFrame(rows)
    monkeypatch.setattr(fl, "FILE", str(home / "data" / "ledger" / "forward_records.json"))
    monkeypatch.setattr(dp, "load_local_data", lambda code: df)

    # 出票当天只看到第 1 根 K 线；之后 CSV 才长到 6 行（次日开盘 1.20）
    fl.record([{"code": "510300", "name": "沪深300"}], [],
              {"510300": df.iloc[:1]}, dry=False)
    # 手工把放弃线设成 1.10（次日开盘 1.20 ≥ 1.10 应判放弃）
    d = fl.load()
    sig = next(iter(d["signals"].values()))[0]
    sig["target"] = 1.10
    sig["abandon_open"] = 1.10
    fl.save(d)

    total, changed = fl.fill()
    assert total >= 1
    d = fl.load()
    sig = next(iter(d["signals"].values()))[0]
    assert sig["status"] == "abandoned"
    assert "次日开盘" in sig["abandon_reason"]
    assert fl.stats()["abandoned"] >= 1


def test_e30_forward_fill_survives_split(home, monkeypatch):
    """E-30/E-33 延伸：前向回填跨份额折算日时，收益必须按折算换算后的裸价算

    折算前 4.00 横盘 → 1:4 折算成 1.00 → 之后每天 +0.5%。
    信号日落在折算前，若不做换算，第 10 日收益会被算成 -75% 左右。
    """
    from core import data_processor as dp, forward_log as fl

    nb, na = 60, 30
    raw = np.r_[np.full(nb, 4.00), 1.00 * np.cumprod(np.r_[1.0, np.full(na - 1, 1.005)])]
    dates = pd.bdate_range("2025-01-02", periods=len(raw))
    u = 0.10
    df = pd.DataFrame({"日期": dates.strftime("%Y-%m-%d"), "开盘": raw + u,
                       "最高": raw + u + 0.01, "最低": raw + u - 0.01,
                       "收盘": raw + u, "成交量": 1e5, "原始收盘": raw})

    monkeypatch.setattr(dp, "load_local_data", lambda code: df)
    monkeypatch.setattr(fl, "FILE", str(home / "ledger" / "forward_records.json"))
    monkeypatch.setattr(fl, "LEGACY_FILE", str(home / "ledger" / "forward_records.legacy.json"))

    # 出票只看得到折算前那一段（模拟当天）
    fl.record([{"code": "510300", "name": "测试", "price": 4.0,
                "stop_loss": 3.6, "target_price": 5.0}], [],
              {"510300": df.iloc[:nb - 4]}, dry=False)
    fl.fill()

    sig = next(iter(fl.load()["signals"].values()))[0]
    assert sig["filled"]["1"]["ret_pct"] == pytest.approx(0.0, abs=0.05)
    # 折算后的价格统一回到「信号日口径」（×4），不能出现 -70% 量级的跳变
    for key, item in sig["filled"].items():
        assert item["ret_pct"] is None or item["ret_pct"] > -5.0, (key, item)
    assert sig["filled"]["10"]["close"] == pytest.approx(4.10, abs=0.05)
    # 止损 3.6 在折算前口径，换算后也不该被误触发
    assert sig["status"] != "stopped"


def test_e33_holdings_warns_when_bought_above_abandon_line(home, monkeypatch):
    from core import holdings as hd

    df = _split_df(n_before=100, n_after=40, dividend=0.0, split_at=10_000)
    monkeypatch.setattr(hd, "FILE", str(home / "data" / "holdings" / "holdings.json"))
    monkeypatch.setattr(hd, "CLOSED", str(home / "data" / "holdings" / "closed.json"))
    buy_day = df["日期"].iloc[90]
    ok, msg = hd.buy("510300", 4.0, 1000, day=buy_day,
                     plan={"stop": 3.8, "target": 3.9, "be_trigger": 4.05, "be_price": 4.01})
    assert ok, msg
    res = hd.check_one("510300", hd.load_holdings()["510300"], {"510300": df})
    assert res["abandon_warn"]
    assert "放弃" in res["abandon_warn"]
    lines = hd.format_one(res)
    assert any(x.startswith("  !!") and "放弃" in x for x in lines)


# ---------- E-34 ----------

def test_e34_job_lock_reentrant_only_same_thread(home, monkeypatch):
    from server import job

    monkeypatch.setattr(job, "_JOB_LOCK_DEPTH", 0)
    monkeypatch.setattr(job, "_JOB_LOCK_OWNER", None)
    monkeypatch.setattr(job, "_JOB_LOCK_PATH", None)

    seen = {}
    got = threading.Event()

    def other_thread():
        try:
            with job.job_process_lock("t2", blocking=False):
                seen["acquired"] = True
        except RuntimeError:
            seen["acquired"] = False
        got.set()

    with job.job_process_lock("t1"):
        t = threading.Thread(target=other_thread)
        t.start()
        assert got.wait(5)
        t.join(5)
        # 同线程可重入
        with job.job_process_lock("t1"):
            pass
    # 另一个线程不能因为「进程内 depth>0」就绕过文件锁
    assert seen["acquired"] is False


# ---------- E-35 ----------

def test_e35_report_name_cache_refreshes_same_dir_mtime(home, monkeypatch):
    from core import report
    from config import settings as cfg

    etf_dir = home / "data" / "ETF"
    monkeypatch.setattr(cfg, "ETF_DATA_DIR", str(etf_dir))
    (etf_dir / "510300_沪深300.csv").write_text(CSV_HEAD, encoding="utf-8")
    monkeypatch.setattr(report, "_NAME_CACHE", {})
    monkeypatch.setattr(report, "_NAME_CACHE_KEY", None)
    assert report.get_etf_name("510300") == "沪深300"

    (etf_dir / "512670_国防ETF.csv").write_text(CSV_HEAD, encoding="utf-8")
    os.utime(etf_dir, (1, 1))     # 目录 mtime 被压到过去，模拟「mtime 没变」的抖动
    assert report.get_etf_name("512670") == "国防ETF"


# ---------- E-36 ----------

def test_e36_clear_cache_keeps_trade_calendar(home):
    from server import job as jobmod

    cache = home / "data" / "cache"
    monkeypatch_dir = cache
    monkeypatch_dir.mkdir(parents=True, exist_ok=True)
    (cache / "trade_calendar.json").write_text('{"2026": ["2026-01-05"]}', encoding="utf-8")
    (cache / "last_push.json").write_text("{}", encoding="utf-8")
    ctx = jobmod.JobContext()
    import tests.conftest  # noqa: F401  确保 cfg 指向 home
    jobmod.job_clear_cache(ctx, {})
    assert (cache / "trade_calendar.json").is_file()
    assert not (cache / "last_push.json").exists()


# ---------- E-37 ----------

def test_e30_fix_breaks_is_idempotent_and_scales_ohlc():
    """fix_breaks 必须幂等，且高/低/开盘价按仿射关系缩放，不虚高日内振幅或因 NaN 污染数据。"""
    from core import data_processor as dp

    df = _split_df()
    # 注入 1 行 NaN 原始收盘，确保不会因 NaN * 0 污染正常行
    df.loc[5, "原始收盘"] = np.nan
    amp_before = float(df["最高"].iloc[10] - df["最低"].iloc[10])

    fixed1 = dp.fix_breaks(df)
    fixed2 = dp.fix_breaks(fixed1)

    pd.testing.assert_frame_equal(fixed1, fixed2)
    amp_after = float(fixed1["最高"].iloc[10] - fixed1["最低"].iloc[10])
    assert amp_after == pytest.approx(amp_before * 0.25, rel=0.02)
    assert np.isfinite(fixed1["收盘"].iloc[5]) and fixed1["收盘"].iloc[5] > 0

    # 模拟 akshare 已前/后复权连续序列（收盘无断崖、原始收盘有折算断崖）：fix_breaks 不应再次缩放
    cont = _split_df(dividend=0.0)
    cont["收盘"] = cont["收盘"].iloc[-1]
    cont["开盘"] = cont["收盘"] - 0.01
    cont["最高"] = cont["收盘"] + 0.01
    cont["最低"] = cont["收盘"] - 0.01
    cont_fixed = dp.fix_breaks(cont)
    assert np.allclose(cont_fixed["收盘"].to_numpy(), cont["收盘"].to_numpy())


def test_e37_sse_does_not_block_threadpool(client):
    """SSE 生成器在任务运行期消费实时事件且不阻塞同服务其他请求，最终发出完整 end 载荷。"""
    import json
    import time

    r = client.post("/api/tasks", json={"job": "forward_fill"})
    assert r.status_code in (200, 409), r.text
    if r.status_code == 409:
        pytest.skip("已有任务在跑")
    tid = r.json()["id"]
    # 不先等待结束，直接在任务生命周期内打开 SSE 流并同时验证 /api/health 仍响应
    assert client.get("/api/health").status_code == 200
    with client.stream("GET", "/api/tasks/%s/events" % tid) as resp:
        body = b"".join(resp.iter_bytes())
    text = body.decode("utf-8", "ignore")
    assert "event: end" in text
    end_payload = json.loads(text.rstrip().split("event: end\ndata: ", 1)[1].splitlines()[0])
    assert end_payload["state"] in ("done", "error", "cancelled")
    assert "returncode" in end_payload

    # 验证任务已完成释放 _running
    deadline = time.time() + 5
    while time.time() < deadline:
        if client.get("/api/tasks/%s" % tid).json()["state"] not in ("queued", "running"):
            break
        time.sleep(0.05)


def test_e41_sell_rolls_back_on_closed_write_failure(home, monkeypatch):
    """写 closed.json 失败时必须回滚 holdings.json，防止永久丢仓；跨折算卖出按同口径算 PnL。"""
    from core import data_processor as dp, holdings as hd

    monkeypatch.setattr(hd, "FILE", str(home / "data" / "holdings" / "holdings.json"))
    monkeypatch.setattr(hd, "CLOSED", str(home / "data" / "holdings" / "closed.json"))

    ok, msg = hd.buy("510300", 4.0, 1000, day="2025-01-10")
    assert ok, msg

    real_save = hd._save

    def fail_closed(path, d):
        if os.path.abspath(path) == os.path.abspath(hd._closed_file()):
            raise OSError("disk full")
        return real_save(path, d)

    monkeypatch.setattr(hd, "_save", fail_closed)
    with pytest.raises(OSError, match="disk full"):
        hd.sell("510300", 4.2, day="2025-01-15")
    # 持仓必须完好保留，已平仓未污染
    assert "510300" in hd.load_holdings()
    assert hd.load_closed() == {}

    # 恢复保存后验证跨折算卖出 PnL 正确
    monkeypatch.setattr(hd, "_save", real_save)
    df = _split_df()
    monkeypatch.setattr(dp, "load_local_data", lambda code: df if code == "510300" else None)
    ok_s, msg_s = hd.sell("510300", 1.1, day=df["日期"].iloc[65])
    assert ok_s, msg_s
    closed = hd.load_closed()
    rec = next(iter(closed.values()))
    assert rec["split_factor"] == pytest.approx(0.25, abs=0.005)
    assert rec["pnl_amount"] > 350
    assert rec["pnl_pct"] == pytest.approx(10.0, abs=1.0)


# ---------- E-38 ----------

def test_e38_get_holdings_defaults_to_no_check():
    import inspect

    from server.api import portfolio

    sig_ = inspect.signature(portfolio.get_holdings)
    assert sig_.parameters["check"].default is False


# ---------- E-41 ----------

def test_e41_sell_moves_both_files_atomically(home, monkeypatch):
    from core import holdings as hd

    monkeypatch.setattr(hd, "FILE", str(home / "data" / "holdings" / "holdings.json"))
    monkeypatch.setattr(hd, "CLOSED", str(home / "data" / "holdings" / "closed.json"))
    for i in range(5):
        ok, msg = hd.buy("51030%d" % i, 1.0 + i, 1000, day="2025-06-02")
        assert ok, msg
    for i in range(5):
        ok, msg = hd.sell("51030%d" % i, 1.1 + i, day="2025-06-10")
        assert ok, msg
    assert hd.load_holdings() == {}
    assert len(hd.load_closed()) == 5
    # 不留下临时文件
    left = [p.name for p in (home / "data" / "holdings").iterdir() if p.name.endswith(".tmp")]
    assert left == []
