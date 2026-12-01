"""补充 core 模块覆盖（E-42）：纯函数、图表、缓存、历史统计、买点评分。"""
import datetime
import json
import os

import numpy as np
import pandas as pd

from conftest import CSV_HEAD


def _ohlcv(n=320, base=1.0, drift=0.0005, seed=7):
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2024-01-01", periods=n)
    close = base * (1 + np.cumsum(rng.normal(drift, 0.012, n)))
    open_ = close * (1 + rng.normal(0, 0.003, n))
    high = np.maximum(open_, close) * (1 + abs(rng.normal(0, 0.005, n)))
    low = np.minimum(open_, close) * (1 - abs(rng.normal(0, 0.005, n)))
    vol = np.abs(rng.normal(1e6, 2e5, n))
    return pd.DataFrame({
        "日期": dates.strftime("%Y-%m-%d"),
        "开盘": open_, "最高": high, "最低": low, "收盘": close,
        "成交量": vol, "原始收盘": close * 0.95,
        "清洗": "ok", "复权": "hfq", "来源": "test",
    })


# ---------------- signal_history ----------------

def test_signal_history_roundtrip_and_prune(home):
    from core import signal_history as sh

    os.makedirs(sh.cfg.CACHE_DIR, exist_ok=True)
    assert sh.load_history("s") == {}
    hist = {}
    for i in range(200):
        d = (datetime.date(2025, 1, 1) + datetime.timedelta(days=i)).strftime("%Y-%m-%d")
        hist[d] = ["510300"]
    sh.save_history("s", hist)
    kept = sh.load_history("s")
    assert len(kept) == sh.KEEP_MAX_DAYS                 # 只保留上限条
    assert max(kept) == max(hist)                        # 保留的是最近的

    sh.record_today("s a/b", ["512480"])                 # 策略名里的 / 要被转义
    assert os.path.basename(sh.get_history_file("s a/b")) == "history_s a_b.json"
    assert sh.load_history("s a/b")


def test_signal_history_recent_dates_skips_weekends(home):
    from core import signal_history as sh

    hist = {"2025-06-06": ["a"], "2025-06-09": ["b"], "2025-06-10": ["c"]}
    assert sh.recent_dates(hist, days=2, exclude_today=False) == ["2025-06-10", "2025-06-09"]
    today = datetime.date.today().strftime("%Y-%m-%d")
    hist[today] = ["d"]
    assert today not in sh.recent_dates(hist, days=5)
    assert sh.recent_dates(hist, days=0) == []


# ---------------- pool_manager ----------------

def test_pool_manager_dedup_and_split(home):
    from core import pool_manager as pm, signal_history as sh

    names = {"510300": "沪深300ETF", "510310": "沪深300ETF易方达", "512480": "半导体ETF",
             "512760": "芯片ETF", "518880": "黄金ETF", "511990": "货币ETF"}
    results = [{"code": c, "score": 100 - i} for i, c in enumerate(names)]
    deduped = pm.dedup_similar(results, names.get)
    codes = [r["code"] for r in deduped]
    assert "510300" in codes and "510310" not in codes     # 同类只留第一名
    # 半导体/芯片不互为同类词（表里是并列的两类），两者都保留
    assert "512480" in codes and "512760" in codes
    assert "511990" in codes                                # 无关键词的不去重

    sh.save_history("t", {"2025-06-05": ["518880"], "2025-06-06": ["510300"]})
    watch, rec = pm.split_pools(results, "t", recent_days=5, max_watch=1, total_max=3,
                                exclude_codes={"511990"})
    assert [r["code"] for r in watch] == ["510300"]
    assert len(rec) == 2 and "511990" not in [r["code"] for r in rec]
    assert all(r["code"] not in {"510300"} for r in rec)


def test_pool_manager_alias_keywords():
    from core import pool_manager as pm

    assert pm._get_name_keyword("券商ETF") == "证券"
    assert pm._get_name_keyword("医药ETF") == "医疗"
    assert pm._get_name_keyword("创业板50ETF") == "创业板50"
    assert pm._get_name_keyword("") is None


# ---------------- buy_point ----------------

