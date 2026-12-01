"""
回测引擎 - 策略2（均线乖离率反转）可复现回测

设计
----
1. 面板：data/ETF/*.csv 拼成 date x code 的宽表（开高低收量 + 原始收盘）
2. 信号：逐标的向量化计算。t 日收盘决策 → t+1 开盘执行，严格无未来函数
3. 撮合：逐日组合模拟。单持仓、100 份整数倍、双边佣金（万1，最低 5 元）
        ETF 免印花税，所以只算佣金
4. 离场：ATR 止损 / MA20 止盈 / 时间止损 / 保本上移（四个条件先到先执行）
5. 输出：逐笔明细 + 日净值 + 绩效指标 + 参数扫描

口径与偏差声明
--------------
- 全程在后复权（hfq）价格空间内计算，收益率连续可比。
  份数按复权价折算，只影响"最低 5 元佣金"的粒度，不影响收益方向。
- 交易日历取所有标的日期并集。
- 标的池是"今日成交额前 300"，回溯历史存在幸存者偏差，绝对收益偏乐观；
  本引擎用于**策略间相对比较与参数稳健性检验**，不作为绝对收益预测。

用法
----
    python -m core.backtest                      # 全池回测
    python -m core.backtest --start 2020-01-01
    python -m core.backtest --sweep              # 参数扫描
    python -m core.backtest --json out/bt.json   # 导出明细
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import os
import sys
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from config import settings as cfg
from core import strategy2 as s2

TICK = s2.TICK
TRADING_DAYS = 252
REQUIRED = ["日期", "开盘", "最高", "最低", "收盘", "成交量"]


# ==================================================================== 参数

@dataclass
class Params:
    capital: float = 3000.0
    commission_rate: float = 0.0001     # 佣金万1
    min_commission: float = 5.0         # 单边最低 5 元
    slippage_bps: float = 0.0           # 单边滑点（基点）

    gate_pct: float = 5.0               # 乖离率分位上限
    dev_window: int = 250               # 分位窗口
    # 止损/保本/时间止损/容差/赔率默认跟随策略2 常量（同一口径）；只有做参数扫描时才显式覆盖
    stop_atr: float | None = None        # None = strategy2.STOP_ATR
    be_atr: float | None = None          # None = strategy2.BE_ATR
    time_stop_days: int | None = None    # None = strategy2.TIME_STOP_DAYS
    shrink_tol: float | None = None      # None = strategy2.SHRINK_TOL
    min_odds: float | None = None        # None = strategy2.MIN_ODDS
    target_mode: str = "fixed"          # fixed=入场锁定MA20 | trailing=每日MA20
    min_bars: int = 260                 # 至少多少根K线才参与

    def __post_init__(self):
        if self.stop_atr is None:
            self.stop_atr = s2.STOP_ATR
        if self.be_atr is None:
            self.be_atr = s2.BE_ATR
        if self.time_stop_days is None:
            self.time_stop_days = s2.TIME_STOP_DAYS
        if self.shrink_tol is None:
            self.shrink_tol = s2.SHRINK_TOL
        if self.min_odds is None:
            self.min_odds = s2.MIN_ODDS

    start: str | None = None
    end: str | None = None
    exclude_raw: bool = True            # 排除清洗标记为 raw 的文件


@dataclass
class Trade:
    code: str
    entry_date: pd.Timestamp
    entry_price: float
    shares: int
    exit_date: pd.Timestamp = None
    exit_price: float = 0.0
    reason: str = ""
    hold_days: int = 0
    buy_fee: float = 0.0
    sell_fee: float = 0.0
    pnl: float = 0.0
    ret: float = 0.0

    def close(self, exit_date, exit_price, reason, hold_days, params):
        self.exit_date = exit_date
        self.exit_price = float(exit_price)
        self.reason = reason
        self.hold_days = hold_days
        self.sell_fee = _fee(self.shares * self.exit_price, params)
        gross = (self.exit_price - self.entry_price) * self.shares
        self.pnl = gross - self.buy_fee - self.sell_fee
        cost = self.entry_price * self.shares + self.buy_fee
        self.ret = self.pnl / cost if cost else 0.0


def _fee(amount: float, p: Params) -> float:
    if amount <= 0:
        return 0.0
    return max(amount * p.commission_rate, p.min_commission)


# ==================================================================== 面板

@dataclass
class Panel:
    open: pd.DataFrame
    high: pd.DataFrame
    low: pd.DataFrame
    close: pd.DataFrame
    volume: pd.DataFrame
    raw: pd.DataFrame | None = None
    meta: dict = field(default_factory=dict)

    @property
    def dates(self) -> pd.DatetimeIndex:
        return self.close.index

    @property
    def codes(self) -> list:
        return list(self.close.columns)


def load_panel(data_dir: str | None = None, p: Params | None = None) -> Panel:
    """读取 data/ETF/*.csv，拼成面板"""
    p = p or Params()
    data_dir = data_dir or cfg.ETF_DATA_DIR
    files = sorted(glob.glob(os.path.join(data_dir, "*.csv")))
    if not files:
        raise FileNotFoundError(f"没有找到数据文件: {data_dir}")

    selected = {}
    skipped_raw, skipped_bad = 0, []
    for path in files:
        code = os.path.basename(path)[:-4].split("_")[0]
        try:
            df = pd.read_csv(path)
        except Exception:
            skipped_bad.append(code)
            continue
        if df.empty or not all(c in df.columns for c in REQUIRED):
            skipped_bad.append(code)
            continue
        if p.exclude_raw and "清洗" in df.columns:
            if str(df["清洗"].iloc[-1]).lower() == "raw":
                skipped_raw += 1
                continue
        df = df[REQUIRED + (["原始收盘"] if "原始收盘" in df.columns else [])].copy()
        df["日期"] = pd.to_datetime(df["日期"].astype(str).str[:10], errors="coerce")
        df = df.dropna(subset=["日期"]).drop_duplicates("日期").sort_values("日期")
        if df.empty:
            skipped_bad.append(code)
            continue
        df["代码"] = code
        key = (df["日期"].iloc[-1], os.path.getmtime(path))
        prev = selected.get(code)
        if prev is None or key > prev[0]:
            selected[code] = (key, df)

    frames = [v[1] for _, v in sorted(selected.items())]

    if not frames:
        raise RuntimeError("没有任何可用数据文件")

    long = pd.concat(frames, ignore_index=True)
    long["日期"] = pd.to_datetime(long["日期"])

    def _pivot(col):
        return long.pivot_table(index="日期", columns="代码", values=col, aggfunc="last").sort_index()

    panel = Panel(
        open=_pivot("开盘"), high=_pivot("最高"), low=_pivot("最低"),
        close=_pivot("收盘"), volume=_pivot("成交量"),
        raw=_pivot("原始收盘") if "原始收盘" in long.columns else None,
    )
    panel.meta = {
        "files": len(files), "used": len(frames),
        "skipped_raw": skipped_raw, "skipped_bad": skipped_bad,
        "date_min": str(panel.dates.min().date()), "date_max": str(panel.dates.max().date()),
    }
    return panel


# ==================================================================== 指标

def _atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    hl = df["最高"] - df["最低"]
    hc = (df["最高"] - df["收盘"].shift(1)).abs()
    lc = (df["最低"] - df["收盘"].shift(1)).abs()
    tr = pd.concat([hl, hc, lc], axis=1).max(axis=1)
    return tr.rolling(n).mean()


def build_signals(panel: Panel, p: Params) -> pd.DataFrame:
    """
    逐标的向量化生成信号（t 日收盘条件，t+1 开盘执行）
    返回长表: date, code, ma20, atr, dev, pct, odds_ref
    """
    rows = []
    for code in panel.codes:
        close = panel.close[code].dropna()
        if len(close) < p.min_bars:
            continue
        df = pd.DataFrame({
            "收盘": close,
            "最高": panel.high[code].reindex(close.index),
            "最低": panel.low[code].reindex(close.index),
        })
        ma5 = df["收盘"].rolling(5).mean()
        ma20 = df["收盘"].rolling(20).mean()
        atr = _atr(df, 14)

        dev = (ma5 - ma20) / ma20 * 100
        pct = dev.rolling(p.dev_window, min_periods=p.dev_window).rank(pct=True) * 100

        cond = (
            (dev < 0)
            & (pct <= p.gate_pct)
            & (dev - dev.shift(1) > -p.shrink_tol)
            & (ma20 > df["收盘"])          # MA20 在现价上方（有回归空间）
            & (atr > 0)
            & ma20.notna()
            & pct.notna()
        )
        # 至少经历过 min_bars 根K线（第 min_bars 根索引为 min_bars - 1）
        if p.min_bars > 1:
            cond.iloc[:p.min_bars - 1] = False

        sel = cond[cond].index
        if len(sel) == 0:
            continue

        # 卖点与 strategy2.make_plan 同一口径（stop 夹在 3%~6%、目标封顶 8%、赔率≥min_odds）
        levels = []
        for d_ in sel:
            px_v = float(df["收盘"][d_])
            lv = s2.plan_levels(px_v, float(atr[d_]), float(ma20[d_]),
                                stop_atr=p.stop_atr, be_atr=p.be_atr)
            if lv is not None and p.min_odds > 0:
                sh = int(p.capital // (px_v * 100)) * 100
                while sh >= 100 and (px_v * sh + _fee(px_v * sh, p)) > p.capital + 1e-9:
                    sh -= 100
                if sh >= 100:
                    bf = _fee(px_v * sh, p)
                    win = (lv["target"] - px_v) * sh - bf - _fee(lv["target"] * sh, p)
                    loss = (px_v - lv["stop"]) * sh + bf + _fee(lv["stop"] * sh, p)
                    odds_v = win / loss if loss > 0 else 0.0
                else:
                    loss_d = px_v - lv["stop"]
                    odds_v = (lv["target"] - px_v) / loss_d if loss_d > 0 else 0.0
                if odds_v < p.min_odds:
                    lv = None
            levels.append(lv)
        keep = [i for i, lv in enumerate(levels) if lv is not None]
        if not keep:
            continue
        sel = sel[keep]
        levels = [levels[i] for i in keep]

        stop_dist = np.array([lv["stop_dist"] for lv in levels], dtype=float)
        odds_ref = (ma20.loc[sel].to_numpy() - df["收盘"].loc[sel].to_numpy()) / np.where(
            stop_dist > 0, stop_dist, np.nan)
        rows.append(pd.DataFrame({
            "date": sel, "code": code,
            "ma20": ma20.loc[sel].values,
            "atr": atr.loc[sel].values,
            "dev": dev.loc[sel].values,
            "pct": pct.loc[sel].values,
            "odds_ref": odds_ref,
            "stop": [lv["stop"] for lv in levels],
            "target": [lv["target"] for lv in levels],
            "be_trigger": [lv["be_trigger"] for lv in levels],
        }))

    if not rows:
        return pd.DataFrame(columns=["date", "code", "ma20", "atr", "dev", "pct", "odds_ref",
                                     "stop", "target", "be_trigger"])
    sig = pd.concat(rows, ignore_index=True)
    return sig.sort_values(["date", "odds_ref"], ascending=[True, False]).reset_index(drop=True)


# ==================================================================== 撮合

@dataclass
class Position:
    code: str
    entry_date: pd.Timestamp
    entry_price: float
    shares: int
    atr0: float
    stop: float
    target: float
    be_trigger: float
    be_price: float
    buy_fee: float
    bars_held: int = 0
    be_moved: bool = False
    last_close: float = float("nan")


def _round_tick(x: float) -> float:
    return math.ceil(x / TICK - 1e-9) * TICK


def _px(mat, code, d):
    """取某日某代码的价格；缺失/停牌返回 NaN"""
    try:
        v = mat.at[d, code]
    except KeyError:
        return np.nan
    return float(v) if pd.notna(v) else np.nan


def _open_position(pending, d, px, shares, buy_fee, p):
    """按买前锁定的计划建仓（E-32：stop/target/be 与 make_plan 完全同源）"""
    return Position(
        code=pending["code"], entry_date=d, entry_price=px, shares=shares,
        atr0=pending["atr"], stop=pending["stop"], target=pending["target"],
        be_trigger=pending["be_trigger"],
        be_price=round(s2.breakeven_price(px, shares, lambda a: _fee(a, p)), 3),
        buy_fee=buy_fee,
    )


def _try_enter(pending, d, mats, cash, p, slip):
    """开盘挂单成交：返回 (Position|None, cash, 用掉多少现金)

    放弃规则（E-33）：次日开盘 >= 目标价本该放弃买入；回测在这里是唯一执行点，
    持仓台账/前向验证改为「标记放弃 + 告警」，三处口径一致。
    """
    open_m, high_m, low_m = mats[0], mats[1], mats[2]
    code = pending["code"]
    o = _px(open_m, code, d)
    hi = _px(high_m, code, d)
    lo = _px(low_m, code, d)
    valid_bar = not (np.isnan(o) or np.isnan(hi) or np.isnan(lo)) and o > 0
    # 停牌：开盘无价或一字板（高=低=开）视为买不进
    if not valid_bar or (hi == lo == o):
        return None, cash, 0.0
    if not (o < pending["target"]):
        return None, cash, 0.0           # 次日开盘已达到目标 → 放弃买入

    px = o * (1 + slip)
    shares = int(cash // (px * 100)) * 100
    while shares >= 100 and (px * shares + _fee(px * shares, p)) > cash + 1e-9:
        shares -= 100
    if shares < 100:
        return None, cash, 0.0
    amt = px * shares
    fee = _fee(amt, p)
    if amt + fee > cash + 1e-9:
        return None, cash, 0.0
    pos = _open_position(pending, d, px, shares, fee, p)
    return pos, cash - amt - fee, amt + fee


def _apply_exit_rules(pos, d, mats, p, slip, ma20_prev_by_code):
    """持仓离场判定 + 保本/移动止盈上移（返回 (exit_px, reason) 或 (None, ""))"""
    open_m, high_m, low_m, close_m = mats
    code = pos.code
    o = _px(open_m, code, d)
    hi = _px(high_m, code, d)
    lo = _px(low_m, code, d)
    c = _px(close_m, code, d)

    # 保本上移：用「上一交易日收盘」判定，避免当日收盘前偷看；且仅在保本价低于目标价时启用
    if (not pos.be_moved and not np.isnan(pos.last_close)
            and pos.last_close >= pos.be_trigger and pos.be_price < pos.target):
        pos.stop = max(pos.stop, pos.be_price)
        pos.be_moved = True
    # 移动止盈：目标价随上一交易日 MA20 上移，避免当日收盘价未来函数
    if p.target_mode == "trailing":
        s_ma20 = ma20_prev_by_code.get(code)
        m20 = s_ma20.get(d, np.nan) if s_ma20 is not None else np.nan
        if pd.notna(m20) and float(m20) > pos.target:
            pos.target = float(m20)

    exit_px, reason = None, ""
    # 止损：跳空低开按开盘价，否则按止损价
    if not np.isnan(o) and o <= pos.stop:
        exit_px, reason = o * (1 - slip), "stop_gap"
    elif not np.isnan(lo) and lo <= pos.stop:
        exit_px, reason = pos.stop * (1 - slip), "stop"
    # 止盈：触及目标价按目标价成交
    elif not np.isnan(hi) and hi >= pos.target:
        exit_px, reason = pos.target * (1 - slip), "target"
    # 时间止损：收盘价
    elif pos.bars_held >= p.time_stop_days and not np.isnan(c):
        exit_px, reason = c * (1 - slip), "time"
    return exit_px, reason


def _pending_from_signal(row, d, close_m, p):
    """今日信号 → 明日挂单（E-32：stop/target/be 走 strategy2.plan_levels 同一口径）"""
    if "stop" in row.index and pd.notna(row.get("stop")):
        return {"target": float(row["target"]), "stop": float(row["stop"]),
                "be_trigger": float(row["be_trigger"])}
    # 兼容外部手工构造的信号表（只有 ma20/atr）：按同一口径补卖点
    ref_px = _px(close_m, row["code"], d)
    if not (ref_px > 0):
        ref_px = float(row["ma20"])
    lv = s2.plan_levels(ref_px, float(row["atr"]), float(row["ma20"]),
                        stop_atr=p.stop_atr, be_atr=p.be_atr)
    if lv is None:
        target = float(row["ma20"])
        # 卖点不可算（target<=price）时沿用旧口径，保证回测仍可跑
        stop_dist = p.stop_atr * float(row["atr"])
        lv = {"stop": round(ref_px - stop_dist, 3),
              "be_trigger": ref_px + p.be_atr * float(row["atr"])}
    else:
        target = float(lv["target"])
    return {"target": target, "stop": lv["stop"], "be_trigger": lv["be_trigger"]}


def run(panel: Panel, sig: pd.DataFrame, p: Params, verbose: bool = False) -> dict:
    """逐日组合回测，返回 {trades, equity, metrics, params}

    E-66：原 272 行单体循环拆成 _try_enter/_apply_exit_rules/_pending_from_signal，
    撮合顺序与成交价口径保持不变（挂单 → 离场 → 收盘估值 → 新信号）。
    """
    dates = panel.dates
    if p.start:
        dates = dates[dates >= pd.Timestamp(p.start)]
    if p.end:
        dates = dates[dates <= pd.Timestamp(p.end)]
    if len(dates) == 0:
        raise ValueError("回测区间内没有交易日")

    sig = sig[(sig["date"] >= dates[0]) & (sig["date"] <= dates[-1])]
    by_date: dict[pd.Timestamp, pd.DataFrame] = {
        d: g for d, g in sig.groupby("date")
    }

    cash = float(p.capital)
    pos: Position | None = None
    pending: dict | None = None
    trades: list[Trade] = []
    equity_idx, equity_val = [], []
    slip = p.slippage_bps / 10000.0

    open_m, high_m, low_m, close_m = panel.open, panel.high, panel.low, panel.close
    mats = (open_m, high_m, low_m, close_m)
    # 移动止盈用「前一个有效交易日收盘的 MA20」，避免用当日收盘偷看未来（并跳过联合日历停牌 NaN）
    ma20_prev_by_code = {
        c: close_m[c].dropna().rolling(20).mean().shift(1)
        for c in panel.codes
    } if p.target_mode == "trailing" else {}

    for d in dates:
        # ---------- 1. 先执行挂单（昨收信号 → 今开盘买入）----------
        if pending is not None and pos is None:
            pos, cash, _spent = _try_enter(pending, d, mats, cash, p, slip)
            pending = None

        # ---------- 2. 持仓离场判定 ----------
        if pos is not None:
            pos.bars_held += 1
            exit_px, reason = _apply_exit_rules(pos, d, mats, p, slip, ma20_prev_by_code)
            if exit_px is not None:
                t = Trade(code=pos.code, entry_date=pos.entry_date, entry_price=pos.entry_price,
                          shares=pos.shares, buy_fee=pos.buy_fee)
                t.close(d, exit_px, reason, pos.bars_held, p)
                trades.append(t)
                cash += pos.shares * exit_px - t.sell_fee
                pos = None

        # ---------- 3. 今日信号 → 明日挂单 ----------
        if pos is None and pending is None and d in by_date:
            cand = by_date[d]
            if len(cand):
                row = cand.iloc[0]
                pend = _pending_from_signal(row, d, close_m, p)
                pending = {"code": row["code"], "atr": float(row["atr"]),
                           "sig_date": d, **pend}

        # ---------- 4. 收盘估值 ----------
        eq = cash
        if pos is not None:
            c = _px(close_m, pos.code, d)
            if np.isnan(c):
                c = pos.entry_price
            else:
                pos.last_close = c
            eq += pos.shares * c
        equity_idx.append(d)
        equity_val.append(eq)

    # 强制平仓
    if pos is not None:
        d = dates[-1]
        c = _px(close_m, pos.code, d)
        if np.isnan(c):
            c = pos.entry_price
        t = Trade(code=pos.code, entry_date=pos.entry_date, entry_price=pos.entry_price,
                  shares=pos.shares, buy_fee=pos.buy_fee)
        t.close(d, c, "eod", pos.bars_held, p)
        trades.append(t)
        cash += pos.shares * c - t.sell_fee
        equity_val[-1] = cash

    equity = pd.Series(equity_val, index=pd.DatetimeIndex(equity_idx), name="equity")
    return {
        "trades": trades,
        "equity": equity,
        "metrics": compute_metrics(trades, equity, p),
        "params": p,
        "n_signals": int(len(sig)),
    }


# ==================================================================== 绩效

def compute_metrics(trades: list[Trade], equity: pd.Series, p: Params) -> dict:
    if equity is None or len(equity) < 2:
        return {}
    ret = equity.pct_change().dropna()
    total_ret = equity.iloc[-1] / equity.iloc[0] - 1
    years = max((equity.index[-1] - equity.index[0]).days / 365.25, 1e-9)
    cagr = (1 + total_ret) ** (1 / years) - 1 if total_ret > -1 else -1.0

    peak = equity.cummax()
    dd = equity / peak - 1
    max_dd = float(dd.min())

    vol = float(ret.std() * np.sqrt(TRADING_DAYS)) if len(ret) > 1 else 0.0
    sharpe = float(ret.mean() / ret.std() * np.sqrt(TRADING_DAYS)) if ret.std() > 0 else 0.0
    downside = ret[ret < 0].std()
    sortino = float(ret.mean() / downside * np.sqrt(TRADING_DAYS)) if downside and downside > 0 else 0.0

    n = len(trades)
    wins = [t for t in trades if t.pnl > 0]
    losses = [t for t in trades if t.pnl <= 0]
    gross_win = sum(t.pnl for t in wins)
    gross_loss = -sum(t.pnl for t in losses)
    exposure_days = sum(t.hold_days for t in trades)
    total_fee = sum(t.buy_fee + t.sell_fee for t in trades)

    return {
        "start": str(equity.index[0].date()),
        "end": str(equity.index[-1].date()),
        "days": int(len(equity)),
        "initial": round(float(p.capital), 2),
        "final": round(float(equity.iloc[-1]), 2),
        "total_return": round(float(total_ret) * 100, 2),
        "cagr": round(float(cagr) * 100, 2),
        "max_drawdown": round(max_dd * 100, 2),
        "vol": round(vol * 100, 2),
        "sharpe": round(sharpe, 2),
        "sortino": round(sortino, 2),
        "calmar": round(float(cagr) / abs(max_dd), 2) if max_dd < 0 else 0.0,
        "trades": n,
        "win_rate": round(len(wins) / n * 100, 1) if n else 0.0,
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss > 0 else float("inf"),
        "avg_win": round(gross_win / len(wins), 1) if wins else 0.0,
        "avg_loss": round(-gross_loss / len(losses), 1) if losses else 0.0,
        "avg_hold_days": round(exposure_days / n, 1) if n else 0.0,
        "exposure_pct": round(exposure_days / len(equity) * 100, 1),
        "total_fee": round(total_fee, 0),
        "fee_pct_of_initial": round(total_fee / p.capital * 100, 2),
        "by_reason": _reason_breakdown(trades),
    }


def _reason_breakdown(trades: list[Trade]) -> dict:
    out = {}
    for t in trades:
        d = out.setdefault(t.reason, {"n": 0, "pnl": 0.0, "win": 0})
        d["n"] += 1
        d["pnl"] = round(d["pnl"] + t.pnl, 1)
        d["win"] += 1 if t.pnl > 0 else 0
    for d in out.values():
        d["win_rate"] = round(d["win"] / d["n"] * 100, 1) if d["n"] else 0.0
    return out


# ==================================================================== CLI

def _fmt(m: dict) -> str:
    if not m:
        return "（无数据）"
    lines = [
        f"区间      {m['start']} ~ {m['end']}   ({m['days']} 个交易日)",
        f"资金      {m['initial']:.0f} → {m['final']:.0f} 元",
        f"总收益    {m['total_return']:+.2f}%    年化 {m['cagr']:+.2f}%",
        f"最大回撤  {m['max_drawdown']:.2f}%    夏普 {m['sharpe']:.2f}   索提诺 {m['sortino']:.2f}",
        f"交易      {m['trades']} 笔    胜率 {m['win_rate']:.1f}%    盈亏比 {m['profit_factor']:.2f}",
        f"平均盈利  {m['avg_win']:+.1f} 元    平均亏损 {m['avg_loss']:+.1f} 元",
        f"平均持仓  {m['avg_hold_days']:.1f} 天    持仓占比 {m['exposure_pct']:.1f}%",
        f"总手续费  {m['total_fee']:.0f} 元（占初始资金 {m['fee_pct_of_initial']:.2f}%）",
    ]
    if m.get("by_reason"):
        parts = [f"{k}:{v['n']}笔/{v['win_rate']:.0f}%胜" for k, v in sorted(m["by_reason"].items())]
        lines.append("离场分布  " + "  ".join(parts))
    return "\n".join(lines)


def sweep(panel, base: Params, grids: dict, verbose=True):
    """参数扫描：返回 [(配置, 指标)]"""
    results = []
    keys = list(grids)
    combos = [{}]
    for k in keys:
        combos = [dict(c, **{k: v}) for c in combos for v in grids[k]]
    for combo in combos:
        p = Params(**{**base.__dict__, **combo})
        sig = build_signals(panel, p)
        out = run(panel, sig, p)
        results.append((combo, out["metrics"]))
        if verbose:
            m = out["metrics"]
            tag = ",".join(f"{k}={v}" for k, v in combo.items())
            print(f"  {tag:38s} 收益{m['total_return']:+8.1f}%  回撤{m['max_drawdown']:6.1f}%  "
                  f"夏普{m['sharpe']:5.2f}  {m['trades']:4d}笔  胜率{m['win_rate']:5.1f}%  "
                  f"盈亏比{m['profit_factor']:5.2f}")
    return results


def main(argv=None):
    ap = argparse.ArgumentParser(description="策略2 回测")
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--capital", type=float, default=None)
    ap.add_argument("--gate-pct", type=float, default=5.0)
    ap.add_argument("--stop-atr", type=float, default=None,
                    help=f"止损 ATR 倍数，默认跟随 strategy2.STOP_ATR={s2.STOP_ATR}")
    ap.add_argument("--time-stop", type=int, default=10)
    ap.add_argument("--target-mode", default="fixed", choices=["fixed", "trailing"])
    ap.add_argument("--include-raw", action="store_true", help="把清洗失败的 raw 文件也纳入")
    ap.add_argument("--sweep", action="store_true")
    ap.add_argument("--json", default=None, help="导出逐笔与指标到 JSON")
    args = ap.parse_args(argv)

    p = Params(
        start=args.start, end=args.end,
        gate_pct=args.gate_pct, stop_atr=args.stop_atr,
        time_stop_days=args.time_stop, target_mode=args.target_mode,
        exclude_raw=not args.include_raw,
    )
    if args.capital:
        p.capital = args.capital

    print("加载面板 ...", flush=True)
    panel = load_panel(p=p)
    print(f"  {panel.meta['used']}/{panel.meta['files']} 个文件 "
          f"(排除 raw {panel.meta['skipped_raw']}, 坏文件 {len(panel.meta['skipped_bad'])})")
    print(f"  {len(panel.codes)} 只标的 × {len(panel.dates)} 个交易日 "
          f"({panel.meta['date_min']} ~ {panel.meta['date_max']})")

    if args.sweep:
        print("\n参数扫描")
        sweep(panel, p, {
            "gate_pct": [1.0, 3.0, 5.0, 10.0],
            "stop_atr": [1.0, 1.5, 2.0, 2.5],
        })
        return 0

    sig = build_signals(panel, p)
    print(f"信号 {len(sig)} 个", flush=True)
    out = run(panel, sig, p)
    print()
    print(_fmt(out["metrics"]))

    if args.json:
        os.makedirs(os.path.dirname(args.json) or ".", exist_ok=True)
        payload = {
            "metrics": out["metrics"],
            "trades": [
                {k: (str(v) if isinstance(v, pd.Timestamp) else v)
                 for k, v in vars(t).items()} for t in out["trades"]
            ],
            "equity": {str(k.date()): round(float(v), 2) for k, v in out["equity"].items()},
        }
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=1)
        print(f"\n已导出 {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
