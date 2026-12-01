"""
策略分析模块
- 技术指标计算（MA / MACD / RSI / BOLL / ATR）
- 四维度评分（技术面 / 情绪面 / 资金面 / 赔率）
- 风险评分 → 动态止损/目标
- 7条硬条件信号触发
"""
import pandas as pd
import numpy as np
from tqdm import tqdm


# ==================== 技术指标 ====================

def add_indicators(df):
    df = df.copy().sort_values("日期").reset_index(drop=True)

    df["MA5"] = df["收盘"].rolling(5).mean()
    df["MA10"] = df["收盘"].rolling(10).mean()
    df["MA20"] = df["收盘"].rolling(20).mean()
    df["MA60"] = df["收盘"].rolling(60).mean()

    ema12 = df["收盘"].ewm(span=12, adjust=False).mean()
    ema26 = df["收盘"].ewm(span=26, adjust=False).mean()
    df["DIF"] = ema12 - ema26
    df["DEA"] = df["DIF"].ewm(span=9, adjust=False).mean()
    df["MACD"] = (df["DIF"] - df["DEA"]) * 2

    delta = df["收盘"].diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1/14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1/14, adjust=False).mean()
    valid_rsi = avg_gain.notna() & avg_loss.notna()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - 100 / (1 + rs)
    rsi = np.where(valid_rsi & (avg_loss == 0), np.where(avg_gain > 0, 100.0, 50.0), rsi)
    df["RSI"] = pd.Series(rsi, index=df.index)

    df["BOLL_MID"] = df["收盘"].rolling(20).mean()
    boll_std = df["收盘"].rolling(20).std()
    df["BOLL_UP"] = df["BOLL_MID"] + 2 * boll_std
    df["BOLL_DN"] = df["BOLL_MID"] - 2 * boll_std
    boll_span = df["BOLL_UP"] - df["BOLL_DN"]
    df["BOLL_POS"] = np.where(
        boll_span > 0,
        (df["收盘"] - df["BOLL_DN"]) / boll_span.replace(0, np.nan),
        np.where(boll_span.notna(), 0.5, np.nan),
    )

    high_low = df["最高"] - df["最低"]
    high_prev = (df["最高"] - df["收盘"].shift(1)).abs()
    low_prev = (df["最低"] - df["收盘"].shift(1)).abs()
    tr = pd.concat([high_low, high_prev, low_prev], axis=1).max(axis=1)
    df["ATR"] = tr.rolling(14).mean()

    df["VOL_MA5"] = df["成交量"].rolling(5).mean()
    df["VOL_MA20"] = df["成交量"].rolling(20).mean()

    return df


# ==================== 技术面评分 ====================

def _ma_score(ma5, ma10, ma20, ma60):
    """均线排列（满分 40）"""
    if pd.isna(ma60):
        return 0
    if ma5 > ma10 > ma20 > ma60:
        return 40
    if ma5 > ma10 > ma20:
        return 30
    if ma5 > ma20:
        return 20
    return 5


def _macd_near_cross_checks(df):
    """接近金叉时的三条确认（量能/形态/站上MA5），返回 0~3

    E-66：从 calc_tech_score 抽出的纯函数，原逻辑逐行保留（含下影线形态）。
    """
    checks = 0
    vol_ma5 = df["成交量"].iloc[-5:].mean()
    if vol_ma5 > 0 and df["成交量"].iloc[-1] >= vol_ma5 * 0.8:
        checks += 1
    body = abs(df["收盘"].iloc[-1] - df["开盘"].iloc[-1])
    lower = min(df["开盘"].iloc[-1], df["收盘"].iloc[-1]) - df["最低"].iloc[-1]
    if body < 0.001 or (body > 0 and lower / body > 1):
        checks += 1
    if df["收盘"].iloc[-1] >= df["MA5"].iloc[-1]:
        checks += 1
    return checks


