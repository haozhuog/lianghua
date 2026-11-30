"""
买点评分 - 6参数加权

技术面（60%）：
  距MA10距离 20%
  量比       15%
  形态       15%
  距突破点   10%
历史面（40%）：
  历史胜率   20%（10天周期）
  历史盈利   20%（10天周期）
"""
import pandas as pd
import numpy as np


def find_breakout_point(df):
    """MA5 上穿 MA20 那天收盘价作为突破点"""
    df = df.copy()
    if "MA5" not in df.columns:
        df["MA5"] = df["收盘"].rolling(5).mean()
    if "MA20" not in df.columns:
        df["MA20"] = df["收盘"].rolling(20).mean()

    for i in range(len(df) - 1, 19, -1):
        if pd.isna(df["MA5"].iloc[i]) or pd.isna(df["MA20"].iloc[i]):
            continue
        if df["MA5"].iloc[i] > df["MA20"].iloc[i] and df["MA5"].iloc[i-1] <= df["MA20"].iloc[i-1]:
            return df["收盘"].iloc[i], df["日期"].iloc[i]
    return None, None


def score_ma10_distance(price, ma10):
    if pd.isna(ma10) or ma10 <= 0:
        return 0
    dist_pct = abs(price - ma10) / ma10 * 100
    if dist_pct <= 0.5:
        return 100
    elif dist_pct >= 5:
        return 0
    else:
        return 100 - (dist_pct - 0.5) * 22


def score_volume_ratio(vol, vol_ma5):
    if pd.isna(vol_ma5) or vol_ma5 <= 0:
        return 50
    ratio = vol / vol_ma5
    if 0.6 <= ratio <= 0.8:
        return 100
    elif 0.5 <= ratio < 0.6 or 0.8 < ratio <= 1.0:
        return 80
    elif 0.4 <= ratio < 0.5 or 1.0 < ratio <= 1.3:
        return 60
    elif 0.3 <= ratio < 0.4 or 1.3 < ratio <= 1.5:
        return 40
    else:
        return 20


def score_shadow(open_p, close_p, high, low):
    body = abs(close_p - open_p)
    lower_shadow = min(open_p, close_p) - low
    if body < 0.001:
        return 100 if lower_shadow > 0 else 70
    ratio = lower_shadow / body
    if ratio >= 2:
        return 100
    elif ratio >= 1.5:
        return 85
    elif ratio >= 1.0:
        return 70
    elif ratio >= 0.5:
        return 50
    else:
        return 25


def score_breakout_distance(price, breakout_price):
    if breakout_price is None or breakout_price <= 0:
        return 50
    dist_pct = (price - breakout_price) / breakout_price * 100
    if -1 <= dist_pct <= 2:
        return 100
    elif -3 <= dist_pct < -1 or 2 < dist_pct <= 5:
        return 75
    elif -5 <= dist_pct < -3 or 5 < dist_pct <= 8:
        return 50
    else:
        return 25


def score_history_winrate(hist_stats, period=10):
    """历史胜率评分"""
    if hist_stats is None or period not in hist_stats:
        return 50  # 中性
    wr = hist_stats[period].get("win_rate", 0.5)
    if wr >= 0.7:
        return 100
    elif wr >= 0.6:
        return 80
    elif wr >= 0.5:
        return 60
    elif wr >= 0.4:
        return 40
    else:
        return 20


def score_history_return(hist_stats, period=10):
    """历史平均收益评分"""
    if hist_stats is None or period not in hist_stats:
        return 50
    avg = hist_stats[period].get("avg_return", 0)
    if avg >= 0.05:
        return 100
    elif avg >= 0.03:
        return 80
    elif avg >= 0.01:
        return 60
    elif avg >= 0:
        return 40
    elif avg >= -0.01:
        return 20
    elif avg >= -0.03:
        return 10
    else:
        return 0


def calc_buy_score(df, hist_stats=None):
    """
    买点评分（0-100）
    df 需要含 MA5/MA10/MA20 列
    hist_stats: pattern_match 返回的 stats 字典
    """
    df = df.copy()
    if "MA5" not in df.columns:
        df["MA5"] = df["收盘"].rolling(5).mean()
    if "MA10" not in df.columns:
        df["MA10"] = df["收盘"].rolling(10).mean()
    if "MA20" not in df.columns:
        df["MA20"] = df["收盘"].rolling(20).mean()

    row = df.iloc[-1]
    price = row["收盘"]
    ma10 = row.get("MA10", np.nan)
    vol = row["成交量"]
    vol_ma5 = df["成交量"].tail(5).mean()

    s1 = score_ma10_distance(price, ma10)
    s2 = score_volume_ratio(vol, vol_ma5)
    s3 = score_shadow(row["开盘"], row["收盘"], row["最高"], row["最低"])

    breakout_price, _ = find_breakout_point(df)
    s4 = score_breakout_distance(price, breakout_price)

    s5 = score_history_winrate(hist_stats, period=10)
    s6 = score_history_return(hist_stats, period=10)

    total = (s1 * 0.20 + s2 * 0.15 + s3 * 0.15 +
             s4 * 0.10 + s5 * 0.20 + s6 * 0.20)

    return round(total, 1), {
        "距MA10": round(s1, 1),
        "量比": round(s2, 1),
        "形态": round(s3, 1),
        "距突破点": round(s4, 1),
        "历史胜率": round(s5, 1),
        "历史盈利": round(s6, 1),
    }
