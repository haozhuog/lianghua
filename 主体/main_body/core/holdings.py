"""
持仓台账 + 离场判定（P0-1）

为什么需要
- `position_tracker.py` 随策略1/总策略一起被删，此后**出票之后没有任何程序在执行离场规则**：
  止损 3~6%、0.6ATR 保本、MA20 止盈、10 交易日时间止损，全靠人肉盯。
- 本模块只做策略2 一套规则，不掺总策略的共轭配对（那套已废弃，见交接说明 §7）。

口径（需用户确认，见 §8.6-2）
- 台账由用户**手动录入成交价**（`--buy`），程序不假设成交。
- 离场判定按**收盘价**（用户的明确规则：止损按收盘判定，盘中不算）。
- 持有天数按**交易日**计，不是日历日。

台账文件：`data/holdings/holdings.json`
    {
      "517520": {
        "code": "517520", "name": "黄金股ETF永赢",
        "buy_price": 1.869, "buy_date": "2026-09-29",
        "shares": 500, "notes": "建仓", "status": "holding",
        "plan": {stop, target, be_trigger, be_price, time_stop_days},
        "added_at": "2026-10-11 22:08:08"
      }
    }

用法
    启动.bat tools/holdings.py --list              # 列出持仓
    启动.bat tools/holdings.py --buy 560860 1.110 100 --date 2026-11-24 --note 建仓
    启动.bat tools/holdings.py --sell 560860 --price 1.16 --date 2026-11-26
    启动.bat tools/holdings.py --check             # 逐只跑离场判定
"""
import contextlib
import copy
import datetime as dt
import json
import math
import os
import re
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd
import numpy as np

from config import settings as cfg
from core import strategy2 as s2
from core.logging_setup import get_logger as _get_logger

_log = _get_logger(__name__)

DIR = os.path.join(getattr(cfg, "DATA_DIR", "data"), "holdings")
_INIT_FILE = os.path.join(DIR, "holdings.json")
_INIT_CLOSED = os.path.join(DIR, "closed.json")
FILE = _INIT_FILE
CLOSED = _INIT_CLOSED


def _file():
    if FILE != _INIT_FILE:
        return FILE
    return os.path.join(getattr(cfg, "DATA_DIR", "data"), "holdings", "holdings.json")


def _closed_file():
    if CLOSED != _INIT_CLOSED:
        return CLOSED
    return os.path.join(getattr(cfg, "DATA_DIR", "data"), "holdings", "closed.json")


def _parse_day(day):
    if day is None or day == "":
        return dt.date.today().strftime("%Y-%m-%d")
    s = str(day).strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        raise ValueError(f"日期格式错误（需 YYYY-MM-DD）: {day}")
    try:
        return dt.date.fromisoformat(s).isoformat()
    except ValueError as e:
        raise ValueError(f"无效日期: {day}") from e


# ============ 并发保护（E-41）============
# 台账是「读 - 改 - 写」，两个入口（CLI / server API / 定时任务）同时操作会互相覆盖。
# 进程内用 RLock，跨进程用同目录锁文件（POSIX flock / Windows msvcrt.locking）。
_LOCK = threading.RLock()
_LOCK_DEPTH = 0
_LOCK_FD = None


def _lock_file():
    return os.path.join(os.path.dirname(os.path.abspath(_file())), ".holdings.lock")


def _try_lock_fd(fd):
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except (OSError, PermissionError):
        return False


def _unlock_fd(fd):
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
    except (OSError, PermissionError):
        pass