def _macd_score_with_df(df):
    """MACD 5 档评分（满分 30），依赖序列"""
    if len(df) < 3:
        return 0
    dif_now, dea_now = df["DIF"].iloc[-1], df["DEA"].iloc[-1]
    macd_now, macd_prev, macd_prev2 = df["MACD"].iloc[-1], df["MACD"].iloc[-2], df["MACD"].iloc[-3]
    if pd.isna(macd_now) or pd.isna(macd_prev) or pd.isna(macd_prev2):
        return 0

    if dif_now > dea_now:
        # 金叉分支
        if macd_now > macd_prev > macd_prev2:
            return 30          # 金叉 + 红柱放大
        if macd_now > 0:
            return 25          # 金叉且红柱
        return 20              # 零轴下金叉

    # 未金叉分支
    dif_prev, dea_prev = df["DIF"].iloc[-2], df["DEA"].iloc[-2]
    if not pd.isna(dif_prev) and not pd.isna(dea_prev) and dif_prev > dea_prev and dif_now < dea_now:
        return 0               # 刚死叉
    diff_now = abs(dif_now - dea_now)
    diff_prev = abs(dif_prev - dea_prev)
    diff_prev2 = abs(df["DIF"].iloc[-3] - df["DEA"].iloc[-3]) if len(df) >= 4 else diff_prev
    if diff_now < diff_prev < diff_prev2:
        # 接近金叉
        return 22 if _macd_near_cross_checks(df) >= 2 else 15
    # 绿柱状态
    change = abs(macd_now - macd_prev) / abs(macd_prev) if macd_prev != 0 else 1
    if macd_now < 0 and macd_now > macd_prev:
        return 12              # 绿柱缩短但没连续两天
    if macd_now < 0 and change < 0.1:
        return 10              # 绿柱持平
    if macd_now < macd_prev:
        return 0               # 绿柱放大
    return 5


def _macd_score_from_row(row):
    """没有 df 时用最后一行的简易判断"""
    dif, dea, macd = row["DIF"], row["DEA"], row["MACD"]
    if pd.isna(macd):
        return 0
    if dif > dea and macd > 0:
        return 25
    if dif > dea:
        return 20
    if macd > 0:
        return 10
    return 0


def _rsi_score(rsi):
    """RSI 区间打分（满分 15）"""
    if pd.isna(rsi):
        return 0
    if 40 <= rsi <= 60:
        return 15
    if 30 <= rsi < 40 or 60 < rsi <= 70:
        return 10
    if 20 <= rsi < 30 or 70 < rsi <= 80:
        return 5
    return 0


def _boll_score(pos):
    """布林带位置打分（满分 15）"""
    if pd.isna(pos):
        return 0
    if 0.3 <= pos <= 0.7:
        return 15
    if 0.2 <= pos < 0.3 or 0.7 < pos <= 0.8:
        return 10
    if 0.1 <= pos < 0.2 or 0.8 < pos <= 0.9:
        return 5
    return 0


def calc_tech_score(row, df=None):
    """技术面评分（满分100）：均线 40 + MACD 30 + RSI 15 + 布林 15

    E-66：原函数 46 行、4 段嵌套，拆成上面的纯函数；分数口径完全不变。
    """
    score = _ma_score(row["MA5"], row["MA10"], row["MA20"], row["MA60"])
    if pd.isna(row["MA60"]):
        return 0            # 均线不足时原实现直接返回 0
    if df is not None and len(df) >= 3:
        score += _macd_score_with_df(df)
    else:
        score += _macd_score_from_row(row)
    score += _rsi_score(row["RSI"])
    score += _boll_score(row["BOLL_POS"])
    return score


def calc_market_sentiment(data_dict):
    up = down = 0
    rets = []
    for _code, df in data_dict.items():
        if len(df) < 2:
            continue
        prev = df["收盘"].iloc[-2]
        curr = df["收盘"].iloc[-1]
        if pd.isna(prev) or pd.isna(curr) or prev <= 0:
            continue
        ret = curr / prev - 1
        rets.append(float(ret))
        if ret > 0:
            up += 1
        elif ret < 0:
            down += 1

    total = up + down
    if total == 0:
        return 50

    ratio = up / max(down, 1)
    if ratio >= 2:
        s1 = 40
    elif ratio >= 1.5:
        s1 = 30
    elif ratio >= 1:
        s1 = 20
    elif ratio >= 0.5:
        s1 = 10
    else:
        s1 = 0

    # 涨跌家数占比（0~30）
    s2 = round((up / total) * 30)

    # 市场平均涨跌幅动量（0~30）
    avg_ret = sum(rets) / len(rets) if rets else 0.0
    if avg_ret >= 0.01:
        s3 = 30
    elif avg_ret >= 0.003:
        s3 = 22
    elif avg_ret >= 0:
        s3 = 15
    elif avg_ret >= -0.005:
        s3 = 8
    else:
        s3 = 0

    return min(100, max(0, int(round(s1 + s2 + s3))))


