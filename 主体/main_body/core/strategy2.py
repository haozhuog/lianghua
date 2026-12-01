"""
策略2 - 均线乖离率反转  v2.0

进池（全部满足才推，否则今日无信号）：
  乖离率 = (MA5 - MA20) / MA20 × 100% < 0
  250 日分位 ≤ 5%，且乖离率收敛（今日比昨日恶化不超过 SHRINK_TOL 个百分点）
  MA20 在现价上方、ATR 有效，总资产满仓够 1 手
买前卖点计划（买入后由持仓跟踪按实际成交价锁定）：
  止损 = 买入价 - 1.0 × ATR，距离夹在 3%~6% 之间（窄止损，先活下来）
  保本 = 收盘 ≥ 买入价 + 0.6 ATR 后，止损上移到 买入价 + 双边佣金/份数
  止盈 = min(MA20, 买入价 + 2 × ATR, 买入价 × 1.08)，即最多赚 8%
  时间止损 = 最长持有 10 个交易日；次日开盘 ≥ 目标价 放弃买入
赔率 = 扣费后满仓盈利金额 / 扣费后满仓亏损金额（≥ MIN_ODDS = 0.8 才通过「赔率够」门控）
回测 2011-2026（92 只，碰 MA20 卖）：逐笔胜率约 58%，盈亏比约 1.26
⚠ 该回测是"旧目标 MA20 + 未修复复权"口径跑的，改了止损/目标后必须重跑才能引用
"""
import math

import pandas as pd

from config import settings as cfg
from core import analyzer as base

GATE_ENABLED = True
GATE_PCT = 5            # 乖离率分位上限
SHRINK_TOL = 0.5        # 收敛容差（百分点）：今日乖离比昨日恶化 ≤ 此值即算收敛；设 0 = 严格比昨天收窄
STOP_ATR = 1.0          # 止损 = 买入价 - STOP_ATR × ATR（乖离反转用窄止损）
STOP_MIN_PCT = 3.0      # 止损距离下限（%）：低波动票别被日常噪音扫掉
STOP_MAX_PCT = 6.0      # 止损距离上限（%）：单笔亏损硬上限
TARGET_ATR = 2.0        # 目标上限之一：现价 + TARGET_ATR × ATR
TARGET_MAX_PCT = 8.0    # 目标硬上限（%）：再高就属于赌反弹，不做
BE_ATR = 0.6            # 浮盈达到 BE_ATR × ATR 后保本
TIME_STOP_DAYS = 10     # 最长持有交易日
FEE_RATE = 0.0001       # 佣金万1
MIN_FEE = 5.0           # 单边最低 5 元（不免五）

# 货币/现金类 ETF 一律不进策略池。放在这里做唯一口径：
# 分析面板、策略2 独立入口、tools/forward_log 都引用它，别再各写一份。
EXCLUDE_CODES = {"511010", "511660", "511880", "511990", "511260"}
TICK = 0.001
# E-50：最小赔率门槛。目标只有 MA20 上方一点点时（如 +0.5%），
# 扣完双边万1、最低 5 元的佣金后 win≈0、odds→0，旧实现照样出「推荐」。
# 0.8 对应「赚 1 块最多冒 1.25 块风险」，与回测里 58% 胜率下的盈亏比要求匹配。
# E-53：策略2 的赔率口径（1×ATR 止损并 3~6% 夹取 / min(MA20, 2×ATR, +8%) 目标，扣双边佣金）
ODDS_BASIS = "s2_atr_clamped_net"

MIN_ODDS = 0.8
MIN_TARGET_PCT = 1.5    # 目标涨幅下限（%）：低于此视为「没有空间」

GATE_NAMES = ["乖离率<0", f"分位≤{GATE_PCT}%", f"乖离收敛≥-{SHRINK_TOL}", "MA20在上方",
              "赔率够", "满仓够1手"]


def fee(amount):
    return max(amount * FEE_RATE, MIN_FEE) if amount > 0 else 0.0


def get_capital():
    """回测资金（面板左列滚轮调整，写在 settings.CAPITAL）"""
    return float(getattr(cfg, "CAPITAL", 3000))


def breakeven_price(price, shares, fee_fn=None):
    """扣双边佣金后的保本价（向上取到最小报价单位）"""
    fee_fn = fee_fn or fee
    if shares <= 0 or price <= 0:
        return round(price, 3)
    amt = price * shares
    return math.ceil((price + (fee_fn(amt) + fee_fn(amt)) / shares) / TICK - 1e-9) * TICK


