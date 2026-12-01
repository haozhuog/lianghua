#!/usr/bin/env python3
# 用法: python tools/配对扫描.py   （只读 data/ETF，输出 data/cache/pair_fix.csv）
"""配对初筛：修正对齐bug + 同族约束 + 比值无强趋势。只读 CSV。"""
import glob
import os
import sys
import time

import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = os.path.join(BASE, "data", "ETF")
COST, WIN, Z_IN, Z_OUT, Z_DIE, CAP_MULT = 0.0033, 120, 2.0, 0.5, 4.0, 2
MIN_DAYS = 1000
CORR_MIN, CORR_MAX = 0.45, 0.95     # 「镜像」而不是「巧合」
DRIFT_MAX = 4.00                    # 安全阀：只挡极端离群（现役两对实测 3.28/2.55，说明本策略靠滚动窗口局部回归，不要求全样本平稳）

# 同族分组：只有同族才谈得上「互为镜像」
GROUP = [
    ("成长科技", ["科创创业50", "科创50", "创业板50", "创业板", "芯片", "半导体",
                  "科创创业", "消费电子", "电池", "光伏", "稀有金属"]),
    ("宽基", ["沪深300", "上证50", "中证500", "中证1000", "中证800", "上证指数", "价值"]),
    ("红利金融", ["红利低波", "中证红利", "红利", "银行", "香港证券", "证券"]),
    ("美股", ["纳指", "纳斯达克", "标普500"]),
    ("日本", ["日经225", "日经"]),
    ("港股", ["恒生科技", "港股科技", "中概互联", "恒生医疗", "港股创新药", "港股通", "恒生"]),
    ("医药", ["生物医药", "创新药", "医疗", "医药"]),
    ("消费", ["消费50", "消费", "酒", "养殖"]),
    ("资源", ["黄金", "有色", "煤炭", "能源化工"]),
    ("军工", ["军工"]),
    ("公用", ["电力"]),
]

KEYWORDS = list(dict.fromkeys(k for _, ks in GROUP for k in ks))
_MATCH_KEYWORDS = sorted(KEYWORDS, key=len, reverse=True)


def kw(nm):
    for k in _MATCH_KEYWORDS:
        if k in nm:
            return k
    return nm


def grp(nm):
    for g, ks in GROUP:
        for k in sorted(ks, key=len, reverse=True):
            if k in nm:
                return g
    return None


def _load_close_universe(data_dir):
    names, closes, close_meta = {}, {}, {}
    for p in sorted(glob.glob(os.path.join(data_dir, "*.csv"))):
        base = os.path.basename(p)[:-4]
        code, _, nm = base.partition("_")
        try:
            df = pd.read_csv(p, encoding="utf-8-sig", usecols=["日期", "收盘", "成交量"])
        except Exception:
            continue
        df["日期"] = pd.to_datetime(df["日期"], errors="coerce")
        df = df.dropna(subset=["日期", "收盘"]).drop_duplicates("日期").set_index("日期").sort_index()
        if len(df) < MIN_DAYS:
            continue
        key = (df.index[-1], os.path.getmtime(p))
        if code in close_meta and key <= close_meta[code]:
            continue
        close_meta[code] = key
        names[code] = nm or code
        closes[code] = df["收盘"].astype(float)
        closes[code + "_v"] = df["成交量"].astype(float) * df["收盘"].astype(float)
    return names, closes


def evaluate(a_s, b_s):
    """因果样本内定参 + 样本外评估，消除全样本相关性/半衰期/漂移率前视偏差。"""
    idx = a_s.index.intersection(b_s.index)
    a, b = a_s.loc[idx], b_s.loc[idx]
    valid = (a > 0) & (b > 0)
    a, b = a[valid], b[valid]
    if len(a) < WIN + 450:
        return None
    r = np.log(a) - np.log(b)
    mu, sd = r.rolling(WIN).mean(), r.rolling(WIN).std()
    z = ((r - mu) / sd).replace([np.inf, -np.inf], np.nan).dropna()
    if len(z) < 480:
        return None

    # 严格切分样本内（前 60% 估计相关/半衰期/持有上限/漂移）与样本外（后 40% 交易评估）
    split = max(300, int(len(z) * 0.6))
    if len(z) - split < 150:
        return None
    z_is, z_oos = z.iloc[:split], z.iloc[split:]

    a_is, b_is = a.loc[z_is.index], b.loc[z_is.index]
    ret_a = np.log(a_is).diff()
    ret_b = np.log(b_is).diff()
    corr_is = float(ret_a.corr(ret_b))
    if not np.isfinite(corr_is):
        return None

    dev_is = r.loc[z_is.index] - mu.loc[z_is.index]
    gap_days = dev_is.index.to_series().diff().dt.days
    d = dev_is.diff()
    x = dev_is.shift(1)
    mask = d.notna() & x.notna() & (gap_days.fillna(1) <= 30)
    if int(mask.sum()) < 250:
        return None
    beta = float(np.polyfit(x[mask].values, d[mask].values, 1)[0])
    if not np.isfinite(beta) or beta >= 0 or beta <= -1:
        return None
    hl = -np.log(2) / np.log1p(beta)
    if not (2 <= hl <= 30):
        return None
    cap = max(5, int(round(CAP_MULT * hl)))

    # 样本内比值趋势：区间总漂移 ÷ 比值波动
    y = r.loc[z_is.index].values
    tt = np.arange(len(y), dtype=float)
    tt_c = tt - tt.mean()
    slope = float((tt_c * (y - y.mean())).sum() / (tt_c ** 2).sum())
    sd_y = float(y.std())
    drift_total = slope * (len(y) - 1)
    drift_ratio = abs(drift_total) / sd_y if sd_y > 0 else 0.0

    # 样本外交易评估
    a2, b2 = a.loc[z_oos.index], b.loc[z_oos.index]
    zv, av, bv = z_oos.values, a2.values, b2.values
    trades, entry, is_a = [], None, True
    for i in range(1, len(zv)):
        if entry is None:
            if abs(zv[i]) >= Z_IN and abs(zv[i - 1]) < Z_IN:
                is_a, entry = zv[i] < 0, i
            continue
        reason = None
        if abs(zv[i]) <= Z_OUT:
            reason = "回归"
        elif abs(zv[i]) >= Z_DIE:
            reason = "失效"
        elif i - entry > cap:
            reason = "时间"
        if reason:
            pin = av[entry] if is_a else bv[entry]
            pout = av[i] if is_a else bv[i]
            trades.append({"ret": pout / pin - 1 - COST, "reason": reason,
                           "date": z_oos.index[entry], "bars": i - entry})
            entry = None
    if not trades:
        return None
    t = pd.DataFrame(trades)
    if t.ret.isna().any():
        return None
    span = max((z_oos.index[-1] - z_oos.index[0]).days / 365, 1 / 365)
    return {"corr": corr_is, "hl": hl, "n": len(t), "per_yr": len(t) / span,
            "win": float((t.ret > 0).mean()), "avg": float(t.ret.mean()),
            "total": float(t.ret.sum()), "reg": float((t.reason == "回归").mean()),
            "worst": float(t.ret.min()), "drift_ratio": float(drift_ratio),
            "drift": float(drift_total), "sd_y": sd_y, "span": span,
            "first": t.date.min(), "last": t.date.max()}


