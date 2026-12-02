"""
数据模块 - 抓取 + 清洗 合并
新浪抓取 + 新浪复权因子（前复权）
保存时记录复权状态
"""
try:
    import akshare as ak
except Exception:            # 允许在没有 akshare 的环境里 import（只影响联网取数）
    ak = None
import pandas as pd
import numpy as np
import os
import re
import json
import time
import random
import datetime
import requests
from config import settings as cfg

from core.logging_setup import echo, get_logger as _get_logger

_log = _get_logger(__name__)


# ==================== 复权因子处理 ====================

def _fetch_sina_adjust_factors(symbol, kind="qfq"):
    """获取新浪复权因子序列，返回 ({日期字符串: 因子}, ok)"""
    if symbol.startswith(("5", "6", "9")):
        sina_symbol = "sh" + symbol
    else:
        sina_symbol = "sz" + symbol

    url = f"https://finance.sina.com.cn/realstock/company/{sina_symbol}/{kind}.js"
    try:
        r = requests.get(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Referer": "https://finance.sina.com.cn/"
        }, timeout=10)
        if r.status_code == 404:
            return {}, True
        r.raise_for_status()
    except Exception:
        return {}, False

    text = r.text
    brace = text.find("{")
    if brace < 0:
        return {}, False

    try:
        data, _ = json.JSONDecoder().raw_decode(text[brace:])
    except Exception:
        return {}, False

    factors = {}
    for item in data.get("data", []):
        d = item.get("d")
        u = item.get("u")          # 累计分红（元/股）；f 恒为 "1"，不是因子
        if d and u is not None:
            try:
                factors[d] = float(u)
            except Exception:
                continue
    return factors, True


def get_sina_adjust_factors(symbol, kind="qfq"):
    """获取新浪复权因子序列，返回 {日期字符串: 因子}"""
    factors, _ = _fetch_sina_adjust_factors(symbol, kind=kind)
    return factors


def apply_adjustment(df, factors, kind="qfq"):
    """将复权因子应用到K线（向量化）"""
    if not factors or df.empty:
        return df

    df = df.copy()
    df["_ds"] = df["日期"].dt.strftime("%Y-%m-%d")

    sorted_dates = sorted(factors.keys())
    factor_arr = np.array([factors[d] for d in sorted_dates])

    idx = np.searchsorted(np.array(sorted_dates), df["_ds"].values, side="right") - 1
    u_arr = np.where(
        idx >= 0,
        factor_arr[np.clip(idx, 0, len(factor_arr) - 1)],
        0.0
    )

    for col in ["开盘", "最高", "最低", "收盘"]:
        if kind == "qfq":
            df[col] = df[col] - u_arr
        else:
            df[col] = df[col] + u_arr

    df = df.drop(columns=["_ds"])
    return df


# ==================== 抓取部分 ====================

_SINA_UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://finance.sina.com.cn/",
}


def _ssl_ctx(level=1):
    """放行弱密码套件但保留证书与主机名校验的 SSL 上下文（OpenSSL 3 兼容用）"""
    import ssl
    c = ssl.create_default_context()
    try:
        import certifi
        c.load_verify_locations(certifi.where())
    except Exception as e:
        _log.warning("_ssl_ctx 失败: %s", e, exc_info=True)
    c.check_hostname = True
    c.verify_mode = ssl.CERT_REQUIRED
    try:
        c.set_ciphers(f"DEFAULT@SECLEVEL={level}")
    except Exception as e:
        _log.debug("_ssl_ctx 失败: %s", e, exc_info=True)
    return c


class _TLSLevelAdapter(requests.adapters.HTTPAdapter):
    """为 requests 挂载自定义 SSLContext（同时保持 TLS 证书验证开启）"""
    def __init__(self, ssl_context, **kwargs):
        self._ssl_context = ssl_context
        super().__init__(**kwargs)

    def init_poolmanager(self, *args, **kwargs):
        kwargs["ssl_context"] = self._ssl_context
        return super().init_poolmanager(*args, **kwargs)


def _etf_names_from_sina():
    """备用源：新浪 json_v2 接口，返回 {代码: 名称}"""
    url = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
           "Market_Center.getHQNodeData?page=1&num=5000&sort=symbol&asc=1"
           "&node=etf_hq_fund&symbol=&_s_r_a=page")

    def _get(use_seclevel1=False):
        if not use_seclevel1:
            return requests.get(url, headers=_SINA_UA, timeout=10)
        s = requests.Session()
        s.mount("https://", _TLSLevelAdapter(_ssl_ctx(1)))
        return s.get(url, headers=_SINA_UA, timeout=10)

    for use_seclevel1 in (False, True):
        try:
            r = _get(use_seclevel1=use_seclevel1)
            r.raise_for_status()
            rows = r.json()
            if not isinstance(rows, list):
                continue
            out = {}
            for it in rows:
                code = str(it.get("code") or "").strip()
                name = str(it.get("name") or "").strip()
                if re.match(r"^\d{6}$", code) and name:
                    out[code] = name
            if out:
                return out
        except Exception:
            continue
    return {}


