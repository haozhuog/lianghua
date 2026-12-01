"""
策略分析模块
- 技术指标计算（MA / MACD / RSI / BOLL / ATR）
- 四维度评分（技术面 / 情绪面 / 资金面 / 赔率）
- 风险评分 → 动态止损/目标
- 7条硬条件信号触发
"""
import pandas as pd
import numpy as np
from config import settings as cfg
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

def calc_tech_score(row, df=None):
    """技术面评分（满分100）
    均线排列40 + MACD 30 + RSI 15 + 布林带15
    MACD改为5档（含接近金叉逻辑）
    """
    score = 0

    # ===== 均线排列（40分）=====
    ma5, ma10, ma20, ma60 = row["MA5"], row["MA10"], row["MA20"], row["MA60"]
    if pd.isna(ma60):
        return 0
    if ma5 > ma10 > ma20 > ma60:
        score += 40
    elif ma5 > ma10 > ma20:
        score += 30
    elif ma5 > ma20:
        score += 20
    else:
        score += 5

    # ===== MACD（30分）=====
    macd_score = 0
    if df is not None and len(df) >= 3:
        dif_now = df["DIF"].iloc[-1]
        dea_now = df["DEA"].iloc[-1]
        macd_now = df["MACD"].iloc[-1]
        macd_prev = df["MACD"].iloc[-2]
        macd_prev2 = df["MACD"].iloc[-3]

        if pd.isna(macd_now) or pd.isna(macd_prev) or pd.isna(macd_prev2):
            pass
        elif dif_now > dea_now:
            # 金叉分支
            if macd_now > macd_prev > macd_prev2:
                macd_score = 30  # 金叉+红柱放大（MACD 满分 30）
            elif macd_now > 0:
                macd_score = 25  # 金叉且红柱
            else:
                macd_score = 20  # 零轴下金叉
        else:
            # 未金叉分支
            dif_prev = df["DIF"].iloc[-2]
            dea_prev = df["DEA"].iloc[-2]
            # 刚死叉判断
            if not pd.isna(dif_prev) and not pd.isna(dea_prev):
                if dif_prev > dea_prev and dif_now < dea_now:
                    macd_score = 0  # 刚死叉
                else:
                    # 差值连续2天缩小？
                    diff_now = abs(dif_now - dea_now)
                    diff_prev = abs(dif_prev - dea_prev)
                    diff_prev2 = abs(df["DIF"].iloc[-3] - df["DEA"].iloc[-3]) if len(df) >= 4 else diff_prev

                    if diff_now < diff_prev < diff_prev2:
                        # 接近金叉，检查确认条件
                        checks = 0
                        # 确认1：量能不萎缩
                        vol_ma5 = df["成交量"].iloc[-5:].mean()
                        if vol_ma5 > 0 and df["成交量"].iloc[-1] >= vol_ma5 * 0.8:
                            checks += 1
                        # 确认2：形态企稳
                        body = abs(df["收盘"].iloc[-1] - df["开盘"].iloc[-1])
                        lower = min(df["开盘"].iloc[-1], df["收盘"].iloc[-1]) - df["最低"].iloc[-1]
                        if body < 0.001 or (body > 0 and lower / body > 1):
                            checks += 1
                        # 确认3：站上MA5
                        if df["收盘"].iloc[-1] >= df["MA5"].iloc[-1]:
                            checks += 1

                        if checks >= 2:
                            macd_score = 22
                        else:
                            macd_score = 15
                    else:
                        # 绿柱状态
                        if macd_prev != 0:
                            change = abs(macd_now - macd_prev) / abs(macd_prev)
                        else:
                            change = 1
                        if macd_now < 0 and macd_now > macd_prev:
                            # 绿柱还在缩短但没连续2天
                            macd_score = 12
                        elif macd_now < 0 and change < 0.1:
                            macd_score = 10  # 绿柱持平
                        elif macd_now < macd_prev:
                            macd_score = 0  # 绿柱放大
                        else:
                            macd_score = 5
    else:
        # 没有df，用row里的简易判断
        dif, dea, macd = row["DIF"], row["DEA"], row["MACD"]
        if pd.isna(macd):
            macd_score = 0
        elif dif > dea and macd > 0:
            macd_score = 25
        elif dif > dea:
            macd_score = 20
        elif macd > 0:
            macd_score = 10

    score += macd_score

    # ===== RSI（15分）=====
    rsi = row["RSI"]
    if pd.isna(rsi):
        pass
    elif 40 <= rsi <= 60:
        score += 15
    elif 30 <= rsi < 40 or 60 < rsi <= 70:
        score += 10
    elif 20 <= rsi < 30 or 70 < rsi <= 80:
        score += 5

    # ===== 布林带位置（15分）=====
    pos = row["BOLL_POS"]
    if pd.isna(pos):
        pass
    elif 0.3 <= pos <= 0.7:
        score += 15
    elif 0.2 <= pos < 0.3 or 0.7 < pos <= 0.8:
        score += 10
    elif 0.1 <= pos < 0.2 or 0.8 < pos <= 0.9:
        score += 5

    return score



