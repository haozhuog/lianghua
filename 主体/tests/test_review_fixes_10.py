"""第 6 轮审查 10 项修复的回归测试（1 高 / 9 中）。"""

import datetime as dt
import os
import pathlib
import threading

import pandas as pd
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
WEB_SRC = ROOT / "web" / "src"


def test_high_target_stays_above_buy_and_does_not_fake_take_profit():
    from core import holdings as hd

    # 手动买入价 1.09 高于买入日 MA20 1.061：旧逻辑 target=1.061，买入即“到位”
    lv = hd.resolve_levels({}, 1.09, 1000, 0.03, 1.061)
    assert lv["target"] > 1.09
    assert lv["stop"] < 1.09

    sigs, verdict, _ = hd.judge(
        0.9, 1.10, 1.061, lv["stop"], lv["target"], lv["stop"],
        0, lv["time_stop_days"], lv["be_trigger"],
    )
    assert not sigs
    assert "止盈" not in verdict


def test_high_explicit_target_below_buy_is_repaired_but_keeps_abandon_line():
    from core import holdings as hd

    lv = hd.resolve_levels({"stop": 1.0, "target": 1.061}, 1.09, 1000, 0.03, 1.061)
    assert lv["target"] > 1.09
    # 买入价已越过策略原定放弃线，仍应提示“本不该买”
    assert lv["abandon_open"] == pytest.approx(1.061)


def test_time_stop_counts_buy_day_like_backtest():
    from core import holdings as hd

    df = pd.DataFrame({"日期": ["2026-01-05", "2026-01-06", "2026-01-07"]})
    assert hd._trading_days_since(df, "2026-01-05") == 3
    assert hd._trading_days_since(df, "2026-01-06") == 2
    assert hd._trading_days_since(df, "2026-01-08") == 0


def test_calendar_fallback_logs_warning(monkeypatch, caplog):
    from core import data_processor as dp

    monkeypatch.setattr(dp, "get_trade_calendar", lambda **kwargs: [])
    with caplog.at_level("WARNING"):
        target = dp.get_target_date(
            now=dt.datetime(2026, 10, 5, 10, 0), refresh_online=False,
        )
    assert target == dt.date(2026, 10, 2)
    assert "交易日历为空" in caplog.text


def test_watcher_loop_emits_error_event(monkeypatch):
    from core import watcher

    def boom(code, days):
        raise RuntimeError("抓取失败")

    events = []
    stop = iter([False, True])
    monkeypatch.setattr(watcher, "refresh", boom)
    monkeypatch.setattr(watcher, "load_state", lambda: {})
    watcher.loop(
        ["510300"], levels={"510300": {"name": "测试"}}, interval=0.01,
        out=lambda *_args: None, should_stop=lambda: next(stop),
        on_data=lambda analysis, df: events.append((analysis, df)),
    )
    assert events and events[0][0]["code"] == "510300"
    assert events[0][0]["error"] == "抓取失败"
    assert events[0][1] is None


def test_file_lock_is_exclusive_across_threads(tmp_path):
    from core.file_lock import file_lock

    path = tmp_path / ".x.lock"
    ready = threading.Event()
    release = threading.Event()

    def hold():
        with file_lock(path):
            ready.set()
            release.wait(3)

    t = threading.Thread(target=hold)
    t.start()
    assert ready.wait(1)
    try:
        with pytest.raises(TimeoutError):
            with file_lock(path, timeout=0.05):
                pass
    finally:
        release.set()
        t.join(2)
    with file_lock(path, timeout=1):
        pass


def test_forward_and_signal_history_use_lock_files(home, monkeypatch):
    from core import forward_log as fl
    from core import signal_history as sh

    ledger = home / "data" / "ledger"
    monkeypatch.setattr(fl, "FILE", str(ledger / "forward_records.json"))
    monkeypatch.setattr(fl, "LEGACY_FILE", str(home / "ledger" / "legacy.json"))
    assert fl.record([], []) == (0, "今天没有出票，未记录")
    assert os.path.exists(fl._lock_file())

    sh.record_today("review_test", ["510300"])
    assert os.path.exists(sh._lock_file("review_test"))


def test_frontend_review_fixes_present():
    boundary = (WEB_SRC / "components" / "error-boundary.jsx").read_text(encoding="utf-8")
    kline = (WEB_SRC / "components" / "kline-dialog.jsx").read_text(encoding="utf-8")
    ladder = (WEB_SRC / "components" / "risk-ladder.jsx").read_text(encoding="utf-8")
    holdings = (WEB_SRC / "pages" / "holdings.jsx").read_text(encoding="utf-8")
    watch = (WEB_SRC / "pages" / "watch.jsx").read_text(encoding="utf-8")

    # chunk 404：重试必须重新加载入口，不能只清 error state
    assert "isChunkLoadError" in boundary
    assert "window.location.reload()" in boundary

    # 关闭弹窗时作废在途请求，重开同一代码不保留旧图
    assert "seqRef.current += 1" in kline
    assert "prevCodeRef.current = ''" in kline
    assert "setKline(null)" in kline

    # null/空串不再被 Number() 变成 0.000
    assert "function toNum" in ladder or "const toNum" in ladder
    assert "Number(null)" not in ladder
    assert "Number.isFinite(s)" not in ladder

    # KPI 数量只统计有效行，并单列异常数
    assert "errorCount" in holdings
    assert "if (c.error)" in holdings
    assert "checks.length - errorCount" in holdings

    # 删除代码后旧卡片立即从列表消失
    assert "visibleItems" in watch
    assert "items.filter((a) => codeList.includes(String(a.code)))" in watch
    assert "visibleItems.map" in watch
