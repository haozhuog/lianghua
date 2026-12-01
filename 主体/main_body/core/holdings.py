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
import datetime as dt
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd

from config import settings as cfg
from core import strategy2 as s2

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


# ============ 台账读写 ============
def _load(path):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save(path, d):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def load_holdings():
    return _load(_file())


def load_closed():
    return _load(_closed_file())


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
    d = _load(file_path)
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
    d = _load(file_path)
    if code not in d:
        return False, "%s 不在持仓中" % code
    h = d.pop(code)
    h["status"] = "closed"
    h["sell_date"] = day
    h["sell_price"] = round(sell_px, 3) if sell_px is not None else None
    h["sell_note"] = note
    if sell_px is not None:
        buy_px = float(h.get("buy_price") or 0)
        sh = int(h.get("shares") or 0)
        cost = buy_px * sh
        gain = (sell_px - buy_px) * sh
        fee = (max(cost * s2.FEE_RATE, s2.MIN_FEE) + max(sell_px * sh * s2.FEE_RATE, s2.MIN_FEE)) if sh > 0 else 0.0
        h["pnl_amount"] = round(gain - fee, 2)
        # 口径统一：pnl_amount 已扣双边佣金，pnl_pct 也要扣，否则两个数对不上
        h["pnl_pct"] = round((gain - fee) / cost * 100, 3) if cost > 0 else None
        h["pnl_pct_gross"] = round((sell_px / buy_px - 1) * 100, 3) if buy_px > 0 else None
    _save(file_path, d)
    c = _load(closed_path)
    base_key = f"{code}@{h['buy_date']}"
    key = base_key
    seq = 2
    while key in c:
        key = f"{base_key}#{seq}"
        seq += 1
    c[key] = h
    _save(closed_path, c)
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
    d = df["日期"].astype(str).str[:10]
    return int((d > buy_day).sum())


def _with_raw_prices(ind):
    """把后复权指标表还原到裸价口径。

    台账里的 buy_price、plan["stop"]/["target"] 都是真实成交价（裸价），而本地
    CSV 存的是后复权价（hfq = 裸价 + 累计分红）。高分红 ETF 两者能差 80%，
    直接比较会把止损/目标/保本线全部判错。这里统一按
    offset = 收盘 - 原始收盘 还原，MA20 同减；ATR 是价差，加法复权下不变。
    """
    ind = ind.copy()
    close = pd.to_numeric(ind["收盘"], errors="coerce")
    if "原始收盘" in ind.columns:
        raw = pd.to_numeric(ind["原始收盘"], errors="coerce")
        raw = raw.where(raw > 0, close)
    else:
        raw = close.copy()
    ind["_裸收"] = raw
    ind["_偏移"] = close - raw
    ind["_MA20裸"] = pd.to_numeric(ind["MA20"], errors="coerce") - ind["_偏移"]
    return ind


def check_one(code, h, data_dict):
    """对一只持仓跑离场判定，返回结论 dict"""
    if code not in data_dict:
        return {"code": code, "error": "%s 无本地数据" % code}
    df = data_dict[code]
    if len(df) < 60:
        return {"code": code, "error": "%s 历史不足 60 天" % code}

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

    # 基准锁定买入当日（与 strategy2.make_plan 一致）
    row_buy = _row_on(ind, buy_day)
    atr_entry = float(row_buy["ATR"]) if (row_buy is not None and pd.notna(row_buy["ATR"])
                                          and row_buy["ATR"] > 0) else float(atr_now)
    ma20_entry = float(row_buy["_MA20裸"]) if (row_buy is not None and pd.notna(row_buy["_MA20裸"])
                                              and row_buy["_MA20裸"] > 0) else float(row["_MA20裸"])

    plan = h.get("plan") or {}
    # 止损：优先用建仓时锁定的，否则按买入日 ATR 重算
    if plan.get("stop"):
        stop = float(plan["stop"])
    else:
        dist = min(max(s2.STOP_ATR * atr_entry, buy_price * s2.STOP_MIN_PCT / 100.0),
                   buy_price * s2.STOP_MAX_PCT / 100.0)
        stop = round(buy_price - dist, 3)
    # 目标：优先锁定值
    if plan.get("target"):
        target = float(plan["target"])
    else:
        target = round(min(ma20_entry, buy_price + s2.TARGET_ATR * atr_entry,
                           buy_price * (1 + s2.TARGET_MAX_PCT / 100.0)), 3)
    # 保本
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
    time_stop_days = int(plan.get("time_stop_days") or s2.TIME_STOP_DAYS)

    hold_days = _trading_days_since(ind, buy_day)
    pnl_pct = (price / buy_price - 1) * 100
    pnl_amount = (price - buy_price) * shares

    # ---- 逐条判定（全部按收盘价）----
    sigs = []
    if price <= stop:
        sigs.append(("止损", "收盘 %.3f ≤ 止损 %.3f" % (price, stop)))
    # 保本：曾触发过保本线上方，则止损上移到成本价
    be_hit = False
    be_usable = bool(be_price and float(be_price) < target)   # 成本价高于目标时保本无意义
    after = ind[ind["日期"].astype(str).str[:10] >= buy_day]
    if be_usable and not after.empty:
        be_hit = bool((after["_裸收"].astype(float) >= be_trigger).any())
    eff_stop = stop
    if be_hit and be_usable and be_price and be_price > stop:
        eff_stop = float(be_price)
        if price <= eff_stop and not (price <= stop):
            sigs.append(("保本离场", "曾到保本线 %.3f，收盘 %.3f 回落至成本 %.3f"
                         % (be_trigger, price, eff_stop)))
    if price >= target:
        sigs.append(("回归到位", "收盘 %.3f ≥ 目标 %.3f（买入时 MA20）" % (price, target)))
    if hold_days >= time_stop_days:
        sigs.append(("时间止损", "已持有 %d 个交易日（上限 %d）" % (hold_days, time_stop_days)))

    if any(s[0] == "止损" for s in sigs):
        verdict, level = "★★★ 跌破止损，按规则卖出", 3
    elif any(s[0] == "保本离场" for s in sigs):
        verdict, level = "★★★ 回落至成本，保本离场", 3
    elif any(s[0] == "回归到位" for s in sigs):
        verdict, level = "★★★ 已到目标（MA20），止盈卖出", 3
    elif any(s[0] == "时间止损" for s in sigs):
        verdict, level = "★★★ 到时间上限，了结", 3
    elif pnl_pct <= -2.0:
        verdict, level = "★★ 浮亏 %.2f%%，接近止损，盯紧" % pnl_pct, 2
    elif price < float(row["_MA20裸"]) and pnl_pct < 0:
        verdict, level = "★ 跌破 MA20 且浮亏，转弱观察", 1
    else:
        verdict, level = "持有观察", 0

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
