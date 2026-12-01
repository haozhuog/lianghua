"""
历史相似匹配
对给定ETF，在它自己的历史里找和当前状态最相似的K个时期
统计那些时期之后 5/10/20 天的涨跌，作为参考
"""
import pandas as pd
import numpy as np


# ==================== 状态特征（向量化，唯一实现）====================
# E-52：原来这里有一份纯 Python 双循环（逐行 build_state_vector），analyzer 里又有一份
# 向量化实现，两边口径略有差异且慢版本的复杂度是 O(n)（对每只 3000 行 CSV 都要跑一遍）。
# 现在只保留这一份向量化实现，analyzer._eval_hist_match 直接调用它。

FEATURES = ("vol", "mom", "rsi", "boll_pos", "vol_ratio")


def feature_matrix(df):
    """把整段行情压成 (n, 5) 的特征矩阵；口径与 build_state_vector 一致

    返回 (feats, close)。feats 里含 NaN 的行不可用（窗口不足或除零）。
    """
    if df is None or len(df) < 60:
        return None, None
    d = df.sort_values("日期").reset_index(drop=True) if "日期" in df.columns else df.reset_index(drop=True)
    close = pd.to_numeric(d["收盘"], errors="coerce").astype(float)
    vol = pd.to_numeric(d["成交量"], errors="coerce").astype(float)

    ret = close.pct_change()
    vol_s = (ret.rolling(20).std() * np.sqrt(252)).to_numpy(float)      # 年化波动率
    mom_s = (close / close.shift(20) - 1).to_numpy(float)              # 20 日动量

    delta = close.diff()
    ag = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    al = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    with np.errstate(divide="ignore", invalid="ignore"):
        rs = ag / al.replace(0, np.nan)
        rsi = 100 - 100 / (1 + rs)
    rsi = np.where(al.to_numpy(float) > 0, np.asarray(rsi, float),
                   np.where(ag.to_numpy(float) > 0, 100.0, 50.0))
    rsi_s = np.asarray(rsi, float) / 100.0

    ma20 = close.rolling(20).mean()
    sd20 = close.rolling(20).std()
    with np.errstate(divide="ignore", invalid="ignore"):
        boll = (close - (ma20 - 2 * sd20)) / (4 * sd20)
    boll_s = np.where(sd20.to_numpy(float) > 0, boll.to_numpy(float), 0.5)

    vol_ma = vol.rolling(20).mean()
    with np.errstate(divide="ignore", invalid="ignore"):
        vr = vol / vol_ma
    vr_s = np.where(vol_ma.to_numpy(float) > 0, vr.to_numpy(float), 1.0)

    feats = np.column_stack([vol_s, mom_s, rsi_s, boll_s, vr_s])
    return feats, close.to_numpy(float)


def build_state_vector(df, idx):
    """第 idx 行的状态向量（保留给单行调试/旧调用；内部走 feature_matrix）"""
    feats, _ = feature_matrix(df)
    if feats is None or idx < 60 or idx >= len(feats):
        return None
    v = feats[idx]
    return v if np.isfinite(v).all() else None


# ==================== 相似度匹配 ====================

def _normalize(feats, ref):
    mean = feats.mean(axis=0)
    std = feats.std(axis=0)
    std[std == 0] = 1.0
    return (feats - mean) / std, (ref - mean) / std