# ==================== 资金面评分 ====================

def calc_fund_score(row, prev_close):
    if pd.isna(row["VOL_MA20"]):
        return 50

    price_up = row["收盘"] > prev_close if prev_close and prev_close > 0 else True
    vol_active = row["成交量"] > row["VOL_MA20"]

    if price_up and vol_active:
        s1 = 50
    elif price_up:
        s1 = 30
    else:
        s1 = 10

    s2 = 25
    return s1 + s2


# ==================== 基础赔率评分（作为因子的原始分）====================

ODDS_BASIS = "s1_2atr_stop_4atr_target"


def calc_odds_score(df, atr_mult_stop=2.0, atr_mult_target=4.0):
    row = df.iloc[-1]
    atr = row["ATR"]
    if pd.isna(atr) or atr <= 0:
        return 0, 0, 0, 0

    price = row["收盘"]
    stop_loss = price - atr_mult_stop * atr
    target_price = price + atr_mult_target * atr

    high_20 = df["最高"].iloc[-20:].max()
    potential_gain = max(high_20 - price, atr_mult_target * atr)
    potential_loss = atr_mult_stop * atr

    if potential_loss <= 0:
        return 0, 0, 0, 0

    odds = potential_gain / potential_loss

    if odds >= 3:
        s = 100
    elif odds >= 2.5:
        s = 85
    elif odds >= 2:
        s = 70
    elif odds >= 1.5:
        s = 50
    elif odds >= 1:
        s = 30
    else:
        s = 10

    return s, odds, stop_loss, target_price


# ==================== 风险评分（0-100，越高风险越大）====================

def calc_risk_score(row, market_score, satisfied, score):
    """
    综合风险评分：
      市场评分低、信号强度弱、RSI极端、波动大 → 风险高
    """
    risk = 0

    # 市场风险（0-25）
    if market_score < 40:
        risk += 25
    elif market_score < 55:
        risk += 15
    elif market_score < 70:
        risk += 5

    # 信号强度风险（0-25）
    if satisfied <= 4:
        risk += 25
    elif satisfied == 5:
        risk += 15
    elif satisfied == 6:
        risk += 5

    # RSI 极端（0-25）
    rsi = row["RSI"]
    if not pd.isna(rsi):
        if rsi > 75 or rsi < 25:
            risk += 25
        elif rsi > 70 or rsi < 30:
            risk += 15

    # 波动率风险（0-25）
    if not pd.isna(row["ATR"]) and row["收盘"] > 0:
        atr_pct = row["ATR"] / row["收盘"]
        if atr_pct > 0.03:
            risk += 25
        elif atr_pct > 0.02:
            risk += 15
        elif atr_pct > 0.015:
            risk += 5

    return min(risk, 100)


# ==================== 风险调整后的止损/目标 ====================

def calc_risk_adjusted_levels(df, risk_score):
    """
    根据风险评分调整止损和目标
    风险低 → 止损宽，给空间
    风险高 → 止损紧，保护本金
    """
    row = df.iloc[-1]
    atr = row["ATR"]
    if pd.isna(atr) or atr <= 0:
        return None

    price = row["收盘"]

    if risk_score < 40:
        stop_mult = 2.0
        target_mult = 4.0
        risk_level = "低"
    elif risk_score < 70:
        stop_mult = 1.5
        target_mult = 3.0
        risk_level = "中"
    else:
        stop_mult = 1.0
        target_mult = 2.0
        risk_level = "高"

    stop_loss = price - stop_mult * atr
    target = price + target_mult * atr
    odds = (target - price) / (price - stop_loss)

    return {
        "odds_basis": ODDS_BASIS,
        "stop_loss": stop_loss,
        "target": target,
        "odds": odds,
        "risk_level": risk_level,
        "risk_score": risk_score,
        "stop_mult": stop_mult,
        "target_mult": target_mult,
    }


# ==================== 硬条件检查 ====================

