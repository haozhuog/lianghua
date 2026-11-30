"""
历史相似匹配
对给定ETF，在它自己的历史里找和当前状态最相似的K个时期
统计那些时期之后 5/10/20 天的涨跌，作为参考
"""
import pandas as pd
import numpy as np


# ==================== 状态向量构建 ====================

def build_state_vector(df, idx):
    """
    构建第 idx 行的状态向量
    用5个维度：波动率、动量、RSI位置、布林带位置、量比
    """
    if idx < 60:
        return None

    window = df.iloc[max(0, idx-60):idx+1]
    if len(window) < 60:
        return None

    # 1. 近20日年化波动率
    ret = window["收盘"].pct_change().dropna().tail(20)
    if len(ret) < 5:
        return None
    vol = ret.std() * np.sqrt(252)

    # 2. 近20日动量
    if len(window) < 21:
        return None
    mom = window["收盘"].iloc[-1] / window["收盘"].iloc[-21] - 1

    # 3. RSI
    delta = window["收盘"].diff()
    gain = delta.clip(lower=0).tail(14).mean()
    loss = -delta.clip(upper=0).tail(14).mean()
    if loss == 0:
        rsi = 100.0
    else:
        rs = gain / loss
        rsi = 100 - 100 / (1 + rs)

    # 4. 布林带位置
    ma20 = window["收盘"].tail(20).mean()
    std20 = window["收盘"].tail(20).std()
    if std20 == 0:
        boll_pos = 0.5
    else:
        boll_pos = (window["收盘"].iloc[-1] - (ma20 - 2*std20)) / (4*std20)

    # 5. 量比（当前成交量 / 20日均量）
    vol_ma = window["成交量"].tail(20).mean()
    if vol_ma == 0:
        vol_ratio = 1.0
    else:
        vol_ratio = window["成交量"].iloc[-1] / vol_ma

    return np.array([vol, mom, rsi/100, boll_pos, vol_ratio])


# ==================== 相似度匹配 ====================

def find_similar_periods(df, top_k=20, min_gap=20):
    """
    在历史中找和当前状态最相似的K个时期
    返回: [(idx, distance), ...]
    """
    df = df.sort_values("日期").reset_index(drop=True)

    # 当前状态
    current_vec = build_state_vector(df, len(df) - 1)
    if current_vec is None:
        return []

    # 计算所有历史状态向量
    vectors = []
    for i in range(60, len(df) - 21):  # 留出21天看未来
        v = build_state_vector(df, i)
        if v is not None:
            vectors.append((i, v))

    if len(vectors) < top_k * 2:
        return []

    # 标准化（用所有向量的均值/标准差）
    all_vecs = np.array([v for _, v in vectors])
    mean = all_vecs.mean(axis=0)
    std = all_vecs.std(axis=0)
    std[std == 0] = 1.0

    current_norm = (current_vec - mean) / std

    # 计算每个历史向量的距离
    distances = []
    for i, v in vectors:
        v_norm = (v - mean) / std
        dist = np.sqrt(((current_norm - v_norm) ** 2).sum())
        distances.append((i, dist))

    # 按距离排序
    distances.sort(key=lambda x: x[1])

    # 非重叠过滤
    selected = []
    used = []
    for idx, dist in distances:
        if any(abs(idx - u) < min_gap for u in used):
            continue
        selected.append((idx, dist))
        used.append(idx)
        if len(selected) >= top_k:
            break

    return selected


# ==================== 统计之后表现 ====================

def evaluate_after(df, matches, forward_days=(5, 10, 20)):
    """
    统计每个匹配时期之后 N 天的涨跌
    """
    df = df.sort_values("日期").reset_index(drop=True)

    results = {}
    for fd in forward_days:
        returns = []
        for idx, _ in matches:
            if idx + fd >= len(df):
                continue
            start_price = df["收盘"].iloc[idx]
            end_price = df["收盘"].iloc[idx + fd]
            if start_price > 0:
                ret = (end_price / start_price) - 1
                returns.append(ret)

        if returns:
            returns = np.array(returns)
            results[fd] = {
                "count": len(returns),
                "win_rate": (returns > 0).mean(),
                "avg_return": returns.mean(),
                "median_return": np.median(returns),
                "max_gain": returns.max(),
                "max_loss": returns.min(),
            }

    return results


# ==================== 主接口 ====================

def analyze_historical(df, top_k=20):
    """
    输入ETF的DataFrame，返回历史相似统计
    """
    matches = find_similar_periods(df, top_k=top_k)
    if not matches:
        return None

    stats = evaluate_after(df, matches, forward_days=(5, 10, 20))

    # 提取匹配日期
    df_sorted = df.sort_values("日期").reset_index(drop=True)
    match_dates = [df_sorted["日期"].iloc[idx] for idx, _ in matches[:5]]

    # 每个匹配日的明细
    matches_detail = []
    for idx, dist in matches:
        item = {"date": df_sorted["日期"].iloc[idx], "distance": dist}
        for fd in (5, 10, 20):
            if idx + fd < len(df_sorted):
                sp = df_sorted["收盘"].iloc[idx]
                ep = df_sorted["收盘"].iloc[idx + fd]
                item[f"ret_{fd}d"] = (ep / sp - 1) if sp > 0 else None
            else:
                item[f"ret_{fd}d"] = None
        matches_detail.append(item)

    return {
        "match_count": len(matches),
        "avg_distance": np.mean([d for _, d in matches]),
        "stats": stats,
        "recent_matches": match_dates,
        "matches_detail": matches_detail,
    }
