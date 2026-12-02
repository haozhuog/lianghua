"""
前向验证记录（P0-2）

用途
- 每次出票时，把「信号快照」落盘：日期、代码、名称、信号日收盘价、止损、目标、
  保本触发价、赔率、乖离率/分位/收敛、市场情绪与评分。
- 之后每交易日回填该信号的第 1/3/5/10/20 日收益（按收盘价算），
  以及「是否触发止损 / 是否到目标 / 是否触发保本 / 是否超 10 日时间止损」。
- 禁回测前提下，这是唯一能积累真实胜率证据的方式。

设计原则
- **纯新增写盘**，不改任何策略判定逻辑，不参与出票。
- 单文件 `data/ledger/forward_records.json`（旧版在 data/cache/，首次运行自动迁移），结构：
    {
      "signals": { "<日期>": [ {信号...}, ... ] },     # 出票当日写入
      "updated": "YYYY-MM-DD HH:MM:SS"                 # 最后回填时间
    }
- 回填只读本地 CSV，不联网。

用法
    # 出票后记录（面板/命令行都会自动调）
    启动.bat tools/forward_log.py --record
    # 回填收益（收盘后跑）
    启动.bat tools/forward_log.py --fill
    # 看统计
    启动.bat tools/forward_log.py --stats
"""
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd

from config import settings as cfg
from core import strategy2 as s2
from core.file_lock import file_lock

from core.logging_setup import get_logger as _get_logger

_log = _get_logger(__name__)

LEDGER_DIR = os.path.join(cfg.DATA_DIR, "ledger")
_INIT_FILE = os.path.join(LEDGER_DIR, "forward_records.json")
_INIT_LEGACY_FILE = os.path.join(getattr(cfg, "CACHE_DIR", os.path.join(cfg.DATA_DIR, "cache")),
                                 "forward_records.json")
FILE = _INIT_FILE
LEGACY_FILE = _INIT_LEGACY_FILE
FILL_DAYS = (1, 3, 5, 10, 20)


def _file():
    if FILE != _INIT_FILE:
        return FILE
    return os.path.join(cfg.DATA_DIR, "ledger", "forward_records.json")


def _legacy_file():
    if LEGACY_FILE != _INIT_LEGACY_FILE:
        return LEGACY_FILE
    cache_dir = getattr(cfg, "CACHE_DIR", os.path.join(cfg.DATA_DIR, "cache"))
    return os.path.join(cache_dir, "forward_records.json")


# ============ 读写 ============
def _lock_file():
    return os.path.join(os.path.dirname(os.path.abspath(_file())), ".forward_records.lock")


def _migrate_legacy():
    """把旧版台账从 data/cache/（清缓存会误删）迁到 data/ledger/"""
    target = _file()
    legacy = _legacy_file()
    if os.path.exists(target) or not os.path.exists(legacy):
        return
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        os.replace(legacy, target)
    except Exception as e:
        _log.warning("_migrate_legacy 失败: %s", e, exc_info=True)


def load():
    _migrate_legacy()
    target = _file()
    if not os.path.exists(target):
        return {"signals": {}, "updated": None}
    try:
        with open(target, "r", encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict) or "signals" not in d:
            return {"signals": {}, "updated": None}
        return d
    except Exception:
        return {"signals": {}, "updated": None}