def _eval_hist_match(df, top_k=20, min_gap=20, forward_days=10):
    """历史相似状态检验（E-52：统一调用 pattern_match.hist_forward_edge，避免双份实现分叉）"""
    if df is None or len(df) < 60 + forward_days + top_k * 2:
        return False
    from core import pattern_match as pm
    res = pm.hist_forward_edge(df, top_k=top_k, min_gap=min_gap, forward_days=forward_days)
    if res is None:
        return False
    win_rate, avg_ret, _cnt = res
    return bool(win_rate >= 0.5 and avg_ret > 0)


def check_conditions(row, df, market_score, odds, min_score, hist_stats=None):
    cond = {}

    if not pd.isna(row["MA60"]):
        cond["均线多头"] = bool(row["MA5"] > row["MA10"] > row["MA20"] > row["MA60"])
    else:
        cond["均线多头"] = False

    dif, dea, macd = row["DIF"], row["DEA"], row["MACD"]
    cond["MACD金叉"] = bool(dif > dea and macd > 0) if not pd.isna(macd) else False

    if not pd.isna(row["VOL_MA20"]):
        close_up = len(df) >= 2 and df["收盘"].iloc[-1] > df["收盘"].iloc[-2]
        vol_up = row["成交量"] > row["VOL_MA20"]
        cond["量价配合"] = bool(close_up and vol_up)
    else:
        cond["量价配合"] = False

    cond["赔率≥2.5"] = bool(odds >= 2.5)
    cond["评分≥75"] = bool(min_score >= 75)
    if hist_stats is not None:
        s_fwd = hist_stats.get(10) or hist_stats.get(20) or hist_stats.get(5) or {}
        cond["历史匹配"] = bool(
            s_fwd.get("count", 0) >= 5
            and s_fwd.get("win_rate", 0) >= 0.5
            and s_fwd.get("avg_return", 0) > 0
        )
    else:
        cond["历史匹配"] = _eval_hist_match(df)
    cond["市场≥60"] = bool(market_score >= 60)

    satisfied = sum(cond.values())
    return satisfied, cond


# ==================== 主分析流程 ====================

def analyze_all(data_dict):
    """策略1 全市场扫描：返回 (results, market_senti, market_score)，每条含 odds_s1 与 price_basis='hfq'。"""
    if not data_dict:
        return [], 50, 50

    market_senti = calc_market_sentiment(data_dict)

    market_score = 50
    if "510300" in data_dict and len(data_dict["510300"]) >= 100:
        df300 = add_indicators(data_dict["510300"])
        market_score = calc_tech_score(df300.iloc[-1], df300)

    results = []
    pbar = tqdm(data_dict.items(), desc="分析", ncols=80, unit="只")
    for code, df in pbar:
        pbar.set_postfix_str(code)
        if len(df) < 100:
            continue

        df_ind = add_indicators(df)
        row = df_ind.iloc[-1]

        prev_close = df_ind["收盘"].iloc[-2] if len(df_ind) >= 2 else None

        tech = calc_tech_score(row, df_ind)
        senti = market_senti
        fund = calc_fund_score(row, prev_close)
        odds_score, odds, _, _ = calc_odds_score(df_ind)

        score = tech * 0.25 + senti * 0.25 + fund * 0.20 + odds_score * 0.30

        satisfied, cond = check_conditions(row, df_ind, market_score, odds, score)

        # 风险评分
        risk_score = calc_risk_score(row, market_score, satisfied, score)

        # 风险调整后的止损/目标
        levels = calc_risk_adjusted_levels(df_ind, risk_score)

        results.append({
            "code": code,
            "score": score,
            "tech": tech,
            "senti": senti,
            "fund": fund,
            "odds_score": odds_score,
            # E-53：两套赔率口径并存，字段名必须能区分——策略1 用 2×ATR 止损 / 4×ATR 目标
            "odds_s1": odds,
            "odds_basis": ODDS_BASIS,
            "satisfied": satisfied,
            "conditions": cond,
            "price": row["收盘"],
            "price_basis": "hfq",     # E-51：策略1 用的是后复权收盘
            "atr": row["ATR"],
            "rsi": row["RSI"],
            "risk_score": risk_score,
            "levels": levels,
        })

    results.sort(key=lambda x: (x["satisfied"], x["score"]), reverse=True)
    return results, market_senti, market_score