# ---- akshare 私有接口封装（E-46）----
# 这些名字是 akshare 内部/半公开 API，1.20.x 起有过改名（tool_trade_date_hist_sina ->
# tool_trade_date_hist）。这里统一用 getattr 兜底，避免升级后整个模块 import 就炸。
def _ak(name_candidates, *args, **kwargs):
    fn = None
    for n in name_candidates:
        fn = getattr(ak, n, None)
        if callable(fn):
            break
    if fn is None:
        raise AttributeError("akshare 缺少接口: %s" % " / ".join(name_candidates))
    try:
        return fn(*args, **kwargs)
    except TypeError as e:
        # 仅当签名确实不认关键字参数时退回位置参数，避免吞掉函数内部的 TypeError
        msg = str(e)
        if kwargs and ("unexpected keyword" in msg or "positional argument" in msg):
            return fn(*args)
        raise


AK_CALENDAR_FUNCS = ("tool_trade_date_hist_sina", "tool_trade_date_hist",
                     "tool_trade_date_hist_sina_em", "tool_trade_date_hist_em")


def ak_available():
    """akshare 是否可用且关键接口存在（供 smoke_test / 启动自检使用）"""
    if ak is None:
        return False
    return any(callable(getattr(ak, n, None)) for n in AK_CALENDAR_FUNCS)


def get_all_etf_names():
    """获取所有ETF代码->名称映射

    主源 akshare(fund_etf_category_sina)，偶发 SSL/网络错误时重试 1 次；
    仍失败退回新浪 json_v2 接口。全失败返回 {}（行情抓取不受影响，只是缺名称）。
    """
    for i in range(2):
        try:
            df = _ak(("fund_etf_category_sina",), symbol="ETF基金")
            if df is not None and not df.empty:
                # 去掉 sh/sz 前缀，只保留6位数字代码
                df["代码"] = (df["代码"].astype(str)
                              .str.replace("sh", "", regex=False)
                              .str.replace("sz", "", regex=False))
                df = df[df["代码"].str.match(r"^\d{6}$", na=False)]
                if not df.empty:
                    return dict(zip(df["代码"], df["名称"]))
        except Exception as e:
            echo(f"  [警告] akshare 取名称失败（第{i + 1}/2 次）: {e}", "warning")
            time.sleep(1)
    names = _etf_names_from_sina()
    if names:
        echo(f"  [提示] 主源失败，已用备用源取到 {len(names)} 个名称", "warning")
    else:
        echo("  [警告] 获取ETF名称失败：主源与备用源均不可用（行情不受影响）", "warning")
    return names



def fetch_sina_raw(symbol):
    """新浪获取不复权数据"""
    if symbol.startswith(("5", "6", "9")):
        sina_symbol = "sh" + symbol
    else:
        sina_symbol = "sz" + symbol

    if callable(getattr(ak, "fund_etf_hist_sina", None)):
        df = _ak(("fund_etf_hist_sina",), symbol=sina_symbol)
    else:
        # 东方财富接口只认 6 位纯数字代码，不能带 sh/sz 前缀
        df = _ak(("fund_etf_hist_em",), symbol=str(symbol))
    if df is None or df.empty:
        return None

    df = df.rename(columns={
        "date": "日期",
        "open": "开盘",
        "high": "最高",
        "low": "最低",
        "close": "收盘",
        "volume": "成交量",
    })
    df = df[["日期", "开盘", "最高", "最低", "收盘", "成交量"]].copy()
    df["日期"] = pd.to_datetime(df["日期"])
    return df


def fetch_sina(symbol):
    """
    新浪抓取 + 后复权处理
    返回: (hfq_df, adjusted_flag)
      hfq_df 含额外列 "原始收盘"
    """
    df = fetch_sina_raw(symbol)
    if df is None or df.empty:
        return None, False

    for k in range(3):
        factors, ok = _fetch_sina_adjust_factors(symbol, kind="hfq")
        if ok:
            if factors:
                hfq_df = apply_adjustment(df, factors, kind="hfq")
                hfq_df["原始收盘"] = df["收盘"].values
                return hfq_df, True
            df["原始收盘"] = df["收盘"]
            return df, True
        if k < 2:
            time.sleep(0.5 * (k + 1))

    echo(f"  [警告] {symbol} 复权因子获取失败，暂按不复权保存", "warning")
    df["原始收盘"] = df["收盘"]
    return df, False


def fetch_with_retry(symbol, max_retries=None):
    if max_retries is None:
        max_retries = cfg.MAX_RETRIES

    for attempt in range(1, max_retries + 1):
        try:
            df, adjusted = fetch_sina(symbol)
            if df is not None and not df.empty:
                return df, adjusted
        except Exception as e:
            # 只打印，不中断重试；原来 except: pass 会把网络/解析错误全吞掉，
            # 抓取失败时只能看到"None"，没法判断是接口挂了还是代码错了。
            echo(f"  [抓取] {symbol} 第 {attempt}/{max_retries} 次失败: {e}", "warning")
        if attempt < max_retries:
            time.sleep(random.uniform(0, 3))
    return None, False


