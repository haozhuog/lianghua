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
- 单文件 `data/cache/forward_records.json`，结构：
    {
      "signals": { "<日期>": [ {信号...}, ... ] },     # 出票当日写入
      "updated": "YYYY-MM-DD HH:MM:SS"                 # 最后回填时间
    }
- 回填只读本地 CSV，不联网。

用法
    # 出票后记录（面板/命令行都会自动调）
    venv/bin/python tools/forward_log.py --record
    # 回填收益（收盘后跑）
    venv/bin/python tools/forward_log.py --fill
    # 看统计
    venv/bin/python tools/forward_log.py --stats
"""
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import settings as cfg

FILE = os.path.join(getattr(cfg, "CACHE_DIR", os.path.join(cfg.DATA_DIR, "cache")),
                    "forward_records.json")
FILL_DAYS = (1, 3, 5, 10, 20)


# ============ 读写 ============
def load():
    if not os.path.exists(FILE):
        return {"signals": {}, "updated": None}
    try:
        with open(FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict) or "signals" not in d:
            return {"signals": {}, "updated": None}
        return d
    except Exception:
        return {"signals": {}, "updated": None}


def save(d):
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    d["updated"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    tmp = FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, FILE)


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
            close = float(df["收盘"].iloc[-1])
            day = str(df["日期"].iloc[-1])[:10]
        except Exception:
            pass
    if close is None:
        close = float(r.get("price") or 0) or None
    return {
        "code": code,
        "name": r.get("_name") or "",
        "side": side,                      # watch / rec
        "date": day or dt.date.today().strftime("%Y-%m-%d"),
        "close": close,
        "entry": plan.get("entry") or close,
        "stop": plan.get("stop") or lv.get("stop_loss"),
        "target": plan.get("target") or lv.get("target"),
        "be_trigger": plan.get("be_trigger"),
        "be_price": plan.get("be_price"),
        "shares": plan.get("shares"),
        "odds": r.get("odds_net"),
        "stop_pct": plan.get("stop_pct"),
        "target_pct": plan.get("target_pct"),
        "score": r.get("score"),
        "extra": r.get("extra_info") or "",
        "filled": {},                      # {"1": {...}, "5": {...}}
        "status": "open",                  # open / stopped / targeted / timeout
        "closed_day": None,
        "closed_price": None,
        "ret_pct": None,
    }


def record(watch, rec, data_dict=None, dry=False):
    """把当天出票写进台账；同一天重复跑只更新不重复追加

    关键：台账日期用**数据日期**（本地 CSV 末行），不是系统日期。
    否则收盘前跑会用「今天」标一条实际是昨天收盘的信号，回填时对不上。
    """
    d = load()
    rows = []
    for side, arr in (("watch", watch or []), ("rec", rec or [])):
        for r in arr:
            if not r or not r.get("code"):
                continue
            rows.append(_snapshot(r, side, data_dict))
    if not rows:
        return 0, "今天没有出票，未记录"
    # 以信号快照里的数据日期为准（同一天所有票应当一致）
    day = rows[0].get("date") or dt.date.today().strftime("%Y-%m-%d")
    d["signals"][day] = rows
    if dry:
        return len(rows), "（dry-run 未写盘）"
    save(d)
    return len(rows), "已记录 %d 条到 %s" % (len(rows), day)


# ============ 回填 ============
def _load_close(code):
    """读本地 CSV，返回 {日期: 收盘}（按日期升序）"""
    from core import data_processor as dp
    try:
        df = dp.load_local_data(code)
        if df is None or df.empty:
            return {}
        out = {}
        for _, row in df.iterrows():
            out[str(row["日期"])[:10]] = float(row["收盘"])
        return out
    except Exception:
        return {}


def fill():
    """回填所有未结信号的 N 日收益与状态"""
    d = load()
    total = 0
    changed = 0
    cache = {}
    for day in sorted(d["signals"].keys()):
        for s in d["signals"][day]:
            total += 1
            code = s["code"]
            if code not in cache:
                cache[code] = _load_close(code)
            closes = cache[code]
            if not closes:
                continue
            dates = sorted(closes.keys())
            base_day = s["date"]
            if base_day not in dates:
                continue
            idx = dates.index(base_day)
            base_close = closes[base_day]

            # N 日收益
            for n in FILL_DAYS:
                j = idx + n
                if j >= len(dates):
                    continue
                k = str(n)
                if k in s.get("filled", {}):
                    continue
                px = closes[dates[j]]
                s.setdefault("filled", {})[k] = {
                    "date": dates[j],
                    "close": round(px, 4),
                    "ret_pct": round((px / base_close - 1) * 100, 3) if base_close else None,
                }
                changed += 1

            # 状态判定（逐日走，直到触发）
            if s.get("status") == "open":
                stop = s.get("stop")
                target = s.get("target")
                for j in range(idx + 1, len(dates)):
                    px = closes[dates[j]]
                    if stop and px <= stop:
                        s["status"] = "stopped"
                        s["closed_day"] = dates[j]
                        s["closed_price"] = round(px, 4)
                        s["ret_pct"] = round((px / base_close - 1) * 100, 3)
                        changed += 1
                        break
                    if target and px >= target:
                        s["status"] = "targeted"
                        s["closed_day"] = dates[j]
                        s["closed_price"] = round(px, 4)
                        s["ret_pct"] = round((px / base_close - 1) * 100, 3)
                        changed += 1
                        break
                else:
                    if len(dates) - 1 - idx >= 10:
                        px = closes[dates[-1]]
                        s["status"] = "timeout"
                        s["closed_day"] = dates[-1]
                        s["closed_price"] = round(px, 4)
                        s["ret_pct"] = round((px / base_close - 1) * 100, 3)
                        changed += 1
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
    L.append("  信号总数 %d  未结 %d  已结 %d（止损 %d / 到目标 %d / 超时 %d）" % (
        st["total"], st["open"], st["closed"], st["stopped"], st["targeted"], st["timeout"]))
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