def find_similar_periods(df, top_k=20, min_gap=20, forward_days=21):
    """在历史中找和当前状态最相似的 K 个时期，返回 [(idx, distance), ...]"""
    feats, _ = feature_matrix(df)
    if feats is None:
        return []
    n = len(feats)
    cur = feats[-1]
    if not np.isfinite(cur).all():
        return []
    hist_end = n - forward_days          # 留出未来窗口，避免用到「还没发生」的数据
    if hist_end <= 60:
        return []
    hist = feats[60:hist_end]
    abs_idx = np.arange(60, hist_end)
    valid = np.isfinite(hist).all(axis=1)
    if valid.sum() < top_k * 2:
        return []
    h = hist[valid]
    idxs = abs_idx[valid]
    hn, cn = _normalize(h, cur)
    dists = np.sqrt(((hn - cn) ** 2).sum(axis=1))
    order = np.argsort(dists)
    selected, used = [], []
    for k in order:
        idx = int(idxs[k])
        if any(abs(idx - u) < min_gap for u in used):
            continue
        used.append(idx)
        selected.append((idx, float(dists[k])))
        if len(selected) >= top_k:
            break
    return selected


# ==================== 统计之后表现 ====================

def evaluate_after(df, matches, forward_days=(5, 10, 20)):
    """统计每个匹配时期之后 N 天的涨跌"""
    d = df.sort_values("日期").reset_index(drop=True) if "日期" in df.columns else df.reset_index(drop=True)
    close = pd.to_numeric(d["收盘"], errors="coerce").to_numpy(float)
    n = len(close)
    results = {}
    for fd in forward_days:
        idxs = [i for i, _ in matches if i + fd < n]
        if not idxs:
            continue
        idxs = np.asarray(idxs)
        start = close[idxs]
        end = close[idxs + fd]
        ok = start > 0
        rets = end[ok] / start[ok] - 1
        if len(rets):
            results[fd] = {
                "count": int(len(rets)),
                "win_rate": float((rets > 0).mean()),
                "avg_return": float(rets.mean()),
                "median_return": float(np.median(rets)),
                "max_gain": float(rets.max()),
                "max_loss": float(rets.min()),
            }
    return results


def hist_forward_edge(df, top_k=20, min_gap=20, forward_days=10):
    """同状态下未来 forward_days 日：返回 (win_rate, avg_return, n)；样本不足返回 None

    analyzer 的硬条件（胜率≥50% 且均值>0）与 report 的历史统计共用这一份实现。
    """
    matches = find_similar_periods(df, top_k=top_k, min_gap=min_gap,
                                   forward_days=forward_days + 1)
    if len(matches) < 5:
        return None
    d = df.sort_values("日期").reset_index(drop=True) if "日期" in df.columns else df.reset_index(drop=True)
    close = pd.to_numeric(d["收盘"], errors="coerce").to_numpy(float)
    n = len(close)
    rets = []
    for idx, _ in matches:
        if idx + forward_days >= n:
            continue
        sp = close[idx]
        if sp > 0:
            rets.append(close[idx + forward_days] / sp - 1)
    if len(rets) < 5:
        return None
    arr = np.asarray(rets, float)
    return float((arr > 0).mean()), float(arr.mean()), int(len(arr))


# ==================== 主接口 ====================

def analyze_historical(df, top_k=20):
    """输入 ETF 的 DataFrame，返回历史相似统计"""
    matches = find_similar_periods(df, top_k=top_k)
    if not matches:
        return None

    stats = evaluate_after(df, matches, forward_days=(5, 10, 20))
    d = df.sort_values("日期").reset_index(drop=True) if "日期" in df.columns else df.reset_index(drop=True)
    close = pd.to_numeric(d["收盘"], errors="coerce").to_numpy(float)
    n = len(close)

    dates_col = d["日期"] if "日期" in d.columns else d.index
    match_dates = [dates_col.iloc[idx] for idx, _ in matches[:5]]
    detail = []
    for idx, dist in matches:
        item = {"date": dates_col.iloc[idx], "distance": dist}
        for fd in (5, 10, 20):
            item["ret_%dd" % fd] = (close[idx + fd] / close[idx] - 1) \
                if idx + fd < n and close[idx] > 0 else None
        detail.append(item)

    return {
        "match_count": len(matches),
        "avg_distance": float(np.mean([x for _, x in matches])),
        "stats": stats,
        "recent_matches": match_dates,
        "matches_detail": detail,
    }