def _csv_last_date_str(path):
    """读取 CSV 末行或最大日期（YYYYMMDD），失败返回空串"""
    try:
        df = pd.read_csv(path, usecols=["日期"])
        if not df.empty:
            return pd.to_datetime(df["日期"]).max().strftime("%Y%m%d")
    except Exception as e:
        _log.warning("_csv_last_date_str 失败: %s", e, exc_info=True)
    return ""


def find_etf_files(symbol):
    """查找同代码的全部本地 CSV（按日期+mtime 降序；精确前缀防 510 命中 510300）"""
    if not os.path.exists(cfg.ETF_DATA_DIR):
        return []
    prefix = f"{symbol}_"
    exact = f"{symbol}.csv"
    matched = [
        os.path.join(cfg.ETF_DATA_DIR, f)
        for f in os.listdir(cfg.ETF_DATA_DIR)
        if f.endswith(".csv") and (f.startswith(prefix) or f == exact)
    ]
    if len(matched) > 1:
        matched.sort(key=lambda p: (_csv_last_date_str(p), os.path.getmtime(p)), reverse=True)
    return matched


def save_etf_data(symbol, df, name=None, adjusted=False):
    """保存 ETF 数据到 CSV，并清理同代码改名遗留的旧 CSV"""
    if name is None:
        name = symbol
    name = re.sub(r'[\\/*?:"<>|]', "", name)
    filename = f"{symbol}_{name}.csv"

    df = df.copy()
    df["复权"] = "hfq" if adjusted else "none"

    os.makedirs(cfg.ETF_DATA_DIR, exist_ok=True)
    file_path = os.path.join(cfg.ETF_DATA_DIR, filename)

    try:
        from core.atomic_io import atomic_csv
        atomic_csv(df, file_path)
    except Exception as e:
        echo(f"  [保存失败] {filename}: {e}", "error")
        raise

    # 清理同代码不同名称的旧 CSV（防止 ETF 改名后残留旧数据）
    target_abs = os.path.abspath(file_path)
    for old_path in find_etf_files(symbol):
        if os.path.abspath(old_path) != target_abs:
            try:
                os.remove(old_path)
            except Exception as e:
                _log.warning("save_etf_data 失败: %s", e, exc_info=True)

    return file_path



def get_dynamic_etf_list(top_n=None, use_cache=True, return_source=False):
    """
    动态获取当日成交额前N的ETF（用新浪实时行情）
    数据来源：fund_etf_category_sina

    return_source=True 时返回 (codes, source)，source ∈ {"cache","sina","fallback"}。
    调用方据此判断能不能删本地文件：fallback 只代表接口抖动，不代表排名真的变了。
    """
    if top_n is None:
        top_n = cfg.DYNAMIC_ETF_COUNT

    today = datetime.date.today().strftime("%Y%m%d")
    os.makedirs(cfg.CACHE_DIR, exist_ok=True)
    cache_file = os.path.join(cfg.CACHE_DIR, f"etf_list_{today}.json")

    # 尝试缓存
    if use_cache and os.path.exists(cache_file):
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            codes = [c for c in data.get("codes", []) if not str(c).startswith(("511", "15900"))]
            if len(codes) >= 50 and (data.get("full") or len(codes) >= top_n):   # POOL300：旧缓存不够 top_n 就重抓
                echo(f"  [数据来源] 当日缓存（{min(len(codes), top_n)} 只）")
                return (codes[:top_n], "cache") if return_source else codes[:top_n]
        except Exception as e:
            _log.warning("get_dynamic_etf_list 失败: %s", e, exc_info=True)

    # 从新浪获取实时行情
    try:
        df = _ak(("fund_etf_category_sina",), symbol="ETF基金")
        if df is None or df.empty:
            raise ValueError("新浪返回空数据")

        # 清理代码：去掉 sh/sz 前缀
        df["代码"] = df["代码"].astype(str).str.replace("sh", "", regex=False).str.replace("sz", "", regex=False)

        # 排除债券与货币/现金类 ETF（名称含"债/货币/现金"或代码 511/15900 开头）
        df = df[~df["名称"].str.contains("债|货币|现金", na=False)].copy()
        df = df[~df["代码"].str.startswith(("511", "15900"), na=False)].copy()

        # 按成交额降序
        df["成交额"] = pd.to_numeric(df["成交额"], errors="coerce").fillna(0)
        df = df.sort_values("成交额", ascending=False)

        # 只保留6位数字代码
        df = df[df["代码"].str.match(r"^\d{6}$", na=False)]

        full = df["代码"].tolist()             # POOL300：缓存完整排名
        codes = full[:top_n]

        if len(codes) >= 50:
            from core.atomic_io import atomic_write_json as _awj
            _awj(cache_file, {"date": today, "codes": full, "full": True})
            echo(f"  [数据来源] 新浪实时行情前 {len(codes)} 只")
            return (codes, "sina") if return_source else codes
        else:
            echo(f"  [数据来源] 新浪只返回 {len(codes)} 只，改用配置列表", "warning")
    except Exception as e:
        echo(f"  [数据来源] 新浪失败（{e}），改用配置列表", "warning")

    # 回退到配置列表
    fallback = cfg.ETF_LIST[:top_n]
    echo(f"  [数据来源] 配置列表（{len(fallback)} 只）")
    return (fallback, "fallback") if return_source else fallback