@contextlib.contextmanager
def ledger_lock(timeout=10.0):
    """台账互斥：进程内 RLock + 跨进程锁文件；超时抛 TimeoutError"""
    global _LOCK_DEPTH, _LOCK_FD
    if not _LOCK.acquire(timeout=timeout):
        raise TimeoutError("台账被占用（等待 %.0fs 超时）" % timeout)
    try:
        if _LOCK_DEPTH == 0:
            p = _lock_file()
            os.makedirs(os.path.dirname(p), exist_ok=True)
            fd = os.open(p, os.O_RDWR | os.O_CREAT, 0o600)
            try:
                import time as _t
                deadline = _t.time() + timeout
                while not _try_lock_fd(fd):
                    if _t.time() >= deadline:
                        raise TimeoutError("台账文件被其他进程占用")
                    _t.sleep(0.05)
                _LOCK_FD = fd
            except Exception:
                try:
                    os.close(fd)
                except OSError:
                    pass
                raise
        _LOCK_DEPTH += 1
        try:
            yield
        finally:
            _LOCK_DEPTH -= 1
            if _LOCK_DEPTH == 0 and _LOCK_FD is not None:
                _unlock_fd(_LOCK_FD)
                try:
                    os.close(_LOCK_FD)
                except OSError:
                    pass
                _LOCK_FD = None
    finally:
        _LOCK.release()


# ============ 台账读写 ============
def _load(path, strict=False):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            raise ValueError("台账 JSON 根对象必须是 dict")
        return d
    except Exception as e:
        _log.warning("读取台账失败 %s: %s", path, e, exc_info=True)
        if strict:
            raise ValueError(f"台账文件损坏，拒绝覆盖: {path}") from e
        return {}


def _save(path, d):
    from core.atomic_io import atomic_write_json
    atomic_write_json(path, d, indent=2)


def load_holdings():
    return _load(_file())


def load_closed():
    return _load(_closed_file())


def load_snapshot():
    """在台账锁保护下读取一致性快照，避免并发卖出读到半写状态。"""
    with ledger_lock():
        return _load(_file()), _load(_closed_file())