def test_buy_point_scores():
    from core import buy_point as bp

    assert bp.score_ma10_distance(1.0, np.nan) == 0
    assert bp.score_ma10_distance(1.0, 1.0) == 100
    assert bp.score_ma10_distance(1.1, 1.0) == 0
    assert 0 < bp.score_ma10_distance(1.02, 1.0) < 100

    assert bp.score_volume_ratio(100, np.nan) == 50
    assert bp.score_volume_ratio(70, 100) == 100
    assert bp.score_volume_ratio(55, 100) == 80
    assert bp.score_volume_ratio(45, 100) == 60
    assert bp.score_volume_ratio(35, 100) == 40
    assert bp.score_volume_ratio(200, 100) == 20

    assert bp.score_shadow(1.0, 1.0, 1.02, 1.0) == 70      # 无实体、无下影
    assert bp.score_shadow(1.0, 1.0, 1.02, 0.99) == 100    # 无实体 + 有下影
    assert bp.score_shadow(1.0, 1.1, 1.11, 0.7) == 100     # 下影/实体 > 2
    assert bp.score_shadow(1.0, 1.1, 1.11, 0.84) == 85      # 1.5 ≤ 下影/实体 < 2
    assert bp.score_shadow(1.0, 1.1, 1.11, 0.88) == 70      # 1.0 ≤ 下影/实体 < 1.5
    assert bp.score_shadow(1.0, 1.1, 1.11, 0.95) == 50      # 0.5 ≤ 下影/实体 < 1.0
    assert bp.score_shadow(1.0, 1.1, 1.11, 1.0) == 25

    assert bp.score_breakout_distance(1.0, None) == 50
    assert bp.score_breakout_distance(1.0, 1.0) == 100
    assert bp.score_breakout_distance(1.03, 1.0) == 75
    assert bp.score_breakout_distance(1.06, 1.0) == 50
    assert bp.score_breakout_distance(2.0, 1.0) == 25

    stats = {10: {"win_rate": 0.75, "avg_return": 0.06}}
    assert bp.score_history_winrate(stats) == 100
    assert bp.score_history_return(stats) == 100
    assert bp.score_history_winrate(None) == 50
    assert bp.score_history_return({10: {"avg_return": -0.05}}) == 0


def test_buy_point_full_score_and_breakout():
    from core import buy_point as bp

    df = _ohlcv(120)
    score, detail = bp.calc_buy_score(df, hist_stats={10: {"win_rate": 0.6, "avg_return": 0.02}})
    assert 0 <= score <= 100
    assert set(detail) == {"距MA10", "量比", "形态", "距突破点", "历史胜率", "历史盈利"}

    # 构造一个 MA5 上穿 MA20 的突破点
    up = _ohlcv(60, drift=0.004)
    price, day = bp.find_breakout_point(up)
    assert price is not None and day is not None
    flat = pd.DataFrame({"日期": pd.bdate_range("2025-01-01", periods=5).strftime("%Y-%m-%d"),
                         "开盘": [1.0] * 5, "最高": [1.0] * 5, "最低": [1.0] * 5,
                         "收盘": [1.0] * 5, "成交量": [1.0] * 5})
    assert bp.find_breakout_point(flat) == (None, None)


# ---------------- pattern_match ----------------

def test_pattern_match_features_and_history():
    from core import pattern_match as pmatch

    df = _ohlcv(400, seed=3)
    feats, close = pmatch.feature_matrix(df)
    assert feats.shape[1] == len(pmatch.FEATURES)
    assert len(close) == len(df)

    vec = pmatch.build_state_vector(df, len(df) - 1)
    assert vec.shape == (len(pmatch.FEATURES),)

    matches = pmatch.find_similar_periods(df, top_k=5, min_gap=30, forward_days=21)
    assert isinstance(matches, list) and len(matches) <= 5
    if matches:
        assert matches[0][0] < len(df) - 30

    stats = pmatch.evaluate_after(df, matches, forward_days=(5, 10))
    if matches:
        assert set(stats) <= {5, 10}

    edge = pmatch.hist_forward_edge(df, top_k=5, forward_days=10)
    assert edge is None or (0.0 <= edge[0] <= 1.0)

    out = pmatch.analyze_historical(df, top_k=5)
    assert out["match_count"] >= 0
    assert "stats" in out and "recent_matches" in out


def test_pattern_match_short_series_returns_empty():
    from core import pattern_match as pmatch

    df = _ohlcv(30)
    assert pmatch.find_similar_periods(df, top_k=5) == []
    assert pmatch.analyze_historical(df, top_k=5) is None
    assert pmatch.hist_forward_edge(df) is None


# ---------------- chart ----------------

def test_chart_renders_candles_and_escapes():
    from core import chart

    df = _ohlcv(60)
    svg = chart.make_kline_html(df, "510300", "沪深300", days=30)
    assert svg.startswith("<svg") and svg.endswith("</svg>")
    assert "数据截止" in svg and "沪深300" in svg and "510300" in svg
    assert "MA20" in svg and "polyline" in svg

    svg_slim = chart.make_kline_html(df, "510300", "沪深300", days=30, slim=True)
    assert "<svg" in svg_slim and "polyline" in svg_slim
    assert "stroke-dasharray" not in svg_slim        # slim 跳过网格