def calc_market_sentiment(data_dict):
    up = down = 0
    rets = []
    for code, df in data_dict.items():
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
    """快速向量化历史相似状态检验：同状态下未来 forward_days 日胜率≥50% 且均值为正"""
    if df is None or len(df) < 60 + forward_days + top_k * 2:
        return False
    close = pd.to_numeric(df["收盘"], errors="coerce")
    vol = pd.to_numeric(df["成交量"], errors="coerce")
    vol_s = close.pct_change().rolling(20).std() * np.sqrt(252)
    mom_s = close / close.shift(20) - 1
    if "RSI" in df.columns:
        rsi_s = pd.to_numeric(df["RSI"], errors="coerce") / 100.0
    else:
        delta = close.diff()
        ag = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
        al = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
        rsi_s = (100 - 100 / (1 + ag / al.replace(0, np.nan))) / 100.0
        rsi_s = rsi_s.where(al > 0, np.where(ag > 0, 1.0, 0.5))
    if "BOLL_POS" in df.columns:
        bp_s = pd.to_numeric(df["BOLL_POS"], errors="coerce")
    else:
        ma20 = close.rolling(20).mean()
        sd20 = close.rolling(20).std()
        bp_s = np.where(sd20 > 0, (close - (ma20 - 2 * sd20)) / (4 * sd20), 0.5)
    vol_ma = vol.rolling(20).mean()
    vr_s = np.where(vol_ma > 0, vol / vol_ma.replace(0, np.nan), 1.0)
    fwd = close.shift(-forward_days) / close - 1

    feats = np.column_stack([vol_s.to_numpy(float), mom_s.to_numpy(float),
                             np.asarray(rsi_s, float), np.asarray(bp_s, float),
                             np.asarray(vr_s, float)])
    curr = feats[-1]
    if not np.isfinite(curr).all():
        return False
    hist_end = len(df) - forward_days - 1
    if hist_end <= 60:
        return False
    hist = feats[60:hist_end]
    hist_fwd = fwd.to_numpy(float)[60:hist_end]
    valid = np.isfinite(hist).all(axis=1) & np.isfinite(hist_fwd)
    if valid.sum() < top_k * 2:
        return False
    h_valid = hist[valid]
    f_valid = hist_fwd[valid]
    orig_idx = np.flatnonzero(valid) + 60
    mean = h_valid.mean(axis=0)
    std = h_valid.std(axis=0)
    std[std == 0] = 1.0
    dists = np.sqrt(((((h_valid - mean) / std) - ((curr - mean) / std)) ** 2).sum(axis=1))
    order = np.argsort(dists)
    rets, used = [], []
    for k in order:
        idx = int(orig_idx[k])
        if any(abs(idx - u) < min_gap for u in used):
            continue
        used.append(idx)
        rets.append(float(f_valid[k]))
        if len(rets) >= top_k:
            break
    if len(rets) < 5:
        return False
    arr = np.asarray(rets)
    return bool((arr > 0).mean() >= 0.5 and arr.mean() > 0)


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
            "base_odds": odds,
            "satisfied": satisfied,
            "conditions": cond,
            "price": row["收盘"],
            "atr": row["ATR"],
            "rsi": row["RSI"],
            "risk_score": risk_score,
            "levels": levels,
        })

    results.sort(key=lambda x: (x["satisfied"], x["score"]), reverse=True)
    return results, market_senti, market_score