def plan_levels(price, atr, ma20, stop_atr=None, be_atr=None):
    """止损/目标/保本触发价。make_plan 与回测共用，保证同一根 K 线完全一致。

    stop_atr / be_atr 传 None 时用本模块常量；回测扫描参数时才显式覆盖。
    """
    if not (price > 0 and atr > 0 and ma20 > price):
        return None
    stop_atr = STOP_ATR if stop_atr is None else float(stop_atr)
    be_atr = BE_ATR if be_atr is None else float(be_atr)
    stop_dist = min(max(stop_atr * atr, price * STOP_MIN_PCT / 100.0),
                    price * STOP_MAX_PCT / 100.0)
    stop = round(price - stop_dist, 3)
    target = round(min(ma20, price + TARGET_ATR * atr,
                       price * (1 + TARGET_MAX_PCT / 100.0)), 3)
    if target <= price or target <= round(price, 3):
        return None
    if (target - price) / price * 100.0 < MIN_TARGET_PCT - 1e-9:
        return None
    return {
        "stop": stop, "target": target, "stop_dist": stop_dist,
        "be_trigger": round(price + be_atr * atr, 3),
    }


def make_plan(price, atr, ma20, capital=None):
    """按 price 买入、总资产满仓的卖点计划；MA20 不在上方或 ATR 无效返回 None"""
    if capital is None:
        capital = get_capital()
    levels = plan_levels(price, atr, ma20)
    if levels is None:
        return None
    sh = int(capital // (price * 100)) * 100
    while sh >= 100 and (price * sh + fee(price * sh)) > capital + 1e-9:
        sh -= 100
    if sh < 100:
        return {"shares": 0}
    stop = levels["stop"]
    target = levels["target"]
    amt = price * sh
    bf = fee(amt)
    win = (target - price) * sh - bf - fee(target * sh)
    loss = (price - stop) * sh + bf + fee(stop * sh)
    odds = win / loss if loss > 0 else 0.0
    return {
        "shares": sh, "amount": amt, "entry": round(price, 3),
        "stop": stop, "target": target,
        "stop_pct": (price - stop) / price * 100, "target_pct": (target - price) / price * 100,
        "win": win, "loss": loss, "odds": odds,
        "ok_odds": bool(odds >= MIN_ODDS),
        "be_trigger": levels["be_trigger"],
        "be_price": round(breakeven_price(price, sh), 3),
        "abandon_open": target, "time_stop_days": TIME_STOP_DAYS,
    }


def plan_text(p):
    return (f"计划(按今收{p['entry']:.3f})：满仓{p['shares']}份≈{p['amount']:.0f}元"
            f"｜止损{p['stop']:.3f}(-{p['stop_pct']:.1f}%)"
            f"｜目标MA20 {p['target']:.3f}(+{p['target_pct']:.1f}%)"
            f"｜扣费 盈+{p['win']:.0f}/亏-{p['loss']:.0f} 赔率{p['odds']:.2f}"
            f"｜收盘≥{p['be_trigger']:.3f}后止损提至{p['be_price']:.3f}"
            f"｜次日开盘≥{p['abandon_open']:.3f}放弃"
            f"｜最长持有{p['time_stop_days']}个交易日")


def add_indicators(df):
    """复用策略1的指标 + 乖离率"""
    df = base.add_indicators(df)
    df["乖离率"] = (df["MA5"] - df["MA20"]) / df["MA20"] * 100
    return df


def calc_deviation_percentile(df, window=250):
    """当前乖离率在 window 天内的分位（0-100，越小越极端）"""
    if len(df) < 30:
        return None
    recent = df["乖离率"].tail(min(window, len(df))).dropna()
    current = df["乖离率"].iloc[-1]
    if recent.empty or pd.isna(current):
        return None
    return (recent < current).mean() * 100


def check_hammer_or_cross(row):
    """保留给其它模块调用；回测显示为反向信号，不再参与评分"""
    body = abs(row["收盘"] - row["开盘"])
    lower = min(row["开盘"], row["收盘"]) - row["最低"]
    return body < 0.001 or (body > 0 and lower / body > 1)


def check_market_ok(df300):
    """大盘不暴跌：510300 收盘 >= MA20 × 0.95（仅显示风险等级）"""
    if df300 is None or len(df300) < 60:
        return False
    row = df300.iloc[-1]
    if pd.isna(row["MA20"]) or row["MA20"] <= 0:
        return False
    return row["收盘"] >= row["MA20"] * 0.95


def build_stats(results, capital):
    """门控统计（E-67：原来放模块级 LAST_STATS，多线程读到半份数据）"""
    return {
        "capital": capital, "total": len(results),
        "passed": sum(r["passed"] for r in results),
        "conds": {k: sum(r["gate"][k] for r in results) for k in GATE_NAMES},
    }


def format_stats(st=None):
    s = st
    if not s:
        return ""
    lines = [f"总资产 {s['capital']:.0f} 元（满仓一只）",
             f"进池条件：分析 {s['total']} 只，全部满足 {s['passed']} 只"]
    lines += [f"  {k}: {v} 只" for k, v in s["conds"].items()]
    lines.append("参考：回测逐笔胜率约 58%、盈亏比约 1.26（计划赔率是理想情况，不等于胜率）")
    return "\n".join(lines)


def analyze_all(data_dict, gate=None):
    """返回 (结果, 市场情绪, 市场评分)；gate=False 返回全部（调试用）"""
    if gate is None:
        gate = GATE_ENABLED
    if not data_dict:
        return [], 50, 50

    market_senti = base.calc_market_sentiment(data_dict)
    market_score, df300 = 50, None
    if "510300" in data_dict and len(data_dict["510300"]) >= 100:
        df300 = base.add_indicators(data_dict["510300"])
        market_score = base.calc_tech_score(df300.iloc[-1], df300)
    market_ok = check_market_ok(df300)
    capital = get_capital()

    results = []
    for code, df in data_dict.items():
        if len(df) < 260:
            continue
        d = add_indicators(df)
        row = d.iloc[-1]
        dev_now, dev_prev = d["乖离率"].iloc[-1], d["乖离率"].iloc[-2]
        if pd.isna(dev_now) or pd.isna(dev_prev):
            continue
        pct = calc_deviation_percentile(d, 250)
        if pct is None:
            continue

        close = float(row["收盘"])
        raw = close
        if "原始收盘" in d.columns and pd.notna(row.get("原始收盘")) and row["原始收盘"] > 0:
            raw = float(row["原始收盘"])
        # 后复权是「原始价 + 累计分红」的加法口径：
        #   ATR 只由价差决定 → 复权不改变 ATR；MA 是均值 → 减去同一常量即可
        offset = close - raw
        atr = float(row["ATR"]) if pd.notna(row["ATR"]) else 0.0
        ma20 = (float(row["MA20"]) - offset) if pd.notna(row["MA20"]) else 0.0
        plan = make_plan(raw, atr, ma20, capital)
        ok_plan = plan is not None and plan["shares"] >= 100
        ok_odds = bool(plan is not None and plan.get("ok_odds"))

        g = dict(zip(GATE_NAMES, [bool(dev_now < 0), bool(pct <= GATE_PCT),
                                  bool(dev_now - dev_prev > -SHRINK_TOL),
                                  plan is not None, ok_odds, ok_plan]))
        passed = all(g.values())
        odds = plan["odds"] if ok_plan else 0.0

        shrink = dev_now - dev_prev
        score = (max(0.0, 100 - pct * 10) * 0.4 + max(0.0, min(100.0, (shrink + SHRINK_TOL) * 200)) * 0.2
                 + min(100.0, max(0.0, odds) * 50) * 0.4)
        level = "★★★" if odds >= 1.5 else ("★★" if odds >= 1 else "★")
        risk = "低" if market_ok and odds >= 1 else ("中" if market_ok or odds >= 1 else "高")

        info = plan_text(plan) if ok_plan else ""
        results.append({
            "code": code, "score": score, "satisfied": sum(g.values()),
            "level": level, "pos": 100, "price": raw,
            # E-51：显式声明价格口径，report 不再用「谁更接近」猜复权方式
            "price_basis": "raw",
            "passed": passed, "gate": g,
            # E-53：赔率口径随结果一起给出，展示层据此标注，混合排序不再误导
            "odds_s2": odds, "odds_net": odds, "odds_basis": ODDS_BASIS,
            "plan": plan if ok_plan else None,
            "levels": {
                "stop_loss": plan["stop"] if ok_plan else 0.0,
                "target": plan["target"] if ok_plan else 0.0,
                "odds": odds,
                "odds_basis": ODDS_BASIS,
                "risk_level": risk,
            },
            "extra_info": f"{info}｜乖离{dev_now:.2f}% 分位{pct:.0f}% 收缩{shrink:+.2f}%".lstrip("｜"),
        })

    if gate:
        results = [r for r in results if r["passed"]]
    results.sort(key=lambda r: (r["passed"], r["odds_s2"]), reverse=True)
    # stats 随返回值携带（调用方需要时用 last_stats(...)，不再读模块全局）
    return results, market_senti, market_score


def last_stats(results=None, capital=None):
    """按给定结果重新算统计；results=None 时返回空统计（兼容旧调用方）"""
    return build_stats(results or [], capital if capital is not None else get_capital())