def save(d):
    from core.atomic_io import atomic_write_json
    target = _file()
    d["updated"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    atomic_write_json(target, d, indent=1)


# ============ 记录 ============
def _snapshot(r, side, data_dict):
    """把一条出票结果压成信号快照"""
    plan = r.get("plan") or {}
    lv = r.get("levels") or {}
    code = r.get("code")
    df = (data_dict or {}).get(code)
    close = None
    day = None
    if df is not None and not df.empty:
        try:
            # 统一裸价口径：plan 里的 entry/stop/target 都是真实成交价，
            # 本地 CSV 末行是后复权价，高分红 ETF 两者能差 80%
            if "原始收盘" in df.columns:
                raw = pd.to_numeric(df["原始收盘"], errors="coerce").iloc[-1]
                close = float(raw) if pd.notna(raw) and raw > 0 else float(df["收盘"].iloc[-1])
            else:
                close = float(df["收盘"].iloc[-1])
            day = str(df["日期"].iloc[-1])[:10]
        except Exception as e:
            _log.warning("_snapshot 失败: %s", e, exc_info=True)
    if close is None:
        close = float(r.get("price") or 0) or None
    return {
        "code": code,
        "name": r.get("_name") or r.get("name") or "",
        "side": side,                      # watch / rec
        "date": day or dt.date.today().strftime("%Y-%m-%d"),
        "close": close,
        "entry": plan.get("entry") or close,
        # 兼容两种输入：策略原始结果（plan/levels）与 enrich 后的展示结果
        # （stop_loss/target_price/odds）。否则面板路径传 enrich 结果会全变 null。
        "stop": plan.get("stop") or lv.get("stop_loss") or r.get("stop_loss"),
        "target": plan.get("target") or lv.get("target") or r.get("target_price"),
        "be_trigger": plan.get("be_trigger"),
        "be_price": plan.get("be_price"),
        "abandon_open": plan.get("abandon_open") or (plan.get("target") or lv.get("target")),
        "shares": plan.get("shares"),
        # E-53：策略2 现在给 odds_s2/odds_net，策略1 给 odds_s1；旧台账仍可能是 odds
        "odds": (r.get("odds_s2") if r.get("odds_s2") is not None
                 else r.get("odds_net") if r.get("odds_net") is not None
                 else r.get("odds_s1") if r.get("odds_s1") is not None else r.get("odds")),
        "odds_basis": r.get("odds_basis"),
        "stop_pct": plan.get("stop_pct"),
        "target_pct": plan.get("target_pct"),
        "time_stop_days": plan.get("time_stop_days") or s2.TIME_STOP_DAYS,
        "score": r.get("score"),
        "extra": r.get("extra_info") or "",
        "filled": {},                      # {"1": {...}, "5": {...}}
        "status": "open",                  # open / stopped / targeted / timeout / abandoned
        "closed_day": None,
        "closed_price": None,
        "ret_pct": None,
    }


def record(watch, rec, data_dict=None, dry=False):
    """把当天出票写进台账；同一天重复跑按代码合并，不丢旧信号

    关键：台账日期用**数据日期**（本地 CSV 末行），不是系统日期。
    否则收盘前跑会用「今天」标一条实际是昨天收盘的信号，回填时对不上。
    """
    with file_lock(_lock_file(), timeout=60):
        return _record_locked(watch, rec, data_dict=data_dict, dry=dry)


def _record_locked(watch, rec, data_dict=None, dry=False):
    d = load()
    rows = []
    for side, arr in (("watch", watch or []), ("rec", rec or [])):
        for r in arr:
            if not r or not r.get("code"):
                continue
            rows.append(_snapshot(r, side, data_dict))
    if not rows:
        return 0, "今天没有出票，未记录"
    by_day = {}
    for row in rows:
        day = row.get("date") or dt.date.today().strftime("%Y-%m-%d")
        by_day.setdefault(day, []).append(row)
    # 按各自的数据日期分组写入；同日重跑按代码合并，不丢旧信号
    for day, day_rows in by_day.items():
        new_codes = {r.get("code") for r in day_rows if r.get("code")}
        merged = [r for r in (d["signals"].get(day) or []) if r.get("code") not in new_codes]
        d["signals"][day] = merged + day_rows
    if dry:
        return len(rows), "（dry-run 未写盘）"
    save(d)
    days_str = ", ".join(sorted(by_day))
    return len(rows), "已记录 %d 条到 %s" % (len(rows), days_str)


# ============ 回填 ============
def _load_ohlc(code):
    """读本地 CSV，返回 ({日期: 裸价收盘}, {日期: 裸价开盘}, {日期: 折算因子})

    回填用的 stop/target 是真实成交价，所以这里也必须还原到裸价。
    开盘价用「后复权价 - 当日复权偏移」还原（复权是加法口径）。

    份额折算：折算前裸价是折算后的 4 倍口径，直接跨折算日相除会把 +5%
    算成 -73%。这里把整条序列统一换算到「最新交易日口径」（裸价 × 当日之后
    的累计折算因子），同时返回每天的因子，供调用方把信号日的止损/目标
    一起换算到同一口径。
    """
    from core import data_processor as dp
    closes, opens, scales = {}, {}, {}
    try:
        df = dp.load_local_data(code)
        if df is None or df.empty:
            return closes, opens, scales
        # 先做幂等断崖修补，保证 开盘/收盘 统一到当前后复权口径，避免对已修或未修 CSV 偏移算错
        df = dp.fix_breaks(df)
        close = pd.to_numeric(df["收盘"], errors="coerce")
        raw = close
        days = df["日期"].astype(str).str[:10]
        # day -> 换算到最新口径要乘的累计因子（无折算时全是 1.0）
        scale_by_day = {}
        scale_arr = None
        try:
            factors = dp.split_factors(df)
        except Exception as e:
            _log.warning("_load_ohlc 折算识别失败 %s: %s", code, e, exc_info=True)
            factors = {}
        if factors:
            import numpy as _np
            days_arr = days.to_numpy()
            split_days = _np.array(sorted(str(d)[:10] for d in factors), dtype="U10")
            split_cum = _np.array([float(factors[d]) for d in split_days], dtype=float)
            pos = _np.searchsorted(split_days, days_arr, side="right")
            scale_arr = _np.ones(len(df), dtype=float)
            has = pos < len(split_days)
            scale_arr[has] = split_cum[pos[has]]
            if not _np.all(_np.isfinite(scale_arr)) or (scale_arr <= 0).any():
                scale_arr = _np.ones(len(df), dtype=float)
            scale_by_day = dict(zip(days_arr, (float(x) for x in scale_arr)))
        if "原始收盘" in df.columns:
            raw_col = pd.to_numeric(df["原始收盘"], errors="coerce")
            raw = raw_col.where(raw_col > 0, close)
        if scale_arr is not None:
            raw = raw * pd.Series(scale_arr, index=df.index, dtype=float)
        offset = close - raw
        # fix_breaks 已将 开盘/收盘 统一到最新折算口径，再减当前口径分红偏移即可得当前口径裸开盘价
        open_ = pd.to_numeric(df["开盘"], errors="coerce") - offset
        for day, c, o in zip(days, raw, open_):
            try:
                cv = float(c)
            except (TypeError, ValueError):
                continue
            if not (pd.notna(cv) and cv > 0):
                continue
            closes[day] = cv
            scales[day] = scale_by_day.get(day, 1.0)
            try:
                ov = float(o)
                if pd.notna(ov) and ov > 0:
                    opens[day] = ov
            except (TypeError, ValueError):
                pass
        return closes, opens, scales
    except Exception as e:
        _log.warning("_load_ohlc 失败 %s: %s", code, e, exc_info=True)
        return closes, opens, scales


def _load_close(code):
    """读本地 CSV，返回 {日期: 裸价收盘}（已统一到最新口径，可直接跨日相除）"""
    return _load_ohlc(code)[0]


def fill():
    """回填所有未结信号的 N 日收益与状态"""
    with file_lock(_lock_file(), timeout=180):
        return _fill_locked()


def _fill_locked():
    d = load()
    total = 0
    changed = 0
    cache = {}
    for day in sorted(d["signals"].keys()):
        for s in d["signals"][day]:
            total += 1
            code = s["code"]
            if code not in cache:
                cache[code] = _load_ohlc(code)
            closes, opens, scales = cache[code]
            if not closes:
                continue
            dates = sorted(closes.keys())
            base_day = s["date"]
            if base_day not in dates:
                continue
            idx = dates.index(base_day)
            base_close = closes[base_day]
            # 信号日的价格单位 → 最新口径：持有期内发生份额折算时，台账里
            # 记的 stop/target/be 还是折算前口径，必须一起换算才能比较。
            adj = float(scales.get(base_day, 1.0) or 1.0)

            # 次日开盘 ≥ 目标价 → 放弃买入（与回测、策略2 文案同一口径），
            # 这类信号不应留在「未结」里再被止损/超时统计
            if s.get("status") == "open" and idx + 1 < len(dates):
                abandon = float(s["abandon_open"]) * adj if s.get("abandon_open") else None
                target = float(s["target"]) * adj if s.get("target") else None
                gate_px = abandon if abandon is not None else target
                nxt = dates[idx + 1]
                if gate_px and opens.get(nxt, 0) >= gate_px:
                    s["status"] = "abandoned"
                    s["closed_day"] = nxt
                    s["closed_price"] = round(opens[nxt] / adj, 4)
                    s["abandon_reason"] = "次日开盘≥%.4f" % round(gate_px / adj, 4)
                    changed += 1
                    continue

            # N 日收益
            for n in FILL_DAYS:
                j = idx + n
                if j >= len(dates):
                    continue
                k = str(n)
                if k in s.get("filled", {}):
                    continue
                px = closes[dates[j]]
                # 台账价格统一存「信号日口径」（÷ 折算因子），ret_pct 是比值、不必换算
                s.setdefault("filled", {})[k] = {
                    "date": dates[j],
                    "close": round(px / adj, 4),
                    "ret_pct": round((px / base_close - 1) * 100, 3) if base_close else None,
                }
                changed += 1

            # 状态判定（在 time_stop_days 窗口内逐日走：先判当前止损/止盈，再判当日是否触发保本抬升）
            if s.get("status") == "open":
                stop = float(s["stop"]) * adj if s.get("stop") else None
                target = float(s["target"]) * adj if s.get("target") else None
                be_trigger = float(s["be_trigger"]) * adj if s.get("be_trigger") else None
                be_price = float(s["be_price"]) * adj if s.get("be_price") else None
                be_usable = bool(be_trigger and be_price and (target is None or be_price < target))
                # 从第 1 天重放时必须以未触发状态起跑，防止上次未平仓持久化了后来的 be_hit
                be_hit = False
                eff_stop = stop

                limit = max(1, int(s.get("time_stop_days") or s2.TIME_STOP_DAYS))
                end_idx = min(len(dates) - 1, idx + limit)
                for j in range(idx + 1, end_idx + 1):
                    px = closes[dates[j]]
                    if eff_stop and px <= eff_stop:
                        s["status"] = "stopped"
                        s["closed_day"] = dates[j]
                        s["closed_price"] = round(px / adj, 4)
                        s["ret_pct"] = round((px / base_close - 1) * 100, 3) if base_close else None
                        if be_hit and be_usable and (stop is None or eff_stop > stop):
                            s["be_closed"] = True
                        changed += 1
                        break
                    if target and px >= target:
                        s["status"] = "targeted"
                        s["closed_day"] = dates[j]
                        s["closed_price"] = round(px / adj, 4)
                        s["ret_pct"] = round((px / base_close - 1) * 100, 3) if base_close else None
                        changed += 1
                        break
                    if be_usable and not be_hit and px >= be_trigger:
                        be_hit = True
                        eff_stop = max(eff_stop, be_price) if eff_stop else be_price
                        if not s.get("be_hit"):
                            s["be_hit"] = True
                            changed += 1
                else:
                    if idx + limit < len(dates):
                        timeout_day = dates[idx + limit]
                        px = closes[timeout_day]
                        s["status"] = "timeout"
                        s["closed_day"] = timeout_day
                        s["closed_price"] = round(px / adj, 4)
                        s["ret_pct"] = round((px / base_close - 1) * 100, 3) if base_close else None
                        changed += 1
    if changed:
        save(d)
    return total, changed


# ============ 统计 ============
def stats():
    d = load()
    rows = []
    for day in sorted(d["signals"].keys()):
        rows.extend(d["signals"][day])
    if not rows:
        return {"total": 0}
    closed = [r for r in rows if r.get("status") != "open" and r.get("ret_pct") is not None]
    wins = [r for r in closed if (r.get("ret_pct") or 0) > 0]
    losses = [r for r in closed if (r.get("ret_pct") or 0) <= 0]
    out = {
        "total": len(rows),
        "open": len([r for r in rows if r.get("status") == "open"]),
        "closed": len(closed),
        "stopped": len([r for r in rows if r.get("status") == "stopped"]),
        "targeted": len([r for r in rows if r.get("status") == "targeted"]),
        "timeout": len([r for r in rows if r.get("status") == "timeout"]),
        "abandoned": len([r for r in rows if r.get("status") == "abandoned"]),
        "be_hit": len([r for r in rows if r.get("be_hit")]),
        "be_closed": len([r for r in rows if r.get("be_closed")]),
        "win_rate": round(len(wins) / len(closed) * 100, 1) if closed else None,
        "avg_ret": round(sum(r["ret_pct"] for r in closed) / len(closed), 3) if closed else None,
        "avg_win": round(sum(r["ret_pct"] for r in wins) / len(wins), 3) if wins else None,
        "avg_loss": round(sum(r["ret_pct"] for r in losses) / len(losses), 3) if losses else None,
        "days": sorted(d["signals"].keys()),
        "updated": d.get("updated"),
    }
    # N 日平均收益
    for n in FILL_DAYS:
        vals = [s["filled"][str(n)]["ret_pct"] for s in rows
                if s.get("filled", {}).get(str(n), {}).get("ret_pct") is not None]
        out["avg_%dd" % n] = round(sum(vals) / len(vals), 3) if vals else None
        out["n_%dd" % n] = len(vals)
    return out


def format_stats(st=None):
    st = st or stats()
    if not st or not st.get("total"):
        return "前向记录：暂无数据（还没出过票，或还没跑过 --record）"
    L = []
    L.append("前向验证记录")
    # E-33：放弃的信号没有收益，不能算进「已结」，否则「已结 0（放弃 1）」自相矛盾
    L.append("  信号总数 %d  未结 %d  放弃 %d  已结 %d（止损 %d / 到目标 %d / 超时 %d）" % (
        st["total"], st["open"], st.get("abandoned", 0), st["closed"], st["stopped"],
        st["targeted"], st.get("timeout", 0)))
    if st["closed"]:
        L.append("  胜率 %.1f%%   平均收益 %+.2f%%   平均盈利 %+.2f%%   平均亏损 %+.2f%%" % (
            st["win_rate"], st["avg_ret"], st["avg_win"] or 0, st["avg_loss"] or 0))
    else:
        L.append("  还没有已结的信号，等止损/目标/10 日到期")
    parts = []
    for n in FILL_DAYS:
        v = st.get("avg_%dd" % n)
        c = st.get("n_%dd" % n) or 0
        if v is not None:
            parts.append("%d日 %+.2f%%(%d)" % (n, v, c))
    if parts:
        L.append("  N 日平均收益：" + "  ".join(parts))
    L.append("  记录日期 %d 个：%s" % (len(st["days"]), ", ".join(st["days"][-6:])))
    if st.get("updated"):
        L.append("  最后回填 %s" % st["updated"])
    return "\n".join(L)