# ============ 买卖登记 ============
def buy(code, price, shares, day=None, note="", name="", plan=None):
    """登记买入。plan 可留空，后面 --check 会用 strategy2.make_plan 补"""
    code = str(code or "").strip()
    if not code:
        return False, "代码不能为空"
    if isinstance(price, bool):
        return False, "买入价必须大于 0"
    try:
        px = float(price)
    except (TypeError, ValueError):
        return False, f"买入价无效: {price}"
    if not math.isfinite(px) or px <= 0 or round(px, 3) <= 0:
        return False, "买入价必须大于 0"
    if isinstance(shares, bool):
        return False, "份额必须是大于 0 的整数"
    try:
        sh_f = float(shares)
    except (TypeError, ValueError):
        return False, f"份额无效: {shares}"
    if not math.isfinite(sh_f) or sh_f <= 0 or sh_f != int(sh_f):
        return False, "份额必须是大于 0 的整数"
    sh = int(sh_f)
    try:
        day = _parse_day(day)
    except ValueError as e:
        return False, str(e)
    if plan is not None and not isinstance(plan, dict):
        return False, "plan 必须是字典"

    file_path = _file()
    try:
        with ledger_lock():
            d = _load(file_path, strict=True)
            if code in d and d[code].get("status") == "holding":
                return False, "%s 已在持仓中，先 --sell 再买" % code
            d[code] = {
                "code": code, "name": name or code,
                "buy_price": round(px, 3), "buy_date": day,
                "shares": sh, "notes": note, "status": "holding",
                "plan": plan or {},
                "added_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
            _save(file_path, d)
    except (TimeoutError, ValueError) as e:
        return False, str(e)
    return True, "已登记买入 %s %.3f × %d 股（%s）" % (code, px, sh, day)


def sell(code, price=None, day=None, note=""):
    """登记卖出，移入 closed.json"""
    code = str(code or "").strip()
    if not code:
        return False, "代码不能为空"
    try:
        day = _parse_day(day)
    except ValueError as e:
        return False, str(e)
    sell_px = None
    if price is not None and price != "":
        if isinstance(price, bool):
            return False, "卖出价必须大于 0"
        try:
            sell_px = float(price)
        except (TypeError, ValueError):
            return False, f"卖出价无效: {price}"
        if not math.isfinite(sell_px) or sell_px <= 0 or round(sell_px, 3) <= 0:
            return False, "卖出价必须大于 0"

    file_path = _file()
    closed_path = _closed_file()
    try:
        with ledger_lock():
            d = _load(file_path, strict=True)
            if code not in d:
                return False, "%s 不在持仓中" % code
            return _sell_locked(code, d, file_path, closed_path, day, sell_px, note)
    except (TimeoutError, ValueError) as e:
        return False, str(e)


def _sell_locked(code, d, file_path, closed_path, day, sell_px, note):
    """调用方必须已持有 ledger_lock：持仓 → closed 的两步落盘在同一把锁里（E-41）"""
    d_before = copy.deepcopy(d)
    c = _load(closed_path, strict=True)
    h = d.pop(code)
    h["status"] = "closed"
    h["sell_date"] = day
    h["sell_price"] = round(sell_px, 3) if sell_px is not None else None
    h["sell_note"] = note
    if sell_px is not None:
        buy_px = float(h.get("buy_price") or 0)
        sh = int(h.get("shares") or 0)
        split_ratio = 1.0
        try:
            from core import data_processor as dp
            df = dp.load_local_data(code)
            if df is not None and not getattr(df, "empty", True):
                f_buy = _split_factor_on(df, str(h.get("buy_date") or "")[:10])
                f_sell = _split_factor_on(df, day)
                if f_sell > 0 and f_buy > 0:
                    split_ratio = f_buy / f_sell
        except Exception as e:
            _log.warning("_sell_locked 折算检查失败 %s: %s", code, e, exc_info=True)
        if abs(split_ratio - 1.0) > 1e-6 and split_ratio > 0:
            buy_px = buy_px * split_ratio
            sh = max(1, int(round(sh / split_ratio)))
            h["split_factor"] = round(split_ratio, 6)
        cost = buy_px * sh
        gain = (sell_px - buy_px) * sh
        fee = (max(cost * s2.FEE_RATE, s2.MIN_FEE) + max(sell_px * sh * s2.FEE_RATE, s2.MIN_FEE)) if sh > 0 else 0.0
        h["pnl_amount"] = round(gain - fee, 2)
        # 口径统一：pnl_amount 已扣双边佣金，pnl_pct 也要扣，否则两个数对不上
        h["pnl_pct"] = round((gain - fee) / cost * 100, 3) if cost > 0 else None
        h["pnl_pct_gross"] = round((sell_px / buy_px - 1) * 100, 3) if buy_px > 0 else None
    base_key = f"{code}@{h['buy_date']}"
    key = base_key
    seq = 2
    while key in c:
        key = f"{base_key}#{seq}"
        seq += 1
    c[key] = h
    _save(file_path, d)
    try:
        _save(closed_path, c)
    except Exception:
        try:
            _save(file_path, d_before)
        except Exception as rollback_err:
            _log.error("_sell_locked 回滚 holdings 失败 %s: %s", code, rollback_err, exc_info=True)
        raise
    return True, "已登记卖出 %s（%s）%s" % (
        code, day, ("%.3f" % sell_px) if sell_px is not None else "未填价格")


# ============ 离场判定 ============
def _row_on(df, day):
    """取指定日期那行；没有就取之前最近一行"""
    d = df.copy()
    d["_d"] = d["日期"].astype(str).str[:10]
    sub = d[d["_d"] <= day]
    if sub.empty:
        return None
    return sub.iloc[-1]


def _trading_days_since(df, buy_day):
    """持有交易日数（含买入日；买入日非交易日则从下一个交易日算第 1 天）"""
    d = df["日期"].astype(str).str[:10]
    return int((d >= buy_day).sum())


def _split_factor_on(df, day):
    """返回该日期之后（不含当日）发生的份额折算累计因子。

    折算前价格 × 因子 ≈ 折算后价格。没有折算返回 1.0。
    因子取自 data_processor.split_factors（只在原始收盘同步跳变时才认）。
    """
    if df is None or getattr(df, "empty", True):
        return 1.0
    try:
        from core.data_processor import split_factors
    except Exception:
        return 1.0
    try:
        factors = split_factors(df)
    except Exception:
        return 1.0
    # split_factors 返回的已经是「从该折算日往后乘」的累计因子，
    # 所以只需取买入日之后的**第一个**折算日的因子，不能把所有项连乘
    # （连乘会把两次折算的累计因子重复计算，实测 0.1192 × 0.4884 → 0.0582）。
    later = sorted(str(d)[:10] for d in factors if str(day)[:10] < str(d)[:10])
    if not later:
        return 1.0
    total = float(factors.get(later[0], factors.get(next(d for d in factors if str(d)[:10] == later[0]), 1.0)))
    return total if total > 0 else 1.0


def _rescale_plan(plan, factor):
    """把建仓时锁定的价格类字段折算到当前口径（其他字段原样保留）"""
    if not plan or factor == 1.0:
        return plan
    out = dict(plan)
    for k in ("stop", "target", "be_trigger", "be_price", "entry", "abandon_open"):
        v = out.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            out[k] = round(float(v) * factor, 3)
    return out


def _raw_in_current_scale(df):
    """把「原始收盘」换算到当前口径（折算前的价格 × 累计因子）。

    份额折算日之前的价格单位不同（4:1 折算就是 4 倍），直接跨折算日比较
    裸价、算 MA20、算收益都是错的。这里把折算前段的裸价乘上累计因子，
    使整条裸价序列与最新交易日同口径（份额未反向缩放，只用于比价）。
    """
    raw = pd.to_numeric(df["原始收盘"], errors="coerce")
    if getattr(df, "empty", True) or "日期" not in df.columns:
        return raw
    try:
        from core.data_processor import split_factors
        factors = split_factors(df)
    except Exception:
        factors = {}
    if not factors:
        return raw
    days = df["日期"].astype(str).str[:10].to_numpy()
    split_days = np.array(sorted(str(d)[:10] for d in factors), dtype="U10")
    split_cum = np.array([float(factors[d]) for d in split_days], dtype=float)
    # 已发生的折算个数 pos：0 表示还没折算过（无需换算），
    # j 表示该行之后还有 j 次折算 —— 直接取 split_cum[j]（已是累计值）。
    pos = np.searchsorted(split_days, days, side="right")
    scale = np.ones(len(df), dtype=float)
    has = pos < len(split_days)
    scale[has] = split_cum[pos[has]]
    return raw * pd.Series(scale, index=df.index, dtype=float)


def _with_raw_prices(ind):
    """把后复权指标表还原到裸价口径。

    台账里的 buy_price、plan["stop"]/["target"] 都是真实成交价（裸价），而本地
    CSV 存的是后复权价（hfq = 裸价 + 累计分红）。高分红 ETF 两者能差 80%，
    直接比较会把止损/目标/保本线全部判错。这里统一按
    offset = 收盘 - 原始收盘 还原，MA20 同减；ATR 是价差，加法复权下不变。
    折算日前后裸价单位不同的，换算到当前口径再算 offset，避免断层。
    """
    ind = ind.copy()
    close = pd.to_numeric(ind["收盘"], errors="coerce")
    if "原始收盘" in ind.columns:
        raw = _raw_in_current_scale(ind)
        raw = raw.where(raw > 0, close)
    else:
        raw = close.copy()
    ind["_裸收"] = raw
    ind["_偏移"] = close - raw
    ind["_MA20裸"] = pd.to_numeric(ind["MA20"], errors="coerce") - ind["_偏移"]
    return ind


def _target_above_buy(buy_price, atr_entry, ma20_entry):
    """目标价必须高于成本；MA20 低于成本时不参与，否则会立即触发“止盈”。"""
    candidates = [
        buy_price + s2.TARGET_ATR * atr_entry,
        buy_price * (1 + s2.TARGET_MAX_PCT / 100.0),
    ]
    if math.isfinite(ma20_entry) and ma20_entry > buy_price:
        candidates.append(ma20_entry)
    valid = [c for c in candidates if math.isfinite(c) and c > buy_price]
    if not valid:
        valid = [buy_price * (1 + s2.TARGET_MAX_PCT / 100.0)]
    target = round(min(valid), 3)
    if target <= buy_price:
        target = round(buy_price + s2.TICK, 3)
    return target


def resolve_levels(plan, buy_price, shares, atr_entry, ma20_entry):
    """把「建仓时锁定的计划」解析成 止损/目标/保本/时间止损（E-66 抽出的纯函数）

    优先级：台账里锁定的 plan（backtest 与 make_plan 同源）-> 按 strategy2 常量重算。
    这样同一个仓位在 backtest / make_plan / 持仓台账 三处的口径完全一致。
    """
    plan = plan or {}
    if plan.get("stop"):
        stop = float(plan["stop"])
    else:
        dist = min(max(s2.STOP_ATR * atr_entry, buy_price * s2.STOP_MIN_PCT / 100.0),
                   buy_price * s2.STOP_MAX_PCT / 100.0)
        stop = round(buy_price - dist, 3)
    if plan.get("target"):
        target = float(plan["target"])
        plan_target = target
        if not (math.isfinite(target) and target > buy_price):
            target = _target_above_buy(buy_price, atr_entry, ma20_entry)
    else:
        plan_target = None
        target = _target_above_buy(buy_price, atr_entry, ma20_entry)
    be_trigger = plan.get("be_trigger") or round(buy_price + s2.BE_ATR * atr_entry, 3)
    be_price = plan.get("be_price")
    fee_warn = ""
    if not be_price:
        amt = buy_price * shares
        bf = max(amt * s2.FEE_RATE, s2.MIN_FEE)
        sf = max(buy_price * shares * s2.FEE_RATE, s2.MIN_FEE)
        be_price = round((buy_price + (bf + sf) / shares) if shares else buy_price, 3)
        # 仓位过小：最低佣金 5 元把成本抬得太高，保本线会失真
        if shares and (bf + sf) / shares / buy_price > 0.02:
            fee_warn = "仓位偏小（%d 股 %.0f 元），双边佣金 %.0f 元占 %.1f%%，保本线被抬高" % (
                shares, amt, bf + sf, (bf + sf) / amt * 100)
    return {
        "stop": stop, "target": target, "be_trigger": be_trigger,
        "be_price": float(be_price), "fee_warn": fee_warn,
        "time_stop_days": int(plan.get("time_stop_days") or s2.TIME_STOP_DAYS),
        "abandon_open": plan.get("abandon_open") or plan_target or target,
    }


def judge(pnl_pct, price, ma20_raw, stop, target, eff_stop,
          hold_days, time_stop_days, be_trigger=None):
    """逐条离场判定（E-66 抽出的纯函数），返回 (sigs, verdict, level)"""
    sigs = []
    if price <= stop:
        sigs.append(("止损", "收盘 %.3f ≤ 止损 %.3f" % (price, stop)))
    if price <= eff_stop and not (price <= stop):
        detail = ("曾到保本线 %.3f，收盘 %.3f 回落至成本 %.3f"
                  % (be_trigger, price, eff_stop)) if be_trigger else (
                  "收盘 %.3f 回落至成本 %.3f" % (price, eff_stop))
        sigs.append(("保本离场", detail))
    if price >= target:
        sigs.append(("回归到位", "收盘 %.3f ≥ 目标 %.3f" % (price, target)))
    if hold_days >= time_stop_days:
        sigs.append(("时间止损", "已持有 %d 个交易日（上限 %d）" % (hold_days, time_stop_days)))

    if any(x[0] == "止损" for x in sigs):
        verdict, level = "★★★ 跌破止损，按规则卖出", 3
    elif any(x[0] == "保本离场" for x in sigs):
        verdict, level = "★★★ 回落至成本，保本离场", 3
    elif any(x[0] == "回归到位" for x in sigs):
        verdict, level = "★★★ 已到目标，止盈卖出", 3
    elif any(x[0] == "时间止损" for x in sigs):
        verdict, level = "★★★ 到时间上限，了结", 3
    elif pnl_pct <= -2.0:
        verdict, level = "★★ 浮亏 %.2f%%，接近止损，盯紧" % pnl_pct, 2
    elif price < float(ma20_raw) and pnl_pct < 0:
        verdict, level = "★ 跌破 MA20 且浮亏，转弱观察", 1
    else:
        verdict, level = "持有观察", 0
    return sigs, verdict, level


def check_one(code, h, data_dict):
    """对一只持仓跑离场判定，返回结论 dict"""
    if code not in data_dict:
        return {"code": code, "error": "%s 无本地数据" % code}
    df = data_dict[code]
    if len(df) < 60:
        return {"code": code, "error": "%s 历史不足 60 天" % code}

    from core import data_processor as dp
    df = dp.fix_breaks(df)
    ind = _with_raw_prices(s2.add_indicators(df))
    row = ind.iloc[-1]
    price = float(row["_裸收"])
    today = str(row["日期"])[:10]
    atr_now = row["ATR"]
    if pd.isna(atr_now) or atr_now <= 0:
        return {"code": code, "error": "%s ATR 计算失败" % code}

    buy_price = float(h.get("buy_price") or 0)
    if buy_price <= 0:
        return {"code": code, "error": "%s 买入价无效（<=0）" % code}
    buy_day = str(h["buy_date"])[:10]
    shares = int(h.get("shares") or 0)
    if shares <= 0:
        return {"code": code, "error": "%s 持仓份额无效（<=0）" % code}

    # 份额折算：台账里的成交价/计划是折算前口径，统一换算到当前口径
    split_factor = _split_factor_on(df, buy_day)
    reshaped = False
    if split_factor != 1.0:
        buy_price = buy_price * split_factor
        shares = int(round(shares / split_factor))
        if shares <= 0:
            return {"code": code, "error": "%s 折算后持仓不足 1 份" % code}
        reshaped = True

    # 基准锁定买入当日（与 strategy2.make_plan 一致）
    row_buy = _row_on(ind, buy_day)
    atr_entry = float(row_buy["ATR"]) if (row_buy is not None and pd.notna(row_buy["ATR"])
                                          and row_buy["ATR"] > 0) else float(atr_now)
    ma20_entry = float(row_buy["_MA20裸"]) if (row_buy is not None and pd.notna(row_buy["_MA20裸"])
                                              and row_buy["_MA20裸"] > 0) else float(row["_MA20裸"])

    plan = _rescale_plan(h.get("plan") or {}, split_factor)
    lv = resolve_levels(plan, buy_price, shares, atr_entry, ma20_entry)
    stop, target = lv["stop"], lv["target"]
    be_trigger, be_price = lv["be_trigger"], lv["be_price"]
    fee_warn = lv["fee_warn"]
    time_stop_days = lv["time_stop_days"]

    hold_days = _trading_days_since(ind, buy_day)
    pnl_pct = (price / buy_price - 1) * 100
    pnl_amount = (price - buy_price) * shares

    # 放弃线：次日开盘 ≥ 目标（或 plan.abandon_open）本就不该买
    abandon_open = lv["abandon_open"]
    warn = ""
    if abandon_open and buy_price >= float(abandon_open) - 1e-9:
        warn = ("买入价 %.3f 已≥放弃线 %.3f：按策略2 次日开盘达到目标应放弃买入，"
                "这笔仓位建议尽快了结" % (buy_price, float(abandon_open)))

    # 保本：曾触发过保本线上方，则止损上移到成本价
    be_usable = bool(be_price and float(be_price) < target)   # 成本价高于目标时保本无意义
    after = ind[ind["日期"].astype(str).str[:10] >= buy_day]
    be_hit = bool(be_usable and not after.empty
                  and (after["_裸收"].astype(float) >= be_trigger).any())
    eff_stop = stop
    if be_hit and be_usable and be_price > stop:
        eff_stop = float(be_price)

    sigs, verdict, level = judge(pnl_pct, price, row["_MA20裸"], stop, target, eff_stop,
                                hold_days, time_stop_days, be_trigger)

    return {
        "code": code, "name": h.get("name") or code,
        "date": today, "price": price,
        "buy_price": buy_price, "buy_date": buy_day, "shares": shares,
        "hold_days": hold_days,
        "pnl_pct": round(pnl_pct, 2), "pnl_amount": round(pnl_amount, 2),
        "stop": round(stop, 3), "eff_stop": round(eff_stop, 3),
        "target": round(target, 3),
        "be_trigger": round(be_trigger, 3), "be_price": round(float(be_price), 3),
        "be_hit": be_hit, "be_usable": be_usable, "fee_warn": fee_warn,
        "dist_stop": round((price / eff_stop - 1) * 100, 2),
        "dist_target": round((target / price - 1) * 100, 2),
        "time_left": max(0, time_stop_days - hold_days),
        "signals": sigs, "verdict": verdict, "level": level,
        "abandon_open": round(float(abandon_open), 3) if abandon_open else None,
        "abandon_warn": warn,
        "split_factor": split_factor, "reshaped": reshaped,
    }


def check_all(data_dict=None):
    hs = load_holdings()
    active_codes = [c for c, h in hs.items() if h.get("status") == "holding"]
    if not active_codes:
        return []
    if data_dict is None:
        from core import data_processor as dp
        if hasattr(dp, "load_codes_clean"):
            data_dict = dp.load_codes_clean(active_codes)
        else:
            data_dict = dp.load_all_clean()
    out = []
    for code in active_codes:
        h = hs[code]
        try:
            out.append(check_one(code, h, data_dict))
        except Exception as e:
            out.append({"code": code, "error": f"{code} 检查失败: {e}"})
    return out


# ============ 输出 ============
def format_one(r):
    if r.get("error"):
        return ["%s：%s" % (r["code"], r["error"])]
    L = []
    L.append("%s %s   %s 收盘 %.3f" % (r["code"], r["name"], r["date"], r["price"]))
    L.append("  买入 %.3f（%s）%d 股   持有 %d 个交易日" % (
        r["buy_price"], r["buy_date"], r["shares"], r["hold_days"]))
    L.append("  浮动 %+.2f%%（%+.0f 元）" % (r["pnl_pct"], r["pnl_amount"]))
    if r["be_hit"] and abs(r["eff_stop"] - r["stop"]) > 1e-9:
        L.append("  止损 %.3f → 已上移至保本价 %.3f（距 %+.2f%%）" % (
            r["stop"], r["eff_stop"], r["dist_stop"]))
    else:
        L.append("  止损 %.3f（距 %+.2f%%）%s" % (
            r["stop"], r["dist_stop"], " 已触发保本但成本价低于原止损" if r["be_hit"] else ""))
    L.append("  目标 %.3f（距 %+.2f%%）   保本线 %.3f → 成本 %.3f" % (
        r["target"], r["dist_target"], r["be_trigger"], r["be_price"]))
    L.append("  时间止损还剩 %d 个交易日" % r["time_left"])
    if r.get("reshaped"):
        L.append("  份额折算 ×%.4f：买入价/止损/目标/保本已换算到当前口径" % r["split_factor"])
    if r.get("abandon_warn"):
        L.append("  !! " + r["abandon_warn"])
    if r.get("fee_warn"):
        L.append("  !! " + r["fee_warn"])
    if r["signals"]:
        for name, desc in r["signals"]:
            L.append("  >> %s：%s" % (name, desc))
    L.append("  结论 %s" % r["verdict"])
    return L


def format_all(rs=None):
    rs = rs if rs is not None else check_all()
    if not rs:
        return "当前无持仓（台账 data/holdings/holdings.json 为空）"
    L = []
    for r in rs:
        L.extend(format_one(r))
        L.append("")
    urgent = [r for r in rs if r.get("level", 0) >= 3]
    if urgent:
        L.append("=== 需要今天处理的 %d 只 ===" % len(urgent))
        for r in urgent:
            L.append("  %s %s  %s" % (r["code"], r["name"], r["verdict"]))
    return "\n".join(L)
