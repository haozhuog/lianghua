#!/usr/bin/env python3
# 用法: 启动.bat tools/配对回测.py 配对清单.txt 2022-01-01
"""无未来信息版回测：半衰期与时间上限只在「当日可得的数据」上估，其余口径不变。
用法: python mbt2.py pairs.txt [起始日]
"""
import glob
import os
import sys

import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = os.path.join(BASE, "data", "ETF")
CAPITAL0, FEE_RATE, MIN_FEE = 3000.0, 0.0001, 5.0
Z_WINDOW, Z_IN, Z_OUT, Z_DIE, CAP_MULT = 120, 2.0, 0.5, 4.0, 2
HL_MIN, HL_MAX = 2.0, 30.0

START = pd.Timestamp(sys.argv[2]) if len(sys.argv) > 2 else pd.Timestamp("2022-01-01")
pairs = []
for line in open(sys.argv[1], encoding="utf-8"):
    line = line.strip()
    if not line or line.startswith("#"):
        continue
    p = [x.strip() for x in line.split(",")]
    pairs.append((p[0], p[1], p[2] if len(p) > 2 else f"{p[0]}x{p[1]}"))

need = {c for a, b, _ in pairs for c in (a, b)}
close = {}
close_meta = {}
for path in sorted(glob.glob(os.path.join(D, "*.csv"))):
    code = os.path.basename(path)[:-4].split("_")[0]
    if code not in need:
        continue
    df = pd.read_csv(path, encoding="utf-8-sig", usecols=["日期", "收盘"])
    df["日期"] = pd.to_datetime(df["日期"], errors="coerce")
    s = (df.dropna().drop_duplicates("日期")
         .set_index("日期")["收盘"].astype(float).sort_index())
    if s.empty:
        continue
    key = (s.index[-1], os.path.getmtime(path))
    if code not in close_meta or key > close_meta[code]:
        close_meta[code] = key
        close[code] = s
missing = sorted(need - set(close))
if missing:
    raise FileNotFoundError(f"缺少标的收盘数据: {', '.join(missing)}")
px = pd.DataFrame(close).sort_index()
px_ff = px.ffill()


def hl_at(dev, i):
    """只用 dev[:i+1] 估半衰期；不合格返回 None"""
    sub = dev.iloc[:i + 1]
    d = sub.diff().dropna()
    x = sub.shift(1).dropna()
    common = d.index.intersection(x.index)
    if len(common) < 300:
        return None
    xv, dv = x.loc[common].values, d.loc[common].values
    if not np.isfinite(xv).all() or not np.isfinite(dv).all():
        return None
    v = xv.var()
    if not (v > 0):
        return None
    beta = float(((xv - xv.mean()) * (dv - dv.mean())).sum() / ((xv - xv.mean()) ** 2).sum())
    if not (beta < 0) or beta <= -1:
        return None
    hl = -np.log(2) / np.log1p(beta)
    return hl if HL_MIN <= hl <= HL_MAX else None


info = {}
for ca, cb, tag in pairs:
    idx = close[ca].index.intersection(close[cb].index)
    r = np.log(close[ca].loc[idx]) - np.log(close[cb].loc[idx])
    mu, sd = r.rolling(Z_WINDOW).mean(), r.rolling(Z_WINDOW).std()
    z = ((r - mu) / sd).replace([np.inf, -np.inf], np.nan).dropna()
    dev = (r - mu).loc[z.index]
    info[(ca, cb)] = {"z": z, "dev": dev, "tag": tag, "pos": {d: i for i, d in enumerate(z.index)}}

    # 诊断：全样本半衰期 vs 逐日滚动（仅统计有多少时间窗是可实盘的）
    print(f"  {tag:<20} z长度 {len(z):5d}", flush=True)


def fee(a):
    return max(a * FEE_RATE, MIN_FEE) if a > 0 else 0.0


