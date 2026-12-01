"""
盯盘模块（5 分钟粒度）

用途
- 选中一只票，持续抓它的 5 分钟 K 线，缓存到 data/cache/minute/{code}_5m.csv
- 窗口只保留最近 2 个交易日（昨日 09:30 → 现在），收盘后留到次日开盘
- 算出盘中结论：分时均价、开盘 30 分钟区间、最近 30 分钟量能、5 分钟均线、关键位距离
- 命中条件推微信；每只票每个条件当天只推一次

设计要点
- 一次请求整窗拉取（新浪 getKLineData，scale=5，自带成交额），整份覆盖缓存：
  不拼接、不去重，天然跨日滚动
- 只读行情：不写 data/ETF、不碰 money 与凭据
- 结论口径由 AI 定（2026-10-29 用户授权）：-5 ~ +5 打分 → 一句话判定

单独运行见 tools/watch_alert.py；面板里作为模块调用 watcher.loop()
"""
import datetime as dt
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd
import requests

from config import settings as cfg

URL = "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
HEADERS = {"Referer": "https://finance.sina.com.cn/", "User-Agent": "Mozilla/5.0"}
SCALE = 5
DATALEN = 192
KEEP_DAYS = 2
POLL = 60

CACHE_ROOT = getattr(cfg, "CACHE_DIR", None) or os.path.join(
    getattr(cfg, "DATA_DIR", "data"), "cache")
MIN_DIR = os.path.join(CACHE_ROOT, "minute")
STATE_FILE = os.path.join(CACHE_ROOT, "watch_state.json")
LOG_FILE = os.path.join(CACHE_ROOT, "watch_alert.log")
_DEFAULT_CACHE_ROOT = CACHE_ROOT
_DEFAULT_MIN_DIR = MIN_DIR
_DEFAULT_STATE_FILE = STATE_FILE
_DEFAULT_LOG_FILE = LOG_FILE


def _cache_root():
    if CACHE_ROOT != _DEFAULT_CACHE_ROOT:
        return CACHE_ROOT
    return getattr(cfg, "CACHE_DIR", None) or os.path.join(
        getattr(cfg, "DATA_DIR", "data"), "cache")


def _min_dir():
    if MIN_DIR != _DEFAULT_MIN_DIR:
        return MIN_DIR
    return os.path.join(_cache_root(), "minute")


def _state_file():
    if STATE_FILE != _DEFAULT_STATE_FILE:
        return STATE_FILE
    return os.path.join(_cache_root(), "watch_state.json")


def _log_file():
    if LOG_FILE != _DEFAULT_LOG_FILE:
        return LOG_FILE
    return os.path.join(_cache_root(), "watch_alert.log")


def _sym(code):
    return ("sh" if str(code).startswith(("5", "6", "9")) else "sz") + str(code)


def cache_path(code):
    return os.path.join(_min_dir(), "%s_5m.csv" % code)


def in_session(now=None):
    """工作日 9:25-11:35 / 12:55-15:05 才算交易时段"""
    now = now or dt.datetime.now()
    if now.weekday() >= 5:
        return False
    t = now.time()
    return (dt.time(9, 25) <= t <= dt.time(11, 35)) or (dt.time(12, 55) <= t <= dt.time(15, 5))


def fetch_min(code, datalen=DATALEN, tries=3, timeout=20):
    """一次请求拿 5 分钟 K 线；失败重试 tries 次仍失败就抛"""
    params = {"symbol": _sym(code), "scale": SCALE, "ma": "no", "datalen": datalen}
    err = None
    for k in range(tries):
        try:
            r = requests.get(URL, params=params, headers=HEADERS, timeout=timeout)
            r.raise_for_status()
            text = (r.text or "").strip()
            if not text or text == "null":
                raise ValueError("新浪返回空")
            data = json.loads(text)
            if not isinstance(data, list) or not data:
                raise ValueError("新浪返回格式不对")
            rows = []
            for b in data:
                rows.append({
                    "时间": b["day"],
                    "开": float(b["open"]), "高": float(b["high"]),
                    "低": float(b["low"]), "收": float(b["close"]),
                    "量": float(b["volume"]), "额": float(b["amount"]),
                })
            df = pd.DataFrame(rows)
            df["时间"] = pd.to_datetime(df["时间"])
            return df.sort_values("时间").reset_index(drop=True)
        except Exception as e:
            err = e
            if k < tries - 1:
                time.sleep(min(3 * (k + 1), 6))
    raise RuntimeError("抓 %s 分钟线失败: %s" % (code, err))