def test_chart_escapes_name_and_truncates():
    from core import chart

    df = _ohlcv(60)
    svg = chart.make_kline_html(df, "51030<0>", "很长的名字" * 5, days=30)
    assert "&lt;" in svg and "&gt;" in svg
    assert "…" in svg


def test_chart_short_series_returns_empty():
    from core import chart

    df = _ohlcv(30)
    assert chart.make_kline_html(df, "510300", "x", days=30)[:4] == "<svg"
    one = df.iloc[:1]
    assert chart.make_kline_html(one, "510300", "x", days=30) == ""


# ---------------- notifier ----------------

def test_notifier_token_priority_and_send(home, monkeypatch):
    from core import notifier

    monkeypatch.delenv("PUSHPLUS_TOKEN", raising=False)
    assert notifier._token() == ""
    ok, msg = notifier.send_pushplus_html("<b>x</b>")
    assert ok is False and "未配置" in msg

    monkeypatch.setenv("PUSHPLUS_TOKEN", "envtoken")
    assert notifier._token() == "envtoken"

    class _R:
        def json(self):
            return {"code": 200}

    seen = {}

    def fake_post(url, **kw):
        seen["url"] = url
        seen["payload"] = json.loads(kw["data"])
        return _R()

    monkeypatch.setattr(notifier.requests, "post", fake_post)
    ok, msg = notifier.send_pushplus_html("<b>x</b>", title="T")
    assert ok and msg == "发送成功"
    assert seen["payload"]["template"] == "html" and seen["payload"]["token"] == "envtoken"

    class _Bad:
        def json(self):
            return {"code": 500, "msg": "boom"}

    monkeypatch.setattr(notifier.requests, "post", lambda *a, **k: _Bad())
    ok, msg = notifier.send_pushhtml_if_any if False else notifier.send_pushplus_html("x")
    assert ok is False and "发送失败" in msg

    def boom(*a, **k):
        raise OSError("net down")

    monkeypatch.setattr(notifier.requests, "post", boom)
    ok, msg = notifier.send_pushplus_html("x")
    assert ok is False and "网络错误" in msg


def test_notifier_reads_secret_file(home, monkeypatch):
    from core import notifier

    monkeypatch.delenv("PUSHPLUS_TOKEN", raising=False)
    path = notifier.secret_file()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"PUSHPLUS_TOKEN": "filetoken"}, f)
    assert notifier._token() == "filetoken"


# ---------------- report ----------------

def test_report_helpers_and_enrich(home, monkeypatch):
    from core import report
    from config import settings as cfg

    etf_dir = home / "data" / "ETF"
    monkeypatch.setattr(cfg, "ETF_DATA_DIR", str(etf_dir))
    etf_dir.mkdir(parents=True, exist_ok=True)
    (etf_dir / "510300_沪深300.csv").write_text(CSV_HEAD, encoding="utf-8")
    monkeypatch.setattr(report, "_NAME_CACHE", {})
    monkeypatch.setattr(report, "_NAME_CACHE_KEY", None)
    assert report.get_etf_name("510300") == "沪深300"
    assert report.get_etf_name("999999") == "999999"

    assert report._esc("<b>&") == "&lt;b&gt;&amp;"
    assert report._to_tick(1.2345) in (1.234, 1.235)
    assert report._fmt_dist(1.1, 1.0) == "+10.00%"
    assert report._fmt_odds(None) == "-"
    assert report._fmt_odds(2.0) == "2.00 : 1"
    assert report._fmt_buy_score(None) == "-"
    assert report._fmt_price(1.0) == "1.000"

    df = _ohlcv(200)
    data = {"510300": df}
    r = {"code": "510300", "price": float(df["收盘"].iloc[-1]),
         "price_basis": "raw", "levels": {"stop_loss": 0.9, "target": 1.2, "odds": 2.0}}
    e = report.enrich(r, data, is_watch=False, include_kline=True)
    assert e["code"] == "510300" and e["name"] == "沪深300"
    assert e["price_basis"] == "qfq" and e["source_basis"] == "raw"
    assert e["kline"].startswith("<svg")
    assert e["odds"] == 2.0

    # 缺失 price_basis 时走启发式（不报错即可）
    r2 = {"code": "510300", "price": 1.0, "levels": {}}
    e2 = report.enrich(r2, data, is_watch=True)
    assert e2["price"] >= 0

    # 数据缺失的代码不应炸
    e3 = report.enrich({"code": "000000", "price": 1.0}, {}, is_watch=True)
    assert e3["kline"] == ""


