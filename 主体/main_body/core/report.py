"""
通用展示/推送模块 - 所有策略共用
v1.1: 价格按 0.001 对齐、去掉仓位、补评级、盘中标注、空值显示为 -
"""
import os
import html as _html
import datetime
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP

from config import settings as cfg
from core import data_processor as dp
from core import chart
from core import notifier
from core import pattern_match as pm
from core import buy_point as bp

from core.logging_setup import echo, get_logger as _get_logger
import math
import threading

_log = _get_logger(__name__)

TICK = Decimal("0.001")      # 沪深 ETF 最小报价单位
MIN_HIST_SAMPLES = 30        # 样本低于此数标注参考性弱
_NAME_CACHE = None
_NAME_CACHE_KEY = None
_NAME_CACHE_LOCK = threading.Lock()


def _name_cache_key(etf_dir):
    """缓存键：目录 + 文件名集合 + 每个文件的 mtime_ns/size

    只用目录 mtime 会在文件系统粒度粗/同一时间窗内新增文件时漏刷新（E-35）。
    """
    try:
        files = sorted(f for f in os.listdir(etf_dir) if f.endswith(".csv"))
    except OSError:
        return (etf_dir, ())
    sig = []
    for f in files:
        try:
            st = os.stat(os.path.join(etf_dir, f))
            sig.append((f, st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append((f, None, None))
    return (etf_dir, tuple(sig))


def get_etf_name(code):
    """按 代码_名称.csv 精确拆分并缓存（文件名集合或任一文件 mtime 变化时自动失效）。"""
    global _NAME_CACHE, _NAME_CACHE_KEY
    etf_dir = cfg.ETF_DATA_DIR
    with _NAME_CACHE_LOCK:
        key = _name_cache_key(etf_dir)
        if _NAME_CACHE is None or _NAME_CACHE_KEY != key:
            m = {}
            try:
                files = [f for f in os.listdir(etf_dir) if f.endswith(".csv")]
                files.sort(key=lambda f: os.path.getmtime(os.path.join(etf_dir, f)))
                for f in files:
                    c, _, nm = f[:-4].partition("_")
                    m[c] = nm or c
                _NAME_CACHE = m
                _NAME_CACHE_KEY = key
            except OSError:
                return (_NAME_CACHE or {}).get(code, code)
        return _NAME_CACHE.get(code, code)


def _esc(x):
    return _html.escape(str(x))


def _to_tick(x, mode="half"):
    """对齐到 0.001：up 向上取（止损少亏），down 向下取（目标易成交）"""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    if v != v or v <= 0:
        return None
    rounding = {"up": ROUND_CEILING, "down": ROUND_FLOOR}.get(mode, ROUND_HALF_UP)
    return float(Decimal(str(v)).quantize(TICK, rounding=rounding))


def _fmt_price(x):
    return "-" if x is None else f"{x:.3f}"


def _fmt_dist(x, base):
    if x is None or not base:
        return ""
    return f"{(x / base - 1) * 100:+.2f}%"


ODDS_LABELS = {
    "s1_2atr_stop_4atr_target": "策略1 · 2ATR止损/4ATR目标",
    "s2_atr_clamped_net": "策略2 · 扣双边佣金",
}


def _fmt_odds(x, basis=None):
    """E-53：两套赔率不能混着看，带口径后缀"""
    if x is None:
        return "-"
    txt = f"{x:.2f} : 1"
    label = ODDS_LABELS.get(str(basis or ""))
    return f"{txt}（{label}）" if label else txt


def _fmt_buy_score(x):
    """策略2 没有买点评分（None），显示成 - 而不是 None"""
    return "-" if x is None else str(x)


def _calc_level(r):
    """策略自带 level 优先；否则按 条件数/评分 推导（与 策略1.py 口径一致，不含仓位）"""
    if r.get("level"):
        return r["level"]
    sat, score = r.get("satisfied"), r.get("score")
    if sat is None or score is None:
        return "-"
    if sat >= 7 and score >= 85:
        return "★★★ 极强"
    if sat >= 7:
        return "★★★ 强"
    if sat == 6:
        return "★★ 中"
    return "★ 弱"


def _session_note(now=None):
    """工作日 9:15-15:00 运行时，最后一根日K未收盘"""
    now = now or datetime.datetime.now()
    if now.weekday() >= 5:
        return ""
    if datetime.time(9, 15) <= now.time() < datetime.time(15, 0):
        return "盘中运行：最后一根K线未收盘，信号可能变化"
    return ""


def enrich(r, data_dict, is_watch=False, include_kline=None):
    """补充买点评分、K线（按需生成）、历史匹配（展示价用前复权）"""
    code = r["code"]
    name = get_etf_name(code)
    levels = r.get("levels") or {}
    df = data_dict.get(code)

    hist_stats = None
    if df is not None:
        try:
            hist = pm.analyze_historical(df, top_k=20)
            hist_stats = hist["stats"] if hist else None
        except Exception as e:
            _log.warning("enrich 失败: %s", e, exc_info=True)

    # 买点评分：策略自带 plan 的（策略2）只看新闻/量能，不再叠加“突破点+下影线”评分
    # —— 策略2.py 注释已明示下影线在乖离反转口径下是反向信号，混进来会误导排序。
    has_plan = bool(r.get("plan"))
    if has_plan:
        buy_score, buy_detail = None, {}
    else:
        try:
            buy_score, buy_detail = bp.calc_buy_score(df, hist_stats=hist_stats)
        except Exception:
            buy_score, buy_detail = 0, {}

    # data_processor.to_qfq 按「加法偏移 offset = hfq_last - qfq_last」转前复权，
    # 若用乘法比率缩放，高分红 ETF 的止损/目标距离会被等比压缩失真；这里统一用加法平移。
    offset = 0.0
    ratio = 1.0
    qfq_df = None
    if df is not None and not df.empty:
        try:
            qfq_df = dp.get_qfq_display(code, df)
            if qfq_df is not None and not qfq_df.empty:
                hfq_last = float(df["收盘"].iloc[-1])
                qfq_last = float(qfq_df["收盘"].iloc[-1])
                rp = float(r.get("price") or 0)
                # E-51：策略必须声明口径（raw=裸价/前复权末根，hfq=后复权）。
                # 只在缺失时退回旧的「谁更接近」启发式，避免低分红标的两价几乎相等时随机判。
                basis = str(r.get("price_basis") or "").lower()
                if basis in ("raw", "qfq"):
                    offset = 0.0
                elif basis == "hfq":
                    if math.isfinite(hfq_last) and math.isfinite(qfq_last) and hfq_last > 0 and qfq_last > 0:
                        offset = hfq_last - qfq_last
                        ratio = qfq_last / hfq_last
                elif math.isfinite(hfq_last) and math.isfinite(qfq_last) and hfq_last > 0 and qfq_last > 0:
                    if rp > 0 and abs(rp - qfq_last) > abs(rp - hfq_last):
                        offset = hfq_last - qfq_last
                        ratio = qfq_last / hfq_last
        except Exception:
            qfq_df = df
    if not math.isfinite(offset):
        offset = 0.0
    if not (math.isfinite(ratio) and ratio > 0):
        ratio = 1.0

    kline = ""
    need_kline = (is_watch and PUSH_KLINE_MAX_WATCH > 0) if include_kline is None else bool(include_kline)
    if need_kline and qfq_df is not None:
        try:
            kline = chart.make_kline_html(qfq_df, code, name, days=30, slim=True)
        except Exception as e:
            _log.warning("enrich 失败: %s", e, exc_info=True)

    rp_val = float(r.get("price") or 0)
    raw_stop = float(levels.get("stop_loss") or 0)
    raw_target = float(levels.get("target") or 0)
    price = _to_tick(rp_val - offset) if rp_val > 0 else None
    stop = _to_tick(raw_stop - offset, "up") if raw_stop > 0 else None
    target = _to_tick(raw_target - offset, "down") if raw_target > 0 else None

    # 赔率：策略已给（策略2 的 levels.odds 是「扣双边佣金后」的净赔率）就优先用，
    # 只有策略没给时才退回按展示价差估算，避免把手续费抹掉后虚高。
    odds = None
    try:
        if levels.get("odds") is not None:
            odds = float(levels["odds"])
    except (TypeError, ValueError):
        odds = None
    if odds is None and price and stop and target and price > stop:
        odds = (target - price) / (price - stop)

    result = {
        "code": code, "name": name,
        "buy_score": buy_score, "buy_detail": buy_detail,
        "kline": kline,
        "price": price, "stop_loss": stop, "target_price": target,
        # 展示价口径固定为前复权（与 K 线一致）；来源口径留在 price_basis 供排查
        "price_basis": "qfq", "source_basis": r.get("price_basis") or "hfq",
        "qfq_offset": round(offset, 6),
        "qfq_ratio": ratio,
        "odds": odds,
        "odds_basis": levels.get("odds_basis") or r.get("odds_basis"),
        "extra_info": r.get("extra_info", ""),
        "hist_stats": hist_stats,
    }

    if not is_watch:
        # 策略2 用 gate（6 门），旧策略用 conditions（7 条）；按实际来源取总数
        conds = r.get("gate") or r.get("conditions")
        result.update({
            "score": r.get("score", 0) or 0,
            "satisfied": r.get("satisfied", 0) or 0,
            "cond_total": len(conds) if isinstance(conds, dict) and conds else 7,
            "level": _calc_level(r),
            "risk_level": levels.get("risk_level", "?"),
        })

    return result


def _hist_table_html(hist_stats):
    if not hist_stats:
        return ""
    th = 'style="padding:5px;color:#aaa;"'
    h = ['<p style="color:#fff;font-weight:bold;">历史相似表现</p>',
         '<table style="font-size:12px;color:#fff;border-collapse:collapse;width:100%;">',
         f'<tr><th {th}>周期</th><th {th}>样本</th><th {th}>胜率</th><th {th}>平均</th><th {th}>中位</th></tr>']
    weak = False
    for fd, st in hist_stats.items():
        n = st.get("count", 0)
        weak = weak or n < MIN_HIST_SAMPLES
        avg = st.get("avg_return", 0)
        med = st.get("median_return", 0)
        ca = "#ff4040" if avg > 0 else "#00e676"
        cm = "#ff4040" if med > 0 else "#00e676"
        h.append(f'<tr><td style="padding:5px;">{fd}天</td>'
                 f'<td style="padding:5px;">{n}</td>'
                 f'<td style="padding:5px;">{st.get("win_rate", 0) * 100:.0f}%</td>'
                 f'<td style="padding:5px;color:{ca};">{avg * 100:+.2f}%</td>'
                 f'<td style="padding:5px;color:{cm};">{med * 100:+.2f}%</td></tr>')
    h.append('</table>')
    if weak:
        h.append(f'<p style="color:#888;font-size:11px;">样本少于 {MIN_HIST_SAMPLES}，参考性弱</p>')
    return "".join(h)


def _buy_detail_str(buy_detail):
    if not buy_detail:
        return ""
    return "　".join(f"{k} {v}" for k, v in buy_detail.items())


def _price_table_html(s):
    p = s.get("price")
    tdl = 'style="padding:5px;color:#aaa;"'
    rows = [
        ("当前价", _fmt_price(p), "#fff"),
        ("止损价", f'{_fmt_price(s.get("stop_loss"))} {_fmt_dist(s.get("stop_loss"), p)}'.strip(), "#00e676"),
        ("抛出价", f'{_fmt_price(s.get("target_price"))} {_fmt_dist(s.get("target_price"), p)}'.strip(), "#ff4040"),
        ("赔率", _fmt_odds(s.get("odds"), s.get("odds_basis")), "#fff"),
    ]
    h = ['<table style="font-size:13px;color:#fff;background:#000;border-collapse:collapse;width:100%;">']
    for k, v, c in rows:
        h.append(f'<tr><td {tdl}>{k}</td>'
                 f'<td style="padding:5px;text-align:right;color:{c};font-weight:bold;">{v}</td></tr>')
    h.append('</table>')
    return "".join(h)


def _card_html(s, is_watch, show_kline=True, compact=False):
    if compact:
        return (
            f'<p style="margin:6px 0;color:#fff;">'
            f'<b>{s["code"]}</b> {_esc(s["name"])}　'
            f'评分 {s.get("score", 0):.0f}　'
            f'条件 {s.get("satisfied", 0)}/{s.get("cond_total", 7)}　'
            f'{_esc(s.get("risk_level", ""))}'
            f'</p>'
        )
    h = [f'<h3 style="color:#fff;">{s["code"]} {_esc(s["name"])}</h3>']
    buy_txt = _fmt_buy_score(s.get("buy_score"))
    if is_watch:
        h.append(f'<p style="color:#ff4040;font-weight:bold;">买点评分 {buy_txt}</p>')
    else:
        h.append(f'<p>{_esc(s.get("level", "-"))}　评分 {s.get("score", 0):.1f}　'
                 f'条件 {s.get("satisfied", 0)}/{s.get("cond_total", 7)}<br>'
                 f'风险 {_esc(s.get("risk_level", "?"))}　买点评分 {buy_txt}</p>')
    if s.get("extra_info"):
        h.append(f'<p style="color:#ffcc00;font-size:12px;">{_esc(s["extra_info"])}</p>')
    if show_kline and s.get("kline"):
        h.append(s["kline"])
    d = _buy_detail_str(s.get("buy_detail"))
    if d:
        h.append(f'<p style="color:#aaa;font-size:12px;">{_esc(d)}</p>')
    h.append(_price_table_html(s))
    h.append(_hist_table_html(s.get("hist_stats")))
    h.append('<hr style="border-top:1px solid #333;">')
    return "".join(h)


PUSH_MAX_CHARS = 18500
PUSH_KLINE_MAX_WATCH = 0


def _build_push_html(strategy_name, watch_pool, rec_pool, market_senti, market_score, with_kline=True):
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    h = ['<div style="font-family:sans-serif;font-size:14px;background:#000;color:#fff;padding:12px;">',
         f'<h2 style="color:#fff;">{_esc(strategy_name)}</h2>',
         f'<div style="color:#aaa;font-size:12px;">{now}</div>']
    note = _session_note()
    if note:
        h.append(f'<p style="color:#ffcc00;font-weight:bold;">⚠ {note}</p>')
    h.append(f'<p>市场情绪 {market_senti:.0f}/100　市场评分 {market_score:.0f}/100</p>')
    h.append('<hr style="border-top:1px solid #333;">')

    if watch_pool:
        h.append('<h2 style="color:#ff4040;font-size:22px;font-weight:bold;">🔴 观察池</h2>')
        for idx, s in enumerate(watch_pool):
            h.append(_card_html(s, True, show_kline=(with_kline and idx < PUSH_KLINE_MAX_WATCH), compact=False))

    h.append('<h2 style="color:#40c4ff;font-size:22px;font-weight:bold;">🔵 推荐池</h2>')
    if not rec_pool:
        h.append('<p>今日无推荐</p>')
    else:
        for s in rec_pool:
            h.append(_card_html(s, False, show_kline=False, compact=False))

    h.append('</div>')
    html = "".join(h)
    return html


def build_push_html(strategy_name, watch_pool, rec_pool, market_senti, market_score):
    """Build the push body. Keep every card; drop kline SVGs before cutting text."""
    html = _build_push_html(strategy_name, watch_pool, rec_pool, market_senti, market_score, True)
    if len(html) > PUSH_MAX_CHARS:
        html = _build_push_html(strategy_name, watch_pool, rec_pool, market_senti, market_score, False)
    echo("[push] html=%d chars, svg=%d, limit=%d" % (len(html), html.count("<svg"), PUSH_MAX_CHARS))
    if len(html) > PUSH_MAX_CHARS:
        # 别在标签中间硬切：退到最近一个闭合标签，再补上外层 div
        cut = html.rfind("</", 0, PUSH_MAX_CHARS)
        if cut > 0:
            end = html.find(">", cut)
            cut = end + 1 if end > 0 else PUSH_MAX_CHARS
        else:
            cut = PUSH_MAX_CHARS
        html = html[:cut] + "</div>"
    return html


def _print_prices(s):
    p = s.get("price")
    print(f"    当前 {_fmt_price(p)}"
          f"  止损 {_fmt_price(s.get('stop_loss'))} {_fmt_dist(s.get('stop_loss'), p)}"
          f"  抛出 {_fmt_price(s.get('target_price'))} {_fmt_dist(s.get('target_price'), p)}"
          f"  赔率 {_fmt_odds(s.get('odds'), s.get('odds_basis'))}")


def _print_hist(hist_stats):
    if not hist_stats:
        return
    for fd, st in hist_stats.items():
        n = st.get("count", 0)
        weak = "  (样本少，参考性弱)" if n < MIN_HIST_SAMPLES else ""
        print(f"    {fd}天: 样本{n}  胜率{st.get('win_rate', 0) * 100:.0f}%"
              f"  平均{st.get('avg_return', 0) * 100:+.2f}%"
              f"  中位{st.get('median_return', 0) * 100:+.2f}%{weak}")


def print_pools(strategy_name, watch_pool, rec_pool):
    note = _session_note()
    if note:
        print(f"⚠ {note}\n")

    if watch_pool:
        print("=" * 70)
        print("🔴 观察池")
        print("=" * 70)
        for s in watch_pool:
            print(f"  {s['code']} {s['name']}")
            print(f"    买点评分 {_fmt_buy_score(s.get('buy_score'))}  {s.get('extra_info', '')}")
            _print_prices(s)
            for k, v in (s.get("buy_detail") or {}).items():
                print(f"      {k}: {v}")
            _print_hist(s.get("hist_stats"))
            print()

    print("=" * 70)
    print("🔵 推荐池")
    print("=" * 70)
    if not rec_pool:
        print("  今日无推荐")
        return
    for s in rec_pool:
        print(f"  {s['code']} {s['name']}")
        print(f"    {s.get('level', '-')}  评分 {s.get('score', 0):.1f}"
              f"  条件 {s.get('satisfied', 0)}/{s.get('cond_total', 7)}")
        print(f"    风险 {s.get('risk_level', '?')}  买点评分 {_fmt_buy_score(s.get('buy_score'))}")
        _print_prices(s)
        if s.get("extra_info"):
            print(f"    {s['extra_info']}")
        _print_hist(s.get("hist_stats"))
        print()


def _kline_rows(df_hfq, code, days):
    """把后复权行情转成面板用的前复权 K 线行（E-66：从 save_push_cache 内层函数抽出）"""
    try:
        import pandas as pd
        from core import data_processor as _dp
        qfq = _dp.get_qfq_display(code, df_hfq)
        if qfq is None or len(qfq) < 2:
            return []
        df = qfq.copy()
        df["日期"] = pd.to_datetime(df["日期"], errors="coerce")
        df = df.dropna(subset=["日期"]).sort_values("日期").reset_index(drop=True)
        # pandas 3：DatetimeIndex.weekday 触发 Pandas4Warning，用 day_of_week（Monday=0）
        df = df[df["日期"].dt.day_of_week < 5].reset_index(drop=True)
        df["MA5"] = df["收盘"].rolling(5).mean()
        df["MA10"] = df["收盘"].rolling(10).mean()
        df["MA20"] = df["收盘"].rolling(20).mean()
        out = []
        for _, r in df.tail(days).iterrows():
            # 每行单独取一次，避免循环闭包捕获行变量（ruff B023）
            row = r.to_dict()
            def _f(k, _row=row):
                v = _row[k]
                if pd.isna(v):
                    return None
                fv = float(v)
                return fv if math.isfinite(fv) else None
            out.append({"d": r["日期"].strftime("%Y-%m-%d"),
                        "o": _f("开盘"), "h": _f("最高"),
                        "l": _f("最低"), "c": _f("收盘"),
                        "m5": _f("MA5"), "m10": _f("MA10"),
                        "m20": _f("MA20")})
        return out
    except Exception as e:
        _log.warning("_kline_rows 失败 %s: %s", code, e, exc_info=True)
        return []


def save_push_cache(strategy_name, watch_pool, rec_pool, senti, score,
                    data_dict=None, days=30):
    """保存上次推送缓存（含K线数据），供面板"推送信息"视图读取"""
    import os as _os
    import json as _json
    import datetime as _dt
    try:
        from config import settings as cfg
        cache_dir = getattr(cfg, "CACHE_DIR", None) or _os.path.join(
            getattr(cfg, "DATA_DIR", "data"), "cache")
        _os.makedirs(cache_dir, exist_ok=True)
        cache_file = _os.path.join(cache_dir, "last_push.json")

        def _kline_data(code):
            if data_dict is None or code not in data_dict:
                return []
            return _kline_rows(data_dict[code], code, days)

        def _clean(s):
            out = {}
            for k, v in s.items():
                if k == "kline":
                    continue
                if isinstance(v, (str, int, float, bool, type(None))):
                    out[k] = v
                elif isinstance(v, dict):
                    try:
                        if k == "hist_stats":
                            # JSON 会把 int 键变成字符串，落盘前统一成 str，
                            # 免得面板回读后 hist_stats[10] KeyError
                            v = {str(kk): vv for kk, vv in v.items()}
                        _json.dumps(v, ensure_ascii=False)
                        out[k] = v
                    except Exception as e:
                        _log.warning("_clean 失败: %s", e, exc_info=True)
                elif isinstance(v, list):
                    try:
                        _json.dumps(v, ensure_ascii=False)
                        out[k] = v
                    except Exception as e:
                        _log.warning("_clean 失败: %s", e, exc_info=True)
            out["kline_data"] = _kline_data(s.get("code"))
            return out

        payload = {
            "time": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "strategy": strategy_name,
            "senti": float(senti),
            "score": float(score),
            "watch": [_clean(s) for s in watch_pool],
            "rec": [_clean(s) for s in rec_pool],
        }
        from core.atomic_io import atomic_write_json
        atomic_write_json(cache_file, payload, indent=2)
        echo("  [cache] 已存: " + cache_file)
        return True
    except Exception as e:
        echo("  [cache] 保存失败: " + str(e), "warning")
        return False


def push(strategy_name, watch_pool, rec_pool, market_senti, market_score):
    """推送到微信；返回 (success, msg)，供脚本判断跑批是否成功"""
    echo("推送中...")
    try:
        html = build_push_html(strategy_name, watch_pool, rec_pool, market_senti, market_score)
        tag = " [盘中]" if _session_note() else ""
        title = f"{strategy_name}{tag} " + datetime.datetime.now().strftime("%m-%d %H:%M")
        success, msg = notifier.send_pushplus_html(html, title=title)
        echo("✅ 推送成功" if success else f"❌ {msg}", "info" if success else "error")
        return success, msg
    except Exception as e:
        echo(f"❌ 推送异常: {e}", "error")
        return False, str(e)