def keep_window(df, days=KEEP_DAYS):
    """只留最近 days 个交易日；收盘后原来的今天变成昨天，窗口自动往前滚"""
    if df is None or df.empty:
        return df
    d = df.copy()
    d["_日"] = d["时间"].dt.date
    keep = sorted(d["_日"].unique())[-days:]
    d = d[d["_日"].isin(keep)]
    return d.drop(columns=["_日"]).reset_index(drop=True)


def save_cache(code, df):
    mdir = _min_dir()
    os.makedirs(mdir, exist_ok=True)
    out = df.copy()
    out["抓取时间"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    dst = cache_path(code)
    tmp = f"{dst}.{os.getpid()}.{threading.get_ident()}.tmp"
    out.to_csv(tmp, index=False, encoding="utf-8")
    os.replace(tmp, dst)


def load_cache(code):
    p = cache_path(code)
    if not os.path.exists(p):
        return None
    df = pd.read_csv(p, encoding="utf-8")
    df["时间"] = pd.to_datetime(df["时间"])
    return df


def refresh(code, days=KEEP_DAYS, tries=3, timeout=20):
    """整窗覆盖：拉全量 → 剪到最近 days 天 → 落盘"""
    df = keep_window(fetch_min(code, tries=tries, timeout=timeout), days)
    save_cache(code, df)
    return df


def verdict_of(score):
    if score >= 2.5:
        return "强势上攻"
    if score >= 1.0:
        return "偏强"
    if score > -1.0:
        return "震荡"
    if score > -2.5:
        return "偏弱"
    return "弱势下探"


def analyze(code, df, stop=None, target=None, name=""):
    """把窗口内的 5 分钟线算成一份结论字典；没有数据返回 None"""
    if df is None or df.empty:
        return None
    dates = sorted(set(df["时间"].dt.date))
    today = dates[-1]
    t = df[df["时间"].dt.date == today].reset_index(drop=True)
    y = df[df["时间"].dt.date != today]
    last = t.iloc[-1]
    price = float(last["收"])
    open_ = float(t.iloc[0]["开"])
    high = float(t["高"].max())
    low = float(t["低"].min())
    vol = float(t["量"].sum())
    amt = float(t["额"].sum())
    vwap = (amt / vol) if vol > 0 else price
    prev_close = None
    if not y.empty:
        yd = sorted(set(y["时间"].dt.date))[-1]
        prev_close = float(y[y["时间"].dt.date == yd].iloc[-1]["收"])
    chg = ((price / prev_close - 1) * 100) if prev_close else None
    orb = t.head(6)
    orb_high = float(orb["高"].max())
    orb_low = float(orb["低"].min())
    recent = t.tail(6)
    vol_recent = float(recent["额"].sum())
    vol_same = None
    if not y.empty:
        stamps = list(recent["时间"].dt.strftime("%H:%M"))
        same = y[y["时间"].dt.strftime("%H:%M").isin(stamps)]
        if not same.empty:
            vol_same = float(same["额"].sum())
    vol_ratio = (vol_recent / vol_same) if vol_same else None
    ma20 = float(t["收"].tail(20).mean()) if len(t) >= 20 else None
    rng = high - low
    pos = ((price - low) / rng) if rng > 0 else 0.5
    if price > orb_high:
        orb_state = "在上方"
    elif price < orb_low:
        orb_state = "在下方"
    else:
        orb_state = "在区间内"
    bull = int((t["收"].tail(6) > t["开"].tail(6)).sum())
    score = 0.0
    score += 1.5 if price > vwap else -1.5
    score += 1.0 if price > open_ else -1.0
    if ma20:
        score += 1.0 if price > ma20 else -1.0
    if price > orb_high:
        score += 1.0
    elif price < orb_low:
        score -= 1.0
    if vol_ratio is not None:
        if vol_ratio >= 1.5:
            score += 1.0 if price >= vwap else -1.0
        elif vol_ratio <= 0.7:
            score -= 0.5
    if pos >= 0.8:
        score += 0.5
    elif pos <= 0.2:
        score -= 0.5
    chg15 = None
    if len(t) >= 4:
        _c0 = float(t["收"].iloc[-4])
        if _c0:
            chg15 = (price / _c0 - 1) * 100
    consec = 0
    for _k in range(len(t) - 1, -1, -1):
        if float(t["收"].iloc[_k]) < float(t["开"].iloc[_k]):
            consec += 1
        else:
            break
    decline = ""
    if chg15 is not None and chg15 < -0.05:
        _brk = []
        if price < vwap:
            _brk.append("破均价")
        if price < orb_low:
            _brk.append("破开盘低点")
        if ma20 and price < ma20:
            _brk.append("破5分钟MA20")
        if chg15 <= -0.8:
            _fast = "急跌"
        elif chg15 <= -0.3:
            _fast = "偏快下跌"
        else:
            _fast = "缓慢阴跌"
        if vol_ratio and vol_ratio >= 1.5:
            _vol = "放量 %0.1f 倍" % vol_ratio
        elif vol_ratio and vol_ratio <= 0.7:
            _vol = "缩量 %0.1f 倍" % vol_ratio
        else:
            _vol = "量能平平"
        decline = "%s（15分钟 %+.2f%%，%s%s）" % (
            _fast, chg15, _vol, ("，" + "，".join(_brk)) if _brk else "")
    # ---------- 势能分（-100 ~ +100）----------
    chg30 = None
    prior15 = None
    if len(t) >= 7:
        _c7 = float(t["收"].iloc[-7])
        if _c7:
            chg30 = (price / _c7 - 1) * 100
            prior15 = (float(t["收"].iloc[-4]) / _c7 - 1) * 100
    elif len(t) >= 4:
        _c0s = float(t["收"].iloc[0])
        if _c0s:
            prior15 = (float(t["收"].iloc[-4]) / _c0s - 1) * 100

    def _clamp(v):
        return max(-1.0, min(1.0, v))

    _speed = _clamp((chg15 or 0.0) / 1.0)                      # 速度 40%：15分钟涨跌 1% 打满
    _accel = _clamp(((chg15 or 0.0) - (prior15 or 0.0)) / 0.6)  # 加速度 20%
    if vol_ratio:
        _voln = _clamp((vol_ratio - 1.0) / 1.5) * (1.0 if (chg15 or 0) >= 0 else -1.0)
    else:
        _voln = 0.0
    _posn = (pos - 0.5) * 2.0                                  # 位置 10%
    _contn = _clamp((bull / 6.0 - 0.5) * 2.0)                  # 连续性 10%
    if consec >= 3:
        _contn = max(-1.0, _contn - 0.5)
    momentum = int(round((_speed * 0.4 + _accel * 0.2 + _voln * 0.2
                          + _posn * 0.1 + _contn * 0.1) * 100))
    if momentum >= 60:
        mom_tag = "强势上攻"
    elif momentum >= 30:
        mom_tag = "偏强"
    elif momentum > -30:
        mom_tag = "震荡"
    elif momentum > -60:
        mom_tag = "偏弱"
    else:
        mom_tag = "加速下跌"
    mom_tip = ""
    _vr = vol_ratio or 0.0
    if pos >= 0.85 and _vr and _vr <= 0.8:
        mom_tip = "贴着今日高点但量能没跟上，上涨乏力"
    elif (chg30 or 0) > 0 and _accel < -0.3:
        mom_tip = "涨势在减速"
    elif (chg30 or 0) < 0 and _vr >= 1.5 and _accel > 0.3:
        mom_tip = "放量下跌且在加速"
    elif (chg30 or 0) < 0 and _vr >= 2.0:
        mom_tip = "放量下跌（量能 %.1f 倍）" % _vr

    to_stop = ((stop / price - 1) * 100) if stop else None
    to_target = ((target / price - 1) * 100) if target else None
    return {
        "code": code, "name": name, "date": today,
        "time": last["时间"].strftime("%H:%M"),
        "price": price, "open": open_, "high": high, "low": low,
        "prev_close": prev_close, "chg_pct": chg,
        "vwap": vwap, "vwap_dev": (price / vwap - 1) * 100 if vwap else 0.0,
        "range_pos": pos, "orb_high": orb_high, "orb_low": orb_low,
        "orb_state": orb_state,
        "vol_recent": vol_recent, "vol_same": vol_same, "vol_ratio": vol_ratio,
        "ma20": ma20, "bull6": bull, "bars_today": len(t), "bars_total": len(df),
        "stop": stop, "target": target, "to_stop": to_stop, "to_target": to_target,
        "score": score, "verdict": verdict_of(score),
        "chg15": chg15, "consec_down": consec, "decline": decline,
        "chg30": chg30, "momentum": momentum, "mom_tag": mom_tag, "mom_tip": mom_tip,
    }


def format_lines(a):
    """给面板/终端用的短行"""
    if not a:
        return ["无数据"]
    out = []
    chg = "%+.2f%%" % a["chg_pct"] if a["chg_pct"] is not None else "无昨收"
    out.append("%s %s" % (a["code"], a["name"] or ""))
    tshow = a["time"]
    try:
        if a["date"] != dt.date.today():
            tshow = "%s %s" % (a["date"].strftime("%m-%d"), a["time"])
    except Exception:
        pass
    out.append("%s 现价 %.3f  %s" % (tshow, a["price"], chg))
    out.append("均价 %.3f（%+.2f%%）" % (a["vwap"], a["vwap_dev"]))
    out.append("开盘30分钟 %.3f~%.3f  %s" % (a["orb_low"], a["orb_high"], a["orb_state"]))
    if a["vol_ratio"]:
        out.append("量能 %.2f 倍（近30分钟/昨日同时段）" % a["vol_ratio"])
    else:
        out.append("量能 无昨日可比数据")
    if a["ma20"]:
        out.append("5分钟MA20 %.3f（价在%s）" % (a["ma20"], "上" if a["price"] >= a["ma20"] else "下"))
    out.append("今日区间位置 %d%%  5分钟阳线 %d/6" % (int(round(a["range_pos"] * 100)), a["bull6"]))
    out.append("结论 %s（%+.1f）   势能 %+d %s" % (
        a["verdict"], a["score"], a.get("momentum") or 0, a.get("mom_tag") or ""))
    if a.get("decline"):
        out.append("下降力度 " + a["decline"])
    if a.get("mom_tip"):
        out.append("势能提示 " + a["mom_tip"])
    _tail = []
    if a["stop"]:
        _tail.append("止损 %.3f(%+.2f%%)" % (a["stop"], a["to_stop"]))
    if a["target"]:
        _tail.append("目标 %.3f(%+.2f%%)" % (a["target"], a["to_target"]))
    if _tail:
        out.append("   ".join(_tail))
    return out


def load_state():
    try:
        with open(_state_file(), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_state(state):
    try:
        p = _state_file()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = f"{p}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)
    except Exception:
        pass


def check_alerts(a, state):
    """返回本次新触发的提醒；同一天同一条件只触发一次"""
    out = []
    if not a:
        return out
    day = str(a["date"])

    def once(key):
        k = "%s|%s|%s" % (a["code"], day, key)
        if state.get(k):
            return False
        state[k] = True
        return True

    p = a["price"]
    if a["stop"] and p <= a["stop"] and once("below_stop"):
        out.append("现价 %.3f 已跌破止损 %.3f（按你的规则：收盘跌破才算，盘中先提醒）" % (p, a["stop"]))
    if a["target"] and p >= a["target"] and once("above_target"):
        out.append("现价 %.3f 已到目标价 %.3f，可挂卖单" % (p, a["target"]))
    if a["vwap"] and p < a["vwap"] and once("below_vwap"):
        out.append("现价 %.3f 跌破分时均价 %.3f（分时转弱）" % (p, a["vwap"]))
    if p > a["orb_high"] and once("break_orb_high"):
        out.append("现价 %.3f 突破开盘30分钟高点 %.3f" % (p, a["orb_high"]))
    if p < a["orb_low"] and once("break_orb_low"):
        out.append("现价 %.3f 跌破开盘30分钟低点 %.3f" % (p, a["orb_low"]))
    if a["vol_ratio"] and a["vol_ratio"] >= 1.5 and p < a["vwap"] and once("vol_spike_down"):
        out.append("最近30分钟放量 %.1f 倍且价在均价下（放量下跌）" % a["vol_ratio"])
    pc = a.get("prev_close")
    if pc:
        drop = (pc - p) / pc * 100.0
        if drop >= 1.0:
            k = int(drop // 1)
            newest = None
            for _j in range(1, k + 1):
                if once("drop_%d" % _j):
                    newest = _j
            if newest:
                tip = a.get("decline") or ""
                out.append("现价 %.3f 较昨收 %.3f 跌 %.2f%%（第 %d 档 1%%）%s" % (
                    p, pc, drop, newest, ("；" + tip) if tip else ""))
        elif drop <= -1.0:
            k = int((-drop) // 1)
            newest = None
            for _j in range(1, k + 1):
                if once("rise_%d" % _j):
                    newest = _j
            if newest:
                mom = a.get("mom_tag") or ""
                tip = a.get("mom_tip") or ""
                extra = "；势能 " + mom if mom else ""
                if tip:
                    extra += "（" + tip + "）"
                out.append("现价 %.3f 较昨收 %.3f 涨 %.2f%%（第 %d 档 1%%）%s" % (
                    p, pc, -drop, newest, extra))
    return out


def push_alerts(a, fired):
    """把结论 + 触发的提醒推微信"""
    from core import notifier
    title = "盯盘 %s %s %s" % (a["code"], a["time"], a["verdict"])
    body = []
    for line in format_lines(a):
        body.append(line + "<br>")
    body.append("<br><b>触发</b><br>")
    for f in fired:
        body.append("· " + f + "<br>")
    ok, msg = notifier.send_pushplus_html("".join(body), title=title)
    return ok, msg


def append_log(text):
    try:
        p = _log_file()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), text))
    except Exception:
        pass


def loop(codes, levels=None, interval=POLL, out=print, should_stop=None,
         push=True, days=KEEP_DAYS, on_data=None):
    """循环跟踪。levels = {code: {stop, target, name}}；on_data(a, df) 每轮回调一次

    交易时段（9:25-11:35 / 12:55-15:05）：按 interval 轮询，命中条件推微信，同条件当天只推一次
    非交易时段：照常抓取并显示（昨天整天 + 今天已有的），不推送，轮询放慢到 3 分钟
    """
    levels = levels or {}
    state = load_state()
    if isinstance(codes, str):
        codes = [codes]
    while True:
        if should_stop is not None and should_stop():
            out("[信息跟踪] 已停止")
            return
        now = dt.datetime.now()
        live = in_session(now)
        for code in codes:
            lv = levels.get(code) or {}
            try:
                df = refresh(code, days)
                a = analyze(code, df, lv.get("stop"), lv.get("target"), lv.get("name", ""))
                for line in format_lines(a):
                    out("  " + line)
                if on_data is not None:
                    try:
                        on_data(a, df)
                    except Exception:
                        pass
                if not live:
                    out("  （非交易时段：显示最近窗口，不推送）")
                    continue
                snapshot = dict(state)
                fired = check_alerts(a, state)
                if fired:
                    for f in fired:
                        out("  >> " + f)
                    append_log("%s %s" % (code, " | ".join(fired)))
                    if push:
                        ok, msg = push_alerts(a, fired)
                        out("  [推送] %s %s" % ("成功" if ok else "失败", msg))
                        if ok:
                            save_state(state)
                        else:
                            # 推送失败时回滚本次标记，确保下一轮可重推不漏报
                            state.clear()
                            state.update(snapshot)
            except Exception as e:
                out("  [信息跟踪] %s 出错: %s" % (code, e))
            if should_stop is not None and should_stop():
                out("[信息跟踪] 已停止")
                return
        wait_s = interval if live else max(interval, 180)
        end_t = time.monotonic() + wait_s
        while time.monotonic() < end_t:
            if should_stop is not None and should_stop():
                out("[信息跟踪] 已停止")
                return
            time.sleep(min(1.0, max(0.05, end_t - time.monotonic())))