def test_report_kline_rows_and_push_cache(home, monkeypatch):
    from core import report

    df = _ohlcv(200)
    rows = report._kline_rows(df, "510300", 30)
    assert len(rows) > 0
    assert set(rows[0]) == {"d", "o", "h", "l", "c", "m5", "m10", "m20"}
    assert report._kline_rows(df.iloc[:1], "510300", 30) == []

    monkeypatch.setattr(report, "get_etf_name", lambda c: "测试" + c)
    monkeypatch.setattr(report, "pm", type("M", (), {"analyze_historical": staticmethod(
        lambda df, top_k=20: {"match_count": 0, "stats": {str(10): {"win_rate": 0.5}}})}))
    ok = report.save_push_cache("s", [{"code": "510300", "price": 1.0}], [], 0.5, 50,
                                data_dict={"510300": df})
    assert ok is True
    payload = json.loads((home / "data" / "cache" / "last_push.json").read_text(encoding="utf-8"))
    assert payload["strategy"] == "s" and payload["watch"][0]["code"] == "510300"
    assert isinstance(payload["watch"][0]["kline_data"], list)
    assert payload["watch"][0]["code"] == "510300" 

    ok2 = report.save_push_cache("s", [], [], 0.0, 0.0, data_dict=None)
    assert ok2 is True


def test_report_html_and_print_paths(home, monkeypatch, capsys):
    from core import report
    from config import settings as cfg

    etf_dir = home / "data" / "ETF"
    monkeypatch.setattr(cfg, "ETF_DATA_DIR", str(etf_dir))
    etf_dir.mkdir(parents=True, exist_ok=True)

    # 历史表：样本足够 / 样本不足两种
    html = report._hist_table_html({10: {"count": 3, "win_rate": 0.5, "avg_return": -0.01,
                                         "median_return": -0.02}})
    assert "10天" in html and "参考性弱" in html
    html_ok = report._hist_table_html({10: {"count": 40, "win_rate": 0.6, "avg_return": 0.02,
                                            "median_return": 0.01}})
    assert "参考性弱" not in html_ok
    assert report._hist_table_html(None) == ""

    assert report._buy_detail_str({"量比": 90}) == "量比 90"
    assert report._buy_detail_str(None) == ""

    s = {"code": "510300", "name": "沪深300", "price": 1.0, "stop_loss": 0.9,
         "target_price": 1.2, "odds": 2.0, "score": 80, "satisfied": 5, "cond_total": 6,
         "risk_level": "低", "level": "★★★", "buy_score": 88,
         "buy_detail": {"量比": 90}, "extra_info": "<b>x</b>", "kline": "<svg></svg>",
         "hist_stats": {10: {"count": 20, "win_rate": 0.6, "avg_return": 0.02,
                             "median_return": 0.01}}}
    assert "510300" in report._card_html(s, False)
    assert "买点评分" in report._card_html(s, True)
    assert "评分" in report._card_html(s, False, compact=True)
    assert report._price_table_html(s).count("<tr>") == 4

    body = report.build_push_html("策略2", [s], [s], 55.0, 60.0)
    # 观察池卡片是否带 K 线取决于 PUSH_KLINE_MAX_WATCH（默认 0 = 不带）
    assert "观察池" in body and "推荐池" in body and "★★★" in body
    body_empty = report._build_push_html("策略2", [], [], 50.0, 50.0, with_kline=False)
    assert "今日无推荐" in body_empty
    assert report._session_note() is not None

    # 超长时先丢 K 线再截断
    monkeypatch.setattr(report, "PUSH_MAX_CHARS", 400)
    long_body = report.build_push_html("策略2", [], [s], 50.0, 50.0)
    assert len(long_body) <= 401

    report._print_prices(s)
    report.print_pools("策略2", [s], [s])
    out = capsys.readouterr().out
    assert "当前" in out and "观察池" in out


def test_report_calc_level_and_session():
    from core import report

    assert report._calc_level({"satisfied": 7, "score": 90}).startswith("★★★")
    assert report._calc_level({"satisfied": 5, "score": 80})
    assert report._calc_level({"satisfied": 0, "score": 0})
    assert report._fmt_dist(None, 1.0) == ""
    assert report._fmt_dist(1.1, None) == ""
    assert report._to_tick(1.0, "down") <= 1.0
    assert report._to_tick(1.0, "up") >= 1.0