cash, shares, held, pos = CAPITAL0, 0.0, None, None
trades, curve = [], []
skipped_hl = 0
for dt in sorted(set(px.index)):
    if pos is not None:
        zv = info[pos["pair"]]["z"].get(dt)
        if zv is not None and np.isfinite(zv):
            reason = None
            if abs(zv) <= Z_OUT:
                reason = "回归"
            elif abs(zv) >= Z_DIE:
                reason = "失效"
            elif pos["bars"] >= pos["cap"]:
                reason = "时间"
            if reason:
                p = px_ff.at[dt, held]
                proceeds = p * shares
                sfee = fee(proceeds)
                cash += proceeds - sfee
                pnl = (proceeds - sfee) - pos["cost"]
                trades.append({"in": pos["date"], "out": dt, "bars": pos["bars"],
                               "pair": pos["pair"], "pnl": pnl,
                               "ret": pnl / pos["cost"] if pos["cost"] > 0 else 0.0,
                               "why": reason})
                shares, held, pos = 0.0, None, None
        if pos is not None:
            pos["bars"] += 1

    if pos is None:
        if dt < START:
            curve.append((dt, cash))
            continue
        cands = []
        for ca, cb, tag in pairs:
            inf = info[(ca, cb)]
            zv = inf["z"].get(dt)
            i = inf["pos"].get(dt)
            if zv is None or not np.isfinite(zv) or i is None or i <= 0:
                continue
            zp = inf["z"].iloc[i - 1]
            if not np.isfinite(zp):
                continue
            if abs(zv) >= Z_IN and abs(zp) < Z_IN and abs(zv) < Z_DIE:
                hl = hl_at(inf["dev"], i)
                if hl is None:
                    skipped_hl += 1
                    continue                     # 当日估不出合格半衰期 -> 实盘也不会出手
                cands.append((abs(zv), (ca, cb), ca if zv < 0 else cb, zv,
                              max(5, int(round(CAP_MULT * hl))), hl))
        if cands:
            cands.sort(reverse=True)
            _, pair, buy, zv, cap, hl = cands[0]
            p = px_ff.at[dt, buy]
            if np.isfinite(p) and p > 0:
                lots = int(cash // (p * 100))
                while lots >= 1:
                    sh = lots * 100
                    amt = p * sh
                    if amt + fee(amt) <= cash + 1e-9:
                        break
                    lots -= 1
                if lots >= 1:
                    sh = lots * 100
                    amt = p * sh
                    bfee = fee(amt)
                    cash -= amt + bfee
                    shares, held = sh, buy
                    pos = {"pair": pair, "date": dt, "bars": 0,
                           "cost": amt + bfee, "buy_fee": bfee,
                           "cap": cap, "hl": hl}
    curve.append((dt, cash + shares * (px_ff.at[dt, held] if held else 0.0)))

t = pd.DataFrame(trades)
eq = pd.DataFrame(curve, columns=["d", "eq"]).set_index("d")["eq"]
if t.empty:
    print("无交易")
    sys.exit(0)
eq = eq[eq.index >= START]
yrs = max((eq.index[-1] - eq.index[0]).days / 365, 1e-9)
ann = (eq.iloc[-1] / CAPITAL0) ** (1 / yrs) - 1 if eq.iloc[-1] > 0 else -1.0
dd = (eq / eq.cummax() - 1).min()
calmar = ann / abs(dd) if dd < 0 else float("nan")
prof = float(t.pnl[t.pnl > 0].sum())
top3 = float(t.pnl.nlargest(3).sum())

print(f"\n配对 {len(pairs)} 对　评估区间 {eq.index[0].date()} ~ {eq.index[-1].date()}（{yrs:.1f} 年）"
      f"　因半衰期不合格放弃的机会 {skipped_hl} 次")
print(f"笔数 {len(t)}　每年 {len(t)/yrs:.1f} 笔　胜率 {(t.pnl>0).mean()*100:.0f}%　"
      f"平均/笔 {t.ret.mean()*100:+.2f}%")
if prof > 0:
    print(f"盈利合计 {prof:+.0f} 元，最高 3 笔占 {top3/prof*100:.0f}%")
print("\n--- 每对贡献 ---")
for (ca, cb), g in t.groupby("pair"):
    tg = next(x[2] for x in pairs if x[0] == ca and x[1] == cb)
    print(f"  {tg:<20}{len(g):3d} 笔  合计 {g.pnl.sum():+7.0f} 元  胜 {(g.pnl>0).mean()*100:3.0f}%")
t["y"] = pd.to_datetime(t["out"]).dt.year
print("\n--- 逐年 ---")
for y, g in t.groupby("y"):
    print(f"  {y}  {len(g):2d} 笔  {g.pnl.sum():+8.0f} 元  胜 {(g.pnl>0).mean()*100:3.0f}%")
print(f"期末 {eq.iloc[-1]:.0f} 元（{CAPITAL0:.0f}→{eq.iloc[-1]:.0f}, "
      f"{(eq.iloc[-1]/CAPITAL0-1)*100:+.1f}%）　年化 {ann*100:+.1f}%"
      f"　最大回撤 {dd*100:.1f}%　Calmar {calmar:.2f}")