def clean_data(df, ref_date=None):
    """严格清洗 + 断崖修正"""
    if df is None or df.empty:
        return None

    required = ["日期", "开盘", "最高", "最低", "收盘", "成交量"]
    if not all(col in df.columns for col in required):
        return None

    df = df.copy()
    df["日期"] = pd.to_datetime(df["日期"].astype(str).str[:10], errors="coerce")
    df = df.dropna(subset=["日期"]).copy()
    if df.empty:
        return None

    df = df.drop_duplicates(subset="日期", keep="last")
    df = df.sort_values("日期").reset_index(drop=True)

    # 先按 START_DATE 截取，再校验长度与缺口
    start_dt = pd.to_datetime(cfg.START_DATE)
    df = df[df["日期"] >= start_dt].reset_index(drop=True)
    if df.empty:
        return None

    price_cols = ["开盘", "最高", "最低", "收盘"]
    for col in price_cols + ["成交量"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    if df[required].isnull().any().any():
        return None

    if (df[price_cols] <= 0).any().any() or not np.isfinite(df[price_cols].to_numpy(float)).all():
        return None

    # ===== 先修正断崖（在长度检查之前）=====
    df = fix_breaks(df)
    if (df[price_cols] <= 0).any().any() or not np.isfinite(df[price_cols].to_numpy(float)).all():
        return None

    # ===== 异常涨跌剔除（只检查相邻交易日，间隔<=7天）=====
    for _ in range(50):
        ret = df["收盘"].pct_change()
        gap = df["日期"].diff().dt.days
        mask = (ret.abs() > cfg.MAX_DAILY_RETURN) & (gap <= 7)
        if not mask.any():
            break
        df = df[~mask].reset_index(drop=True)

    # ===== 数据量检查（放最后）=====
    if len(df) < cfg.MIN_TRADING_DAYS:
        return None

    # 日期连续性
    date_diffs = df["日期"].diff().dt.days
    large_gaps = (date_diffs > cfg.MAX_GAP_DAYS).sum()
    if large_gaps / len(df) > cfg.MAX_GAP_RATIO:
        return None

    # 最后日期（未传基准日期时按工作日计算，避免春节/国庆长假误判全库过期）
    last_date = df["日期"].iloc[-1]
    if ref_date is not None:
        days_since = (pd.Timestamp(ref_date).normalize() - last_date.normalize()).days
    else:
        today_d = datetime.date.today()
        last_d = last_date.date()
        days_since = int(np.busday_count(last_d, today_d)) if last_d <= today_d else 0
    if days_since > cfg.MAX_LAST_DAYS:
        return None

    return df



def get_local_latest_date(symbol):
    for path in find_etf_files(symbol):
        d = _csv_last_date_str(path)
        if d:
            return d
    return None


def load_local_data(symbol):
    for path in find_etf_files(symbol):
        try:
            return pd.read_csv(path)
        except Exception as e:
            _log.warning("load_local_data 失败: %s", e, exc_info=True)
    return None


def load_codes_clean(codes):
    """按给定代码列表按需加载并清洗本地 ETF CSV（不读洗全库），返回 {代码: DataFrame}。"""
    targets = {str(c).strip() for c in (codes or []) if str(c).strip()}
    result = {}
    if not targets or not os.path.exists(cfg.ETF_DATA_DIR):
        return result
    for f in sorted(os.listdir(cfg.ETF_DATA_DIR)):
        if not f.endswith(".csv"):
            continue
        code = f[:-4].split("_")[0]
        if code not in targets:
            continue
        path = os.path.join(cfg.ETF_DATA_DIR, f)
        try:
            df = pd.read_csv(path)
            df = clean_data(df)
            if df is None or df.empty:
                continue
            prev = result.get(code)
            if prev is None or (df["日期"].iloc[-1], len(df)) > (prev["日期"].iloc[-1], len(prev)):
                result[code] = df
        except Exception as e:
            _log.warning("load_codes_clean 失败: %s", e, exc_info=True)
    return result


def load_all_clean():
    """加载所有本地数据并清洗，返回 {代码: DataFrame}（同代码多份取末行最新者）"""
    result = {}
    if not os.path.exists(cfg.ETF_DATA_DIR):
        return result
    for f in sorted(os.listdir(cfg.ETF_DATA_DIR)):
        if not f.endswith(".csv"):
            continue
        code = f[:-4].split("_")[0]
        path = os.path.join(cfg.ETF_DATA_DIR, f)
        try:
            df = pd.read_csv(path)
            df = clean_data(df)
            if df is None or df.empty:
                continue
            prev = result.get(code)
            if prev is None or (df["日期"].iloc[-1], len(df)) > (prev["日期"].iloc[-1], len(prev)):
                result[code] = df
        except Exception as e:
            _log.warning("load_all_clean 失败: %s", e, exc_info=True)
    if result:
        # 剔除相对市场最新交易日明显停牌/退市滞后的个别标的
        market_last = max(d["日期"].iloc[-1] for d in result.values())
        result = {
            c: d for c, d in result.items()
            if (market_last - d["日期"].iloc[-1]).days <= cfg.MAX_LAST_DAYS
        }
    return result


def refresh_all_local():
    """
    重新清洗所有本地数据
    合格 → 保存清洗后（标记 ok）
    不合格 → 至少修正断崖，保存原始（标记 raw）
    """
    import pandas as _pd
    if not os.path.exists(cfg.ETF_DATA_DIR):
        return 0, 0, 0, []

    files = [f for f in os.listdir(cfg.ETF_DATA_DIR) if f.endswith(".csv")]
    total = len(files)
    ok = 0
    removed_rows = 0
    bad = []

    for f in files:
        path = os.path.join(cfg.ETF_DATA_DIR, f)
        code = f.split("_")[0]
        try:
            df = _pd.read_csv(path)
            original_len = len(df)

            adj_value = None
            if "复权" in df.columns and len(df) > 0:
                adj_value = df["复权"].iloc[-1]

            cleaned = clean_data(df)
            if cleaned is not None:
                # 合格 → 保存清洗后
                if adj_value is not None:
                    cleaned["复权"] = adj_value
                cleaned["清洗"] = "ok"
                removed = original_len - len(cleaned)
                removed_rows += removed

                from core.atomic_io import atomic_csv
                atomic_csv(cleaned, path)
                ok += 1
            else:
                # 不合格 → 过滤无效价格并修正断崖后保存为 raw
                df2 = df.copy()
                df2["日期"] = _pd.to_datetime(df2["日期"].astype(str).str[:10], errors="coerce")
                df2 = df2.dropna(subset=["日期"]).drop_duplicates(subset="日期", keep="last")
                for col in ("开盘", "最高", "最低", "收盘"):
                    if col in df2.columns:
                        df2[col] = _pd.to_numeric(df2[col], errors="coerce")
                if all(c in df2.columns for c in ("开盘", "最高", "最低", "收盘")):
                    df2 = df2.dropna(subset=["开盘", "最高", "最低", "收盘"])
                    df2 = df2[(df2[["开盘", "最高", "最低", "收盘"]] > 0).all(axis=1)]
                df2 = df2.sort_values("日期").reset_index(drop=True)
                df2 = fix_breaks(df2)
                df2["日期"] = df2["日期"].dt.strftime("%Y-%m-%d")
                if adj_value is not None:
                    df2["复权"] = adj_value
                df2["清洗"] = "raw"

                from core.atomic_io import atomic_csv
                atomic_csv(df2, path)
                bad.append(code)
        except Exception:
            bad.append(code)

    return total, ok, removed_rows, bad



def _break_factors(close, threshold_low=0.6, threshold_high=1.6, max_iter=50):
    """找出价格断崖，返回 [(idx, factor), ...]（升序，idx 为断崖当日位置）

    factor = 断崖当日收盘 / 前一日收盘。份额折算、拆分、除权都会落在阈值外。
    """
    close = pd.to_numeric(pd.Series(close), errors="coerce").reset_index(drop=True)
    cur = close.to_numpy(dtype=float, copy=True)
    out = []
    for _ in range(max_iter):
        prev = np.roll(cur, 1)
        prev[0] = np.nan
        valid = (cur > 0) & (prev > 0) & np.isfinite(cur) & np.isfinite(prev)
        with np.errstate(divide="ignore", invalid="ignore"):
            ratio = np.where(valid, cur / prev, np.nan)
        mask = valid & ((ratio < threshold_low) | (ratio > threshold_high))
        if not mask.any():
            break
        idx = int(np.flatnonzero(mask)[-1])
        if idx <= 0:
            break
        factor = float(cur[idx] / cur[idx - 1])
        if not (np.isfinite(factor) and factor > 0):
            break
        # 只修正前段价格以便继续找更早的断崖；真实数据不动
        cur[:idx] = cur[:idx] * factor
        out.append((idx, factor))
    out.sort(key=lambda x: x[0])
    return out


def split_factors(df, threshold_low=0.6, threshold_high=1.6, price_only=True):
    """把 detect 到的断崖转成「份额折算因子」，用于把折算前口径换算到折算后。

    返回 {日期字符串(YYYY-MM-DD): 累计因子}，含义：
        折算前价格 × 累计因子 ≈ 折算后价格（并建议份额 ÷ 累计因子）
    没有断崖返回 {}。

    price_only=True 时只认可「原始收盘」也同步跳变、且幅度与 收盘 一致 的断崖
    （真实份额折算）。仅有后复权收盘跳变、原始收盘连续的，是分红/复权因子
    切换，交给加法复权处理，不能当折算。
    """
    if df is None or df.empty or "收盘" not in df.columns:
        return {}
    d = df.copy()
    d["日期"] = pd.to_datetime(d["日期"], errors="coerce")
    d = d.dropna(subset=["日期"]).sort_values("日期").reset_index(drop=True)
    if len(d) < 2:
        return {}
    raw = None
    if "原始收盘" in d.columns:
        raw_s = pd.to_numeric(d["原始收盘"], errors="coerce").reset_index(drop=True)
        if raw_s.notna().sum() >= 2:
            raw = raw_s
    close = pd.to_numeric(d["收盘"], errors="coerce").reset_index(drop=True)

    # 优先从「原始收盘」找断崖：份额折算/拆分裸价必跳，分红只动几个百分点。
    # 后复权收盘（akshare 口径）在折算日连续，光看它什么都发现不了。
    if raw is not None:
        breaks = _break_factors(raw.where(raw > 0), threshold_low, threshold_high)
        if not breaks and price_only:
            return {}
    else:
        breaks = _break_factors(close, threshold_low, threshold_high)
    if not breaks:
        return {}

    factors = {idx: fac for idx, fac in breaks}
    if price_only and raw is not None:
        # 复权收盘同方向跳变才可能；反向跳变说明数据错位，不认。
        # 幅度不需要一致：折算日前后分红累计值不变，后复权价只是连续（akshare 口径）。
        c_breaks = dict(_break_factors(close, threshold_low, threshold_high))
        for idx, fac in list(factors.items()):
            cf = c_breaks.get(idx)
            if cf is None:
                continue           # 复权收盘连续（akshare 口径）→ 确实是折算
            same_dir = ((cf < threshold_low) and (fac < threshold_low)) or (
                (cf > threshold_high) and (fac > threshold_high)
            )
            if not same_dir:
                del factors[idx]

    if not factors:
        return {}
    cum = {}
    total = 1.0
    for idx in sorted(factors, reverse=True):
        total *= float(factors[idx])
        cum[str(d["日期"].iloc[idx])[:10]] = total
    return cum


def fix_breaks(df, threshold_low=0.6, threshold_high=1.6):
    """
    修正复权价序列的断崖（份额折算、拆分、复权因子切换造成）

    只缩放开高低收，**绝不动「原始收盘」**：本项目复权口径是加法
    （hfq = 裸价 + 累计分红），原始收盘是真实成交价，任何派生量
    （裸收、止损/目标/保本、前向收益、to_qfq 的 offset）都靠它反推。
    折算前段同时按 1/factor 反向缩放成交量，保持成交额不变。
    """
    if df is None or df.empty or "日期" not in df.columns or "收盘" not in df.columns:
        return df

    df = df.copy()
    df["日期"] = pd.to_datetime(df["日期"], errors="coerce")
    df = df.dropna(subset=["日期"]).sort_values("日期").reset_index(drop=True)
    if len(df) < 2:
        return df

    price_cols = [c for c in ("开盘", "最高", "最低", "收盘") if c in df.columns]
    for col in price_cols:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    if "原始收盘" in df.columns:
        df["原始收盘"] = pd.to_numeric(df["原始收盘"], errors="coerce")

    # 优先按「份额折算」处理：因子取自原始收盘，价格走按行仿射变换
    # 优先：有「原始收盘」时，仅对「收盘」自身仍存在同向断崖的折算日做仿射修补，
    # 保证对已修复数据或 akshare 连续后复权数据反复调用完全幂等。
    # 仿射公式：new = (old - div) * factor + div，其中 div = old_close - raw，
    # 既保留每行各自累计分红，又等比例缩小高低振幅，不虚高 ATR。
    if "原始收盘" in df.columns:
        raw_s = pd.to_numeric(df["原始收盘"], errors="coerce")
        r_breaks = _break_factors(raw_s, threshold_low, threshold_high)
        c_breaks = dict(_break_factors(df["收盘"], threshold_low, threshold_high))
        unfixed = []
        for idx, rf in r_breaks:
            cf = c_breaks.get(idx)
            if cf is None:
                continue
            if (rf < 1.0 and cf < 1.0) or (rf > 1.0 and cf > 1.0):
                unfixed.append((idx, str(df["日期"].iloc[idx])[:10], rf))
        if unfixed:
            unfixed.sort(key=lambda x: x[0], reverse=True)
            cum = 1.0
            fix_splits = {}
            for _idx, day_s, rf in unfixed:
                cum *= rf
                fix_splits[day_s] = cum
            raw_vals = raw_s.to_numpy(dtype=float, copy=True)
            old_close = pd.to_numeric(df["收盘"], errors="coerce").to_numpy(dtype=float, copy=True)
            split_days = np.array(sorted(fix_splits.keys()), dtype="U10")
            split_cum = np.array([float(fix_splits[d]) for d in split_days], dtype=float)
            ok = np.isfinite(split_cum) & (split_cum > 0) & (split_cum != 1.0)
            split_days, split_cum = split_days[ok], split_cum[ok]
            if len(split_days):
                days = df["日期"].astype(str).str[:10].to_numpy()
                pos = np.searchsorted(split_days, days, side="right")
                factor_row = np.ones(len(df), dtype=float)
                has = pos < len(split_days)
                factor_row[has] = split_cum[pos[has]]
                valid_row = (
                    (factor_row != 1.0)
                    & np.isfinite(raw_vals)
                    & (raw_vals > 0)
                    & np.isfinite(old_close)
                )
                if valid_row.any():
                    div = np.zeros(len(df), dtype=float)
                    div[valid_row] = old_close[valid_row] - raw_vals[valid_row]
                    for col in price_cols:
                        vals = pd.to_numeric(df[col], errors="coerce").to_numpy(dtype=float, copy=True)
                        m = valid_row & np.isfinite(vals)
                        vals[m] = (vals[m] - div[m]) * factor_row[m] + div[m]
                        df[col] = vals
                    if "成交量" in df.columns:
                        vol = pd.to_numeric(df["成交量"], errors="coerce").to_numpy(dtype=float, copy=True)
                        mv = valid_row & np.isfinite(vol)
                        vol[mv] = vol[mv] / factor_row[mv]
                        df["成交量"] = vol

    # 没有可识别的份额折算、或仍有非折算断崖时，继续按纯比例修补
    for _ in range(50):
        c = pd.to_numeric(df["收盘"], errors="coerce")
        prev_c = c.shift(1)
        valid = (c > 0) & (prev_c > 0) & np.isfinite(c) & np.isfinite(prev_c)
        ratio = pd.Series(np.nan, index=df.index, dtype=float)
        ratio[valid] = c[valid] / prev_c[valid]
        mask = valid & ((ratio < threshold_low) | (ratio > threshold_high))
        if not mask.any():
            break

        pos = int(np.flatnonzero(mask.to_numpy())[-1])
        if pos <= 0:
            break
        factor = float(c.iloc[pos] / c.iloc[pos - 1])
        if not (np.isfinite(factor) and factor > 0):
            break

        # 断崖前的所有 OHLC 乘以 factor（让整段连续）；原始收盘保持真实成交价
        head = slice(0, pos)
        for col in price_cols:
            vals = pd.to_numeric(df[col], errors="coerce").to_numpy(dtype=float, copy=True)
            vals[head] = vals[head] * factor
            df[col] = vals
        if "成交量" in df.columns and factor != 0:
            vol = pd.to_numeric(df["成交量"], errors="coerce").to_numpy(dtype=float, copy=True)
            vol[head] = vol[head] / factor
            df["成交量"] = vol

    return df


def to_qfq(hfq_df):
    """后复权转前复权"""
    if hfq_df is None or hfq_df.empty:
        return hfq_df
    if "原始收盘" not in hfq_df.columns:
        return hfq_df

    latest_hfq = pd.to_numeric(hfq_df["收盘"].iloc[-1], errors="coerce")
    latest_raw = pd.to_numeric(hfq_df["原始收盘"].iloc[-1], errors="coerce")
    if pd.isna(latest_hfq) or pd.isna(latest_raw) or latest_hfq <= 0 or latest_raw <= 0:
        return hfq_df
    offset = float(latest_hfq) - float(latest_raw)   # 累计分红总额（元），加法口径

    qfq_df = hfq_df.copy()
    for col in ["开盘", "最高", "最低", "收盘"]:
        qfq_df[col] = pd.to_numeric(hfq_df[col], errors="coerce") - offset
    return qfq_df


def get_qfq_display(symbol, hfq_df):
    """
    获取展示用前复权数据（缓存优先，但缓存过期或内容不一致则重算）
    缓存命中条件：最后日期、行数、首末前复权收盘价均与 hfq_df 一致
    """
    cache_dir = os.path.join(cfg.CACHE_DIR, "qfq")
    os.makedirs(cache_dir, exist_ok=True)
    cache_file = os.path.join(cache_dir, f"{symbol}.csv")

    hfq_first = None
    hfq_last = None
    expected_last = None
    expected_first = None
    if hfq_df is not None and not hfq_df.empty:
        hfq_first = str(hfq_df["日期"].iloc[0])[:10]
        hfq_last = str(hfq_df["日期"].iloc[-1])[:10]
        if "原始收盘" in hfq_df.columns:
            try:
                lh = float(hfq_df["收盘"].iloc[-1])
                lr = float(hfq_df["原始收盘"].iloc[-1])
                fh = float(hfq_df["收盘"].iloc[0])
                if lh > 0 and lr > 0 and fh > 0:
                    expected_last = lr
                    expected_first = fh - (lh - lr)
            except (TypeError, ValueError):
                pass
        else:
            try:
                expected_first = float(hfq_df["收盘"].iloc[0])
                expected_last = float(hfq_df["收盘"].iloc[-1])
            except (TypeError, ValueError):
                pass

    # 尝试读缓存
    if os.path.exists(cache_file) and hfq_df is not None and not hfq_df.empty:
        try:
            cached = pd.read_csv(cache_file)
            cache_first = str(cached["日期"].iloc[0])[:10] if not cached.empty else None
            cache_last = str(cached["日期"].iloc[-1])[:10] if not cached.empty else None
            hit = (
                cache_first == hfq_first
                and cache_last == hfq_last
                and len(cached) == len(hfq_df)
            )
            if hit and expected_last is not None:
                c_last = float(cached["收盘"].iloc[-1])
                c_first = float(cached["收盘"].iloc[0])
                hit = abs(c_last - expected_last) < 1e-4 and abs(c_first - expected_first) < 1e-4
            if hit:
                return cached
        except Exception as e:
            _log.warning("get_qfq_display 失败: %s", e, exc_info=True)

    # 重算并原子写盘
    qfq_df = to_qfq(hfq_df)
    try:
        from core.atomic_io import atomic_csv
        atomic_csv(qfq_df, cache_file)
    except Exception as e:
        _log.warning("get_qfq_display 失败: %s", e, exc_info=True)
    return qfq_df



def clean_qfq_cache(keep_codes):
    """清理不在推送列表的前复权缓存"""
    cache_dir = os.path.join(cfg.CACHE_DIR, "qfq")
    if not os.path.exists(cache_dir):
        return
    for f in os.listdir(cache_dir):
        if not f.endswith(".csv"):
            continue
        code = f.replace(".csv", "")
        if code not in keep_codes:
            try:
                os.remove(os.path.join(cache_dir, f))
            except Exception as e:
                _log.debug("clean_qfq_cache 失败: %s", e, exc_info=True)


# ==================== A 股交易日历与目标日期 ====================

def _parse_trade_date(val):
    if val is None or val is pd.NaT:
        return None
    if isinstance(val, datetime.datetime):
        return val.date()
    if isinstance(val, datetime.date):
        return val
    s = str(val).strip()
    if not s:
        return None
    digits = re.sub(r"\D", "", s[:10])
    if len(digits) == 8:
        try:
            return datetime.date(int(digits[:4]), int(digits[4:6]), int(digits[6:8]))
        except ValueError:
            return None
    return None


def _load_akshare_calendar():
    dates = set()
    try:
        if ak is None:
            return dates
        cal_path = os.path.join(os.path.dirname(getattr(ak, "__file__", "") or ""), "file_fold", "calendar.json")
        if os.path.isfile(cal_path):
            with open(cal_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, list):
                for item in raw:
                    d = _parse_trade_date(item)
                    if d is not None:
                        dates.add(d)
    except Exception as e:
        _log.debug("_load_akshare_calendar 失败: %s", e, exc_info=True)
    return dates


def _trade_calendar_cache_file():
    return os.path.join(cfg.CACHE_DIR, "trade_calendar.json")


def _load_cached_calendar():
    dates = set()
    try:
        p = _trade_calendar_cache_file()
        if os.path.isfile(p):
            with open(p, "r", encoding="utf-8") as f:
                raw = json.load(f)
            items = raw.get("dates") if isinstance(raw, dict) else raw
            if isinstance(items, list):
                for item in items:
                    d = _parse_trade_date(item)
                    if d is not None:
                        dates.add(d)
    except Exception as e:
        _log.warning("_load_cached_calendar 失败: %s", e, exc_info=True)
    return dates


def _save_cached_calendar(dates):
    if not dates:
        return
    p = _trade_calendar_cache_file()
    payload = {"dates": [d.strftime("%Y%m%d") for d in sorted(dates)]}
    try:
        from core.atomic_io import atomic_write_json
        atomic_write_json(p, payload, indent=None)
    except Exception as e:
        _log.warning("_save_cached_calendar 失败: %s", e, exc_info=True)


def get_trade_calendar(end_date=None, refresh_online=True):
    """返回升序 A 股交易日列表（优先 akshare 本地日历 + 本地缓存；超期时按需联网补充）。"""
    dates = _load_akshare_calendar() | _load_cached_calendar()
    need_online = refresh_online and (
        not dates or (end_date is not None and end_date > max(dates))
    )
    if need_online:
        try:
            df = _ak(AK_CALENDAR_FUNCS)
            if df is not None and not df.empty and "trade_date" in df.columns:
                online = set()
                for val in df["trade_date"]:
                    d = _parse_trade_date(val)
                    if d is not None:
                        online.add(d)
                if online:
                    dates |= online
                    _save_cached_calendar(dates)
        except Exception as e:
            _log.warning("get_trade_calendar 失败: %s", e, exc_info=True)
    return sorted(dates)


def _weekday_target_date(now):
    today = now.date()
    yesterday = today - datetime.timedelta(days=1)
    if yesterday.weekday() == 5:
        target = yesterday - datetime.timedelta(days=1)
    elif yesterday.weekday() == 6:
        target = yesterday - datetime.timedelta(days=2)
    else:
        target = yesterday
    if now.weekday() < 5 and now.time() >= datetime.time(15, 30):
        target = today
    return target


def get_target_date(now=None, refresh_online=True):
    """按 A 股交易日历与 15:30 收盘边界计算行情目标日期；日历不可覆盖时降级到工作日推断。"""
    now = now or datetime.datetime.now()
    today = now.date()
    fallback = _weekday_target_date(now)
    cal = get_trade_calendar(end_date=today, refresh_online=refresh_online)
    if cal and fallback <= cal[-1]:
        cal_set = set(cal)
        if today in cal_set and now.time() >= datetime.time(15, 30):
            return today
        prior = [d for d in cal if d < today]
        if prior:
            return prior[-1]
    if not cal:
        _log.warning("交易日历为空，降级为工作日推断：%s", fallback)
    else:
        _log.warning("交易日历仅覆盖至 %s，目标日 %s 超出覆盖范围，降级为工作日推断",
                    cal[-1], fallback)
    return fallback
