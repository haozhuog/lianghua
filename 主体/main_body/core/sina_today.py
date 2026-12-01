"""
新浪行情快照补当天一行（main 目标日 = 今天、新浪日线还没出时用）
- 一次请求 hq.sinajs.cn 拿全部 ETF，返回自带日期和时间
- 只补：本地最后一天 < 目标日；行情日期 = 目标日且时间 ≥ 15:00；昨收 = 本地最后一行原始收盘
- 直接追加到 data/ETF/ 各自的 csv，「来源」列标「新浪快照」
- 之后 main 抓到新浪日线会整份覆盖，快照行自然被正式数据替换
单独运行：python core/sina_today.py
"""
import datetime as dt
import os
import re
import sys
import time
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pandas as pd
import requests

from core import data_processor as dp

URL = "https://hq.sinajs.cn/list="
HEADERS = {"Referer": "https://finance.sina.com.cn/", "User-Agent": "Mozilla/5.0"}
TAG = "新浪快照"
TOL = 0.002            # 昨收与本地原始收盘允许的相对误差
TRIES, WAIT = 3, 5


def _sym(code):
    return ("sh" if code.startswith(("5", "6", "9")) else "sz") + code


def fetch_quotes(codes):
    """返回 {代码: 字段列表}；请求失败的部分缺失"""
    out, syms = {}, [_sym(c) for c in codes]
    for i in range(0, len(syms), 150):
        part = syms[i:i + 150]
        for k in range(TRIES):
            try:
                r = requests.get(URL + ",".join(part), headers=HEADERS, timeout=20)
                r.raise_for_status()
                r.encoding = "gbk"
                for m in re.finditer(r'hq_str_(\w+)="([^"]*)"', r.text):
                    f = m.group(2).split(",")
                    if len(f) >= 32:
                        out[m.group(1)[2:]] = f
                break
            except Exception:
                if k < TRIES - 1:
                    time.sleep(WAIT * (k + 1))
    return out


def _row(f, day, df):
    """校验行情并生成新行；不合格返回 (None, 原因)"""
    if f is None:
        return None, "行情里没有"
    if df is None or df.empty:
        return None, "本地数据为空"
    if f[30] != day:
        return None, f"日期不对：行情是 {f[30]}"
    if f[31] < "15:00:00":
        return None, f"还没收盘：{f[31]}"
    try:
        o, pc, c, h, l, vol = (float(f[i]) for i in (1, 2, 3, 4, 5, 8))
    except ValueError:
        return None, "字段无法解析"
    if min(o, pc, c, h, l) <= 0 or vol <= 0:
        return None, "停牌或无成交"
    last = df.iloc[-1]
    close_last = float(last["收盘"])
    is_hfq = "复权" in df.columns and str(last.get("复权")) == "hfq"
    rc = None
    if "原始收盘" in df.columns:
        raw_val = last.get("原始收盘")
        try:
            raw_f = float(raw_val) if pd.notna(raw_val) else 0.0
            rc = raw_f if raw_f > 0 else None
        except (TypeError, ValueError):
            rc = None
    if rc is None:
        if is_hfq:
            # 后复权文件缺 原始收盘 就算不出 offset，硬写会把今天的裸价当成 hfq 价，
            # 污染整条复权链（下次 append 会拿错昨收）。宁可今天不补。
            return None, "后复权文件缺 原始收盘，无法还原今日裸价"
        rc = close_last
    if abs(pc / rc - 1) > TOL:
        return None, f"昨收对不上：昨收 {pc} ≠ 本地 {str(last['日期'])[:10]} 原始收盘 {rc}"
    # 本地库是「加法后复权」：hfq = 原始价 + 累计分红(u)。
    # 所以当天三价必须用**加法偏移**（与新抓数据 apply_adjustment 的 hfq 分支一致），
    # 不能乘系数——乘法会把高分红 ETF 的日内振幅/ATR 按分红比例放大（Q-02，2026-11-24 修）。
    if is_hfq:
        offset = close_last - rc
        new = {"日期": day, "开盘": round(o + offset, 6), "最高": round(h + offset, 6),
               "最低": round(l + offset, 6), "收盘": round(c + offset, 6), "成交量": int(vol)}
        if "原始收盘" in df.columns:
            new["原始收盘"] = c
    else:
        # 无复权（复权列为 none 或缺列）时直接存原始价
        new = {"日期": day, "开盘": round(o, 6), "最高": round(h, 6),
               "最低": round(l, 6), "收盘": round(c, 6), "成交量": int(vol)}
        if "原始收盘" in df.columns:
            new["原始收盘"] = c

    # 自检：加法偏移后，P&L 不应失真 —— 只看「相对昨收的价差」是否与原始口径一致。
    # 注意：加法复权下涨跌幅百分比本身会被分母(hfq 价)稀释，P&L 是守恒的。
    if close_last > 0:
        diff_hfq = new["收盘"] - close_last
        diff_raw = c - pc
        if abs(diff_hfq - diff_raw) > max(TOL * max(close_last, 1e-6), 1e-9):
            return None, "偏移后价差异常"
    for col in ("清洗", "复权"):
        if col in df.columns:
            new[col] = last[col]
    new["来源"] = TAG
    return new, ""


def append_today(target=None):
    """返回 ({"added": [...], "skip": {代码: 原因}}, 说明)"""
    day = (target or dt.date.today()).isoformat()
    d = dp.cfg.ETF_DATA_DIR
    res = {"added": [], "skip": {}}
    latest = {}
    for fn in sorted(os.listdir(d) if os.path.isdir(d) else []):
        if not fn.endswith(".csv"):
            continue
        p = os.path.join(d, fn)
        try:
            df = pd.read_csv(p, encoding="utf-8-sig")
        except Exception:
            continue
        if df.empty or "日期" not in df.columns:
            continue
        d_str = df["日期"].astype(str).str[:10]
        if not d_str.is_monotonic_increasing:
            df = df.assign(_d=d_str).sort_values("_d").drop(columns=["_d"]).reset_index(drop=True)
            d_str = df["日期"].astype(str).str[:10]
        last_day = str(d_str.iloc[-1])
        code = fn[:-4].split("_")[0]
        mtime = os.path.getmtime(p)
        prev = latest.get(code)
        if prev is None or (last_day, mtime) > (prev[0], prev[1]):
            latest[code] = (last_day, mtime, p, df)
    need = {code: (p, df) for code, (last_day, _mt, p, df) in latest.items() if last_day < day}
    if not need:
        return res, f"快照补当天 {day}：本地都已有，不用补"
    q = fetch_quotes(sorted(need))
    if not q:
        return res, f"快照补当天 {day}：新浪行情请求失败，数据停在上一天"
    for code, (p, df) in sorted(need.items()):
        new, why = _row(q.get(code), day, df)
        if new is None:
            res["skip"][code] = why
            continue
        out = pd.concat([df, pd.DataFrame([new])], ignore_index=True)
        tmp = p + ".tmp"
        out.to_csv(tmp, index=False, encoding="utf-8-sig")
        os.replace(tmp, p)
        res["added"].append(code)
    kinds = Counter(v.split("：")[0] for v in res["skip"].values())
    msg = f"快照补当天 {day}：补上 {len(res['added'])} 只，跳过 {len(res['skip'])} 只"
    if kinds:
        msg += "（" + "，".join(f"{k} {n} 只" for k, n in kinds.most_common()) + "）"
    if kinds.get("昨收对不上", 0) > len(need) / 2:
        msg += "\n  多数昨收对不上：本地缺上一个交易日，先跑一次 main"
    return res, msg


if __name__ == "__main__":
    _, m = append_today()
    print(m)