def main():
    names, closes = _load_close_universe(D)
    close = pd.DataFrame({c: closes[c] for c in closes if not c.endswith("_v")}).sort_index()
    vol = pd.DataFrame({c[:-2]: closes[c] for c in closes if c.endswith("_v")}).sort_index()
    codes = list(close.columns)
    liq = vol.tail(20).mean()
    print(f"池子 {len(codes)} 只（仅含当前在市且历史≥{MIN_DAYS}日标的）；可归族 {sum(1 for c in codes if grp(names[c]))} 只", flush=True)

    if len(sys.argv) > 1 and sys.argv[1] == "--check":
        for ca, cb in [("516350", "588000"), ("159780", "159971"),
                       ("159611", "513100"), ("513100", "515180")]:
            if ca not in close.columns or cb not in close.columns:
                print(f"{ca}x{cb} 缺少样本")
                continue
            s = evaluate(close[ca].dropna(), close[cb].dropna())
            g = f"{grp(names[ca])}/{grp(names[cb])}"
            if s is None:
                print(f"{ca}x{cb} [{g}] 不合格")
            else:
                print(f"{ca}x{cb} [{g}] n={s['n']} 胜{s['win']*100:3.0f}% 每笔{s['avg']*100:+5.2f}% "
                      f"累计{s['total']*100:+5.0f}% 半衰{s['hl']:4.1f} 回归{s['reg']*100:3.0f}% "
                      f"漂移比{s['drift_ratio']:.2f} 总漂移{s['drift']:+.3f} 最差{s['worst']*100:+5.1f}%")
        raise SystemExit(0)

    rows = []
    n_sim, t0 = 0, time.time()
    for i in range(len(codes)):
        a = codes[i]
        ga = grp(names[a])
        if ga is None:
            continue
        for j in range(i + 1, len(codes)):
            b = codes[j]
            if grp(names[b]) != ga:
                continue
            if kw(names[a]) == kw(names[b]):
                continue
            if min(liq.get(a, 0) or 0, liq.get(b, 0) or 0) < 5e7:
                continue
            s = evaluate(close[a].dropna(), close[b].dropna())
            if not s or s["corr"] < CORR_MIN or s["corr"] > CORR_MAX:
                continue
            n_sim += 1
            if n_sim % 200 == 0:
                print(f"  已评估 {n_sim}，命中 {len(rows)}，{time.time()-t0:.0f}s", flush=True)
            if s["n"] < 6 or s["avg"] <= 0 or s["drift_ratio"] > DRIFT_MAX:
                continue
            c = s.pop("corr")
            rows.append({"a": a, "b": b, "na": names[a], "nb": names[b], "grp": ga,
                         "fam": f"{kw(names[a])}|{kw(names[b])}", "corr": float(c),
                         "liq": float(min(liq.get(a, 0) or 0, liq.get(b, 0) or 0)), **s})

    df = pd.DataFrame(rows)
    print(f"\n同族配对评估 {n_sim} 对；样本外通过（同族/非双胞胎/样本内相关{CORR_MIN}~{CORR_MAX}/"
          f"日均额≥5000万/半衰2~30/≥6笔/每笔为正/漂移比≤{DRIFT_MAX}/无NaN）：{len(df)} 对", flush=True)
    OUT = os.path.join(BASE, "data", "cache", "pair_fix.csv")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    df.to_csv(OUT, index=False)
    print(f"已存 {OUT}（耗时 {time.time()-t0:.0f}s）", flush=True)


if __name__ == "__main__":
    main()
