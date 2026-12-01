#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分析面板 v1.1"""
import os
import sys
import json
import shutil
import calendar
import datetime
import traceback
import threading
import multiprocessing as mp
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "main_body"))

from config import settings as cfg
from core import data_processor as dp
from core import strategy2
from core import pool_manager
from core import report
from pathlib import Path
import re


EXCLUDE_CODES = strategy2.EXCLUDE_CODES
UI_STATE_FILE = os.path.join(cfg.CACHE_DIR, "ui_state.json")
_ETF_NAME_CACHE = None
_SPINNER_KEYS = (
    "<plus>", "<equal>", "<KP_Add>",
    "<minus>", "<KP_Subtract>", "<Up>", "<Down>",
)
_TREE_IGNORE = {"venv", "__pycache__", ".git", ".idea", ".mypy_cache"}


def _load_ui_state():
    try:
        os.makedirs(cfg.CACHE_DIR, exist_ok=True)
        if os.path.exists(UI_STATE_FILE):
            with open(UI_STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def _save_ui_state(state):
    try:
        os.makedirs(cfg.CACHE_DIR, exist_ok=True)
        with open(UI_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _invalidate_etf_names():
    global _ETF_NAME_CACHE
    _ETF_NAME_CACHE = None


def get_etf_name(code):
    """按 代码_名称.csv 精确拆分，避免 510 命中 510300。"""
    global _ETF_NAME_CACHE
    if _ETF_NAME_CACHE is None:
        mapping = {}
        try:
            files = [f for f in os.listdir(cfg.ETF_DATA_DIR) if f.endswith(".csv")]
            files.sort(key=lambda f: os.path.getmtime(os.path.join(cfg.ETF_DATA_DIR, f)))
            for f in files:
                stem = f[:-4]
                if "_" in stem:
                    c, nm = stem.split("_", 1)
                    mapping[c] = nm
                else:
                    mapping[stem] = stem
        except Exception:
            mapping = {}
        _ETF_NAME_CACHE = mapping
    return _ETF_NAME_CACHE.get(code, code)


def _sp_join(spinners):
    return "".join(sp["values"][sp["idx"]] for sp in spinners)


def _sp_val(sp):
    return sp["values"][sp["idx"]]


def _infer_target_date(last_dates):
    """用多数文件的最近日期推断最近交易日，兼容周末/节假日。"""
    if not last_dates:
        d = datetime.date.today() - datetime.timedelta(days=1)
        while d.weekday() >= 5:
            d -= datetime.timedelta(days=1)
        # 工作日 15:30 后用今天（OVERRIDE_TODAY_1530）
        import datetime as _dt
        _n = _dt.datetime.now()
        if _n.weekday() < 5 and _n.time() >= _dt.time(15, 30):
            d = _n.date()
        return d
    mx = max(last_dates)
    window = [d for d in last_dates if (mx - d).days <= 14]
    counts = {}
    for d in window:
        counts[d] = counts.get(d, 0) + 1
    return max(counts.items(), key=lambda kv: (kv[1], kv[0]))[0]


def _run_view_data():
    print("=" * 100)
    print("本地数据状态")
    print("=" * 100)
    if not os.path.exists(cfg.ETF_DATA_DIR):
        print("数据目录不存在")
        return
    files = [f for f in os.listdir(cfg.ETF_DATA_DIR) if f.endswith(".csv")]
    print(f"文件数: {len(files)}  目录: {cfg.ETF_DATA_DIR}\n")
    if not files:
        print("无数据文件")
        return

    stats = {"qfq": 0, "hfq": 0, "none": 0, "unknown": 0}
    diff_cnt = 0
    behind_list = []
    last_dates = []
    rows = []

    for f in sorted(files):
        path = os.path.join(cfg.ETF_DATA_DIR, f)
        code = f.split("_")[0]
        name = f.replace(".csv", "").replace(code + "_", "")
        try:
            df = pd.read_csv(path)
            if "复权" in df.columns and len(df) > 0:
                adj = df["复权"].iloc[-1]
                if adj == "hfq":
                    stats["hfq"] += 1
                    adj_mark = "后复权"
                elif adj == "qfq":
                    stats["qfq"] += 1
                    adj_mark = "前复权"
                elif adj == "none":
                    stats["none"] += 1
                    adj_mark = "未复权"
                else:
                    stats["unknown"] += 1
                    adj_mark = "?"
            else:
                stats["unknown"] += 1
                adj_mark = "无标记"

            if "原始收盘" in df.columns and len(df) > 0:
                try:
                    if abs(float(df["收盘"].iloc[-1]) - float(df["原始收盘"].iloc[-1])) > 1e-9:
                        diff_cnt += 1
                except Exception:
                    pass

            if "日期" not in df.columns:
                rows.append((code, name, "读取失败: 无日期列", None, adj_mark, len(df)))
                continue
            dts = pd.to_datetime(df["日期"].astype(str).str[:10], errors="coerce").dropna()
            if dts.empty:
                rows.append((code, name, "读取失败: 日期无效", None, adj_mark, len(df)))
                continue
            last = dts.max().date()
            last_dates.append(last)
            rows.append((code, name, last, None, adj_mark, len(df)))
        except Exception as e:
            rows.append((code, name, f"读取失败: {e}", None, "?", 0))

    target = _infer_target_date(last_dates)
    print(f"推断最近交易日: {target}（取多数文件最近日期，兼容节假日）\n")
    print(f"{'代码':<8} {'名称':<20} {'行数':<7} {'最后日期':<12} {'状态':<12} {'复权':<8}")
    print("-" * 100)

    for code, name, last, _, adj_mark, n in rows:
        if not isinstance(last, datetime.date):
            print(f"{code:<8} {name[:18]:<20} {last}")
            continue
        gap = (target - last).days
        if gap <= 0:
            status = "✓ 最新"
        elif gap <= 3:
            status = f"⚠ 落后{gap}天"
        else:
            status = f"✗ 落后{gap}天"
            behind_list.append((code, name, str(last), gap))
        print(f"{code:<8} {name[:18]:<20} {n:<7} {str(last):<12} {status:<12} {adj_mark:<8}")

    print("-" * 100)
    print("\n【复权统计】")
    print(f"  后复权(hfq): {stats['hfq']} 只    ← 库里存的就是后复权，前复权展示时现算")
    print(f"  前复权(qfq): {stats['qfq']} 只")
    print(f"  未复权(none): {stats['none']} 只")
    print(f"  无标记: {stats['unknown']} 只")
    print(f"  末行收盘≠原始收盘（分红已加进去=真复权）: {diff_cnt} 只")
    if behind_list:
        print(f"\n【落后>3天: {len(behind_list)} 只】")
        for code, name, last, gap in behind_list[:30]:
            print(f"  {code}  {name[:18]}  最后 {last}  落后 {gap} 天")
        if len(behind_list) > 30:
            print(f"  （还有 {len(behind_list) - 30} 只）")
    else:
        print("\n所有数据都在3天以内（相对推断交易日）")
    print("=" * 100)


def _print_tree(path, prefix="", max_depth=4, depth=0):
    if depth > max_depth:
        return
    try:
        items = sorted(os.listdir(path))
    except Exception:
        return
    items = [i for i in items if i not in _TREE_IGNORE and not i.endswith(".pyc")]
    csvs = [i for i in items if i.endswith(".csv")]
    items = [i for i in items if not i.endswith(".csv")]
    extra = f"*.csv  × {len(csvs)}" if csvs else None
    total = len(items) + (1 if extra else 0)
    for i, item in enumerate(items):
        full = os.path.join(path, item)
        is_last = (i == len(items) - 1) and extra is None
        connector = "└── " if is_last else "├── "
        if os.path.isdir(full):
            print(f"{prefix}{connector}{item}/")
            extension = "    " if is_last else "│   "
            _print_tree(full, prefix + extension, max_depth, depth + 1)
        else:
            try:
                size = os.path.getsize(full)
            except Exception:
                size = 0
            print(f"{prefix}{connector}{item}  ({size} 字节)")
    if extra:
        print(f"{prefix}└── {extra}")


def _run_show_tree():
    print(f"项目根目录: {ROOT}\n")
    print(f"{os.path.basename(ROOT.rstrip(os.sep))}/")
    _print_tree(ROOT)
    print()


def _run_clear_data():
    print(f"清空: {cfg.ETF_DATA_DIR}")
    if os.path.exists(cfg.ETF_DATA_DIR):
        shutil.rmtree(cfg.ETF_DATA_DIR)
    os.makedirs(cfg.ETF_DATA_DIR, exist_ok=True)
    _invalidate_etf_names()
    print("已清空全部本地行情数据。")


def _run_holdings():
    """持仓离场判定：按策略2 规则逐只跑，全部按收盘价"""
    from core import holdings as hd
    print("持仓台账检查（策略2 规则，按收盘价判定）")
    print("=" * 56)
    print(hd.format_all())


def _run_forward():
    """前向验证：先记录今天出票，再回填 N 日收益，最后打统计"""
    from core import forward_log as fl
    from core import data_processor as dp
    from core import pool_manager
    print("前向验证记录")
    print("=" * 56)
    data_dict = dp.load_all_clean()
    if data_dict:
        results, ms, msc = strategy2.analyze_all(data_dict)
        if results:
            results = pool_manager.dedup_similar(results, report.get_etf_name)
            for r in results:
                r["_name"] = report.get_etf_name(r["code"])
            wr, rr = pool_manager.split_pools(results, "策略2", 5, 3, 6, EXCLUDE_CODES)
            # split_pools 只读历史，观察池历史由调用方显式落盘
            from core import signal_history as _sh
            _sh.record_today("策略2", [r["code"] for r in wr] + [r["code"] for r in rr])
            n, msg = fl.record(wr, rr, data_dict)
            print("今日记录: " + msg)
        else:
            print("今日策略2 无出票")
    total, changed = fl.fill()
    print("回填: 共 %d 条信号，更新 %d 项" % (total, changed))
    print()
    print(fl.format_stats())


def _run_strategy(strategy_name, analyzer, push_title):
    data_dict = dp.load_all_clean()
    if not data_dict:
        print("无可用数据")
        return
    print(f"成功加载 {len(data_dict)} 只")
    results, ms, msc = analyzer.analyze_all(data_dict)
    if not results:
        print(f"市场情绪 {ms:.0f}/100   市场评分 {msc:.0f}/100")
        print("无有效结果")
        return
    print(f"市场情绪 {ms:.0f}/100   市场评分 {msc:.0f}/100")
    results = pool_manager.dedup_similar(results, report.get_etf_name)
    wr, rr = pool_manager.split_pools(results, strategy_name, 5, 3, 6, EXCLUDE_CODES)
    for r in wr + rr:
        r["_name"] = r.get("_name") or report.get_etf_name(r["code"])
    # split_pools 只读历史，观察池历史由调用方显式落盘
    from core import signal_history as _sh
    _sh.record_today(strategy_name, [r["code"] for r in wr] + [r["code"] for r in rr])
    watch = [report.enrich(r, data_dict, True) for r in wr]
    rec = [report.enrich(r, data_dict, False) for r in rr]
    report.print_pools(strategy_name, watch, rec)
    try:
        report.save_push_cache(push_title, watch, rec, ms, msc, data_dict)
        print("推送缓存已更新: %s" % os.path.join(cfg.CACHE_DIR, "last_push.json"))
    except Exception:
        print("[警告] 写推送缓存失败，推送信息仍为上一次快照")
        traceback.print_exc()
    # 前向验证记录（P0-2）：出票即落盘，供日后回填胜率；失败不影响主流程
    try:
        from core import forward_log as _fl
        # 传原始结果（含 plan/levels），不能传 enrich 后的展示字典
        _n, _msg = _fl.record(wr, rr, data_dict)
        print("前向记录: " + _msg)
    except Exception as _e:
        print("[警告] 前向记录写入失败: %s" % _e)

    report.push(push_title, watch, rec, ms, msc)
    keep = {s["code"] for s in watch + rec}
    try:
        dp.clean_qfq_cache(keep)
    except Exception:
        pass


C = {
    "bg_top":    "#0f1216",
    "bg":        "#161a1f",
    "panel":     "#1e242b",
    "panel2":    "#252c34",
    "panel_hi":  "#2c343d",
    "border_dk": "#0a0d11",
    "border":    "#2a323b",
    "border_hi": "#3a444f",
    "menu_bg":   "#12161b",
    "menu_line": "#3d78a8",
    "blue_lt":   "#5a92c7",
    "blue":      "#3d78a8",
    "blue_hov":  "#4d8abe",
    "blue_dk":   "#244d73",
    "red_lt":    "#c86060",
    "red":       "#a84a4a",
    "red_hov":   "#b85a5a",
    "red_dk":    "#6a2a2a",
    "text":      "#d0d6dd",
    "text_dim":  "#7a828c",
    "text_mute": "#4a5158",
    "output_bg": "#0b0e12",
    "output_tx": "#9aa8b6",
    "success":   "#4a9a6a",
}


def font(size=10, weight="normal", family="Sans"):
    return (family, size, weight)


# ===== 本地行情库截止日期（data/ETF/*.csv 最后一根 K 线）=====

def _db_last_date():
    """返回 (最大日期, 达到该日期的只数, 总只数)，日期形如 2026-10-28"""
    best, hit, total = "", 0, 0
    try:
        names = [f for f in os.listdir(cfg.ETF_DATA_DIR) if f.endswith(".csv")]
    except Exception:
        names = []
    for fn in names:
        total += 1
        try:
            with open(os.path.join(cfg.ETF_DATA_DIR, fn), "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - 512))
                raw = f.read().decode("utf-8", "ignore")
        except Exception:
            continue
        last = ""
        for line in reversed(raw.splitlines()):
            line = line.strip().lstrip("\\ufeff")
            if not line or not line[:4].isdigit():
                continue
            last = line.split(",")[0].strip()
            break
        if not last:
            continue
        if last > best:
            best, hit = last, 1
        elif last == best:
            hit += 1
    return best, hit, total
class QueueRedirector:
    def __init__(self, q):
        self.q = q

    def write(self, s):
        try:
            self.q.put(("__out__", s))
        except Exception:
            pass

    def flush(self):
        pass


def _worker_entry(task_name, args, q):
    args = args or {}
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
    sys.stdout = QueueRedirector(q)
    sys.stderr = QueueRedirector(q)
    try:
        if task_name == "fetch_data":
            from main import update_data
            update_data()
        elif task_name == "strategy2":
            _run_strategy("策略2", strategy2, "策略2 均线反转")
        elif task_name == "holdings":
            _run_holdings()
        elif task_name == "forward":
            _run_forward()
        elif task_name == "view_data":
            _run_view_data()
        elif task_name == "show_tree":
            _run_show_tree()
        elif task_name == "clear_data":
            _run_clear_data()
        else:
            print(f"未知任务: {task_name}")
        q.put(("__done__", None))
    except Exception:
        q.put(("__error__", traceback.format_exc()))


def create_spinner(parent, values, default_val, width=3, font_size=13, on_change=None):
    try:
        idx = values.index(str(default_val))
    except (ValueError, TypeError):
        idx = 0
    sp = {"values": values, "idx": idx, "label": None, "on_change": on_change}

    wrap = tk.Frame(parent, bg=C["border_dk"], bd=0)
    wrap.pack(side=tk.LEFT, padx=2)

    label = tk.Label(
        wrap, text=values[idx], width=width,
        bg=C["output_bg"], fg=C["text"],
        font=("Monospace", font_size, "bold"),
        relief=tk.FLAT, bd=0, cursor="hand2",
        padx=3, pady=4,
    )
    label.pack(padx=1, pady=1)
    sp["label"] = label
    sp["wrap"] = wrap

    def on_enter(e, s=sp):
        s["label"].config(bg=C["blue"], fg="white")
        s["wrap"].config(bg=C["blue_lt"])
        parent.winfo_toplevel()._hovered_spinner = s

    def on_leave(e, s=sp):
        s["label"].config(bg=C["output_bg"], fg=C["text"])
        s["wrap"].config(bg=C["border_dk"])
        top = parent.winfo_toplevel()
        if getattr(top, "_hovered_spinner", None) is s:
            top._hovered_spinner = None

    def trigger_change(s=sp):
        cb = s.get("on_change")
        if cb:
            try:
                cb()
            except Exception:
                pass

    def on_wheel(e, s=sp):
        up = down = False
        if hasattr(e, "num"):
            if e.num == 4:
                up = True
            elif e.num == 5:
                down = True
        if hasattr(e, "delta"):
            if e.delta > 0:
                up = True
            elif e.delta < 0:
                down = True
        if up:
            s["idx"] = min(len(s["values"]) - 1, s["idx"] + 1)
        elif down:
            s["idx"] = max(0, s["idx"] - 1)
        s["label"].config(text=s["values"][s["idx"]])
        trigger_change(s)
        return "break"

    label.bind("<Enter>", on_enter)
    label.bind("<Leave>", on_leave)
    label.bind("<MouseWheel>", on_wheel)
    label.bind("<Button-4>", on_wheel)
    label.bind("<Button-5>", on_wheel)
    return sp


class Btn3D(tk.Frame):
    """3D 实体按键，支持锁定按下。"""

    def __init__(self, parent, text, command, kind="normal",
                 pady=8, padx=16, fill=False, width=None,
                 align="center", bg_parent=None):
        if kind == "danger":
            colors = {
                "light": C["red_lt"], "face": C["red"],
                "hover": C["red_hov"], "dark": C["red_dk"],
            }
        else:
            colors = {
                "light": C["blue_lt"], "face": C["blue"],
                "hover": C["blue_hov"], "dark": C["blue_dk"],
            }
        self._c = colors
        self._pressed = False
        self._locked = False
        self._command = command
        bgp = bg_parent if bg_parent else colors["dark"]
        super().__init__(parent, bg=bgp, bd=0, highlightthickness=0)

        self._top = tk.Frame(self, bg=colors["light"], height=2)
        self._top.pack(fill=tk.X, side=tk.TOP)
        self._mid = tk.Frame(self, bg=bgp, bd=0)
        self._mid.pack(fill=tk.BOTH, expand=True)
        self._left = tk.Frame(self._mid, bg=colors["light"], width=2)
        self._left.pack(side=tk.LEFT, fill=tk.Y)
        self._face = tk.Label(
            self._mid, text=text, bg=colors["face"], fg="white",
            font=font(10, "bold"), padx=padx, pady=pady,
            cursor="hand2", relief=tk.FLAT, bd=0, anchor=align,
        )
        if width:
            self._face.config(width=width)
        self._face.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self._right = tk.Frame(self._mid, bg=colors["dark"], width=2)
        self._right.pack(side=tk.LEFT, fill=tk.Y)
        self._bot = tk.Frame(self, bg=colors["dark"], height=2)
        self._bot.pack(fill=tk.X, side=tk.BOTTOM)

        self._face.bind("<Enter>", self._on_enter)
        self._face.bind("<Leave>", self._on_leave)
        self._face.bind("<Button-1>", self._on_press)
        self._face.bind("<ButtonRelease-1>", self._on_release)

    def _apply_visual(self):
        if self._locked or self._pressed:
            self._face.config(bg=self._c["dark"])
            self._top.config(bg=self._c["dark"])
            self._bot.config(bg=self._c["light"])
            self._left.config(bg=self._c["dark"])
            self._right.config(bg=self._c["light"])
        else:
            self._face.config(bg=self._c["face"])
            self._top.config(bg=self._c["light"])
            self._bot.config(bg=self._c["dark"])
            self._left.config(bg=self._c["light"])
            self._right.config(bg=self._c["dark"])

    def _on_enter(self, e):
        if not self._locked:
            self._face.config(bg=self._c["hover"])

    def _on_leave(self, e):
        self._pressed = False
        if not self._locked:
            self._face.config(bg=self._c["face"])
        self._apply_visual()

    def _on_press(self, e):
        self._pressed = True
        self._apply_visual()

    def _on_release(self, e):
        if not self._pressed:
            return
        self._pressed = False
        self._apply_visual()
        if self._command:
            self._command()

    def set_pressed(self, pressed):
        self._locked = pressed
        self._apply_visual()

    def set_face_text(self, text):
        self._face.config(text=text)


class QuantPanel:
    # 回测资金滚轮的边界与步长。原来只有 _bt_step 引用、类里没定义，
    # 一滚就 AttributeError（Tk 回调吞掉），功能等于没有。
    BT_MIN = 500
    BT_MAX = 1000000
    BT_STEP = 100

    def __init__(self, root):
        self.root = root
        self.root.title("分析面板")
        self.root.geometry("1180x740")
        self.root.minsize(1000, 660)
        self.root.configure(bg=C["bg_top"])
        self.running = False
        self.task_queue = None
        self.task_proc = None
        self.current_menu = None
        self.menu_btns = {}

        self.ui_state = _load_ui_state()
        self._initial_menu = self.ui_state.get("current_menu", "数据")

        self._setup_style()
        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _setup_style(self):
        style = ttk.Style()
        try:
            if "clam" in style.theme_names():
                style.theme_use("clam")
        except Exception:
            pass
        style.configure("TFrame", background=C["bg"])
        style.configure("TLabel", background=C["bg"], foreground=C["text"])
        style.configure(
            "Treeview", background=C["panel"],
            fieldbackground=C["panel"], foreground=C["text"],
            rowheight=30, borderwidth=0, relief=tk.FLAT,
        )
        style.configure(
            "Treeview.Heading", background=C["panel2"],
            foreground=C["text"], font=font(10, "bold"),
            borderwidth=0, relief=tk.FLAT,
        )
        style.map(
            "Treeview",
            background=[("selected", C["blue"])],
            foreground=[("selected", "white")],
        )

    def _build_ui(self):
        header = tk.Frame(self.root, bg=C["menu_bg"], height=54)
        header.pack(fill=tk.X)
        header.pack_propagate(False)

        tk.Frame(self.root, bg=C["border_hi"], height=1).pack(fill=tk.X)
        tk.Frame(self.root, bg=C["border_dk"], height=1).pack(fill=tk.X)

        tk.Label(
            header, text="分析面板", bg=C["menu_bg"], fg=C["text"],
            font=font(15, "bold"),
        ).pack(side=tk.LEFT, padx=24)
        tk.Label(
            header, text="v1.1", bg=C["menu_bg"], fg=C["text_mute"],
            font=font(9),
        ).pack(side=tk.LEFT)

        self.status_label = tk.Label(
            header, text="就绪", bg=C["menu_bg"],
            fg=C["text_dim"], font=font(10),
        )
        self.status_label.pack(side=tk.RIGHT, padx=24)

        body = tk.Frame(self.root, bg=C["bg_top"])
        body.pack(fill=tk.BOTH, expand=True)

        left = tk.Frame(body, bg=C["menu_bg"], width=180)
        left.pack(side=tk.LEFT, fill=tk.Y)
        self._menu_left = left
        self._build_menu_capital(left)
        left.pack_propagate(False)

        tk.Frame(body, bg=C["border_hi"], width=1).pack(side=tk.LEFT, fill=tk.Y)
        tk.Frame(body, bg=C["border_dk"], width=1).pack(side=tk.LEFT, fill=tk.Y)

        tk.Label(
            left, text="主菜单", bg=C["menu_bg"], fg=C["text_mute"],
            font=font(9), anchor="w",
        ).pack(fill=tk.X, padx=20, pady=(18, 8))

        menu_wrap = tk.Frame(left, bg=C["menu_bg"])
        menu_wrap.pack(fill=tk.X, padx=14)

        for label, key in [("数据管理", "数据"), ("策略运行", "策略")]:
            b = Btn3D(
                menu_wrap, label, lambda k=key: self._switch_menu(k),
                pady=14, padx=8, align="w", bg_parent=C["menu_bg"],
            )
            b.pack(fill=tk.X, pady=4)
            self.menu_btns[key] = b

        tk.Frame(body, bg=C["border_hi"], width=1).pack(side=tk.RIGHT, fill=tk.Y)
        tk.Frame(body, bg=C["border_dk"], width=1).pack(side=tk.RIGHT, fill=tk.Y)

        right = tk.Frame(body, bg=C["menu_bg"], width=200)
        right.pack(side=tk.RIGHT, fill=tk.Y)
        right.pack_propagate(False)

        tk.Label(
            right, text="功能按键", bg=C["menu_bg"], fg=C["text_mute"],
            font=font(9), anchor="w",
        ).pack(fill=tk.X, padx=20, pady=(18, 8))

        self.right_frame = tk.Frame(right, bg=C["menu_bg"])
        self.right_frame.pack(fill=tk.X, padx=14)

        tk.Frame(right, bg=C["border"], height=1).pack(fill=tk.X, padx=14, pady=12)
        tk.Label(
            right, text="显示面板", bg=C["menu_bg"], fg=C["text_mute"],
            font=font(9), anchor="w",
        ).pack(fill=tk.X, padx=20, pady=(0, 8))

        self.switch_frame = tk.Frame(right, bg=C["menu_bg"])
        self.switch_frame.pack(fill=tk.X, padx=14)

        self._switch_btn_output = Btn3D(
            self.switch_frame, "数据输出",
            lambda: self._switch_center("output"),
            pady=10, bg_parent=C["menu_bg"],
        )
        self._switch_btn_output.pack(fill=tk.X, pady=4)

        self._switch_btn_form = Btn3D(
            self.switch_frame, "操作面板",
            lambda: self._switch_center("form"),
            pady=10, bg_parent=C["menu_bg"],
        )
        self._switch_btn_form.pack(fill=tk.X, pady=4)

        self._switch_btn_pattern = Btn3D(
            self.switch_frame, "推送信息",
            lambda: self._switch_center("pattern"),
            pady=10, bg_parent=C["menu_bg"],
        )
        self._switch_btn_pattern.pack(fill=tk.X, pady=4)

        Btn3D(
            self.switch_frame, "清空输出", self._clear_log,
            pady=10, bg_parent=C["menu_bg"],
        ).pack(fill=tk.X, pady=4)

        center = tk.Frame(body, bg=C["bg_top"])
        center.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        center_wrap = tk.Frame(center, bg=C["bg_top"])
        center_wrap.pack(fill=tk.BOTH, expand=True, padx=14, pady=14)

        title_border = tk.Frame(center_wrap, bg=C["border_dk"], bd=0)
        title_border.pack(fill=tk.X)
        title_bar = tk.Frame(title_border, bg=C["panel"], bd=0)
        title_bar.pack(fill=tk.X, padx=1, pady=1)
        tk.Frame(title_bar, bg=C["panel_hi"], height=1).pack(fill=tk.X)
        self.center_title = tk.Label(
            title_bar, text="数据输出", bg=C["panel"], fg=C["text"],
            font=font(12, "bold"), padx=18, pady=11, anchor="w",
        )
        self.center_title.pack(fill=tk.X)

        out_border = tk.Frame(center_wrap, bg=C["border_dk"], bd=0)
        out_border.pack(fill=tk.BOTH, expand=True, pady=(6, 0))
        self.output_view = tk.Frame(out_border, bg=C["output_bg"], bd=0)
        self.output_view.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)
        self.log = scrolledtext.ScrolledText(
            self.output_view, wrap=tk.WORD, font=("Monospace", 10),
            bg=C["output_bg"], fg=C["output_tx"],
            insertbackground=C["text"], relief=tk.FLAT, bd=0,
            padx=14, pady=10, selectbackground=C["blue"],
        )
        self.log.pack(fill=tk.BOTH, expand=True)

        self.form_border = tk.Frame(center_wrap, bg=C["border_dk"], bd=0)
        self.form_view = tk.Frame(self.form_border, bg=C["panel"], bd=0)
        self._out_border = out_border
        self._form_border = self.form_border

        self.pattern_border = tk.Frame(center_wrap, bg=C["border_dk"], bd=0)
        self.pattern_view = tk.Frame(self.pattern_border, bg=C["bg_top"], bd=0)
        self.pattern_view.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)

        self.watch_border = tk.Frame(center_wrap, bg=C["border_dk"], bd=0)
        self.watch_view = tk.Frame(self.watch_border, bg=C["bg_top"], bd=0)
        self.watch_view.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)
        self._pattern_border = self.pattern_border
        self._pattern_loaded = False
        self._pattern_watch = []
        self._pattern_rec = []
        self._pattern_data = {}
        self._pattern_current = None
        self._build_pattern_view(self.pattern_view)
        self._build_watch_view(self.watch_view)

        init_menu = self._initial_menu if self._initial_menu in ("数据", "策略") else "数据"
        self._switch_menu(init_menu)
        self._switch_center("output", save=False)

        n_etf = 0
        try:
            n_etf = len([f for f in os.listdir(cfg.ETF_DATA_DIR) if f.endswith(".csv")])
        except Exception:
            pass
        self._write_log("分析面板已就绪  v1.1\n")
        self._write_log("已恢复上次操作状态\n")
        self._write_log(f"本地 ETF {n_etf} 只\n\n")

    def _on_close(self):
        proc = getattr(self, "task_proc", None)
        if proc is not None and proc.is_alive():
            if not messagebox.askyesno("退出", "有任务在运行，确定退出？", parent=self.root):
                return
            try:
                proc.terminate()
            except Exception:
                pass
        self.root.destroy()

    def _switch_menu(self, name):
        self.current_menu = name
        self.ui_state["current_menu"] = name
        _save_ui_state(self.ui_state)
        for k, b in self.menu_btns.items():
            b.set_pressed(k == name)
        self._render_right_buttons(name)
        _cw = getattr(self, '_capital_wrap', None)
        if getattr(self, '_menu_left', None) is not None and (_cw is None or not _cw.winfo_exists()):
            self._build_menu_capital(self._menu_left)

    def _render_right_buttons(self, name):
        for w in self.right_frame.winfo_children():
            w.destroy()

        def add_btn(text, cmd, kind="normal"):
            b = Btn3D(self.right_frame, text, cmd, kind=kind, pady=11, bg_parent=C["menu_bg"])
            b.pack(fill=tk.X, pady=4)
            return b

        if name == "数据":
            add_btn("抓取数据", self.on_fetch_data)
            add_btn("查看数据", self.on_view_data)
            add_btn("查看缓存", self.on_view_cache)
            add_btn("查看结构", self.on_show_tree)
            add_btn("清空缓存", self.on_clear_cache, kind="danger")
            add_btn("清空数据", self.on_clear_data, kind="danger")
        elif name == "策略":
            add_btn("运行策略2", self.on_run_strategy2)
            add_btn("持仓检查", self.on_check_holdings)
            add_btn("前向记录", self.on_forward_log)
            add_btn("信息跟踪", lambda: self._switch_center("watch"))
    def _unbind_spinner_keys(self):
        for seq in _SPINNER_KEYS:
            try:
                self.root.unbind(seq)
            except Exception:
                pass
        self.root._hovered_spinner = None

    def _adjust_hovered(self, delta):
        sp = getattr(self.root, "_hovered_spinner", None)
        if sp is None:
            return
        sp["idx"] = max(0, min(len(sp["values"]) - 1, sp["idx"] + delta))
        sp["label"].config(text=sp["values"][sp["idx"]])
        cb = sp.get("on_change")
        if cb:
            try:
                cb()
            except Exception:
                pass

    def _bind_spinner_keys(self):
        self._unbind_spinner_keys()
        self.root.bind("<plus>", lambda e: self._adjust_hovered(+1))
        self.root.bind("<equal>", lambda e: self._adjust_hovered(+1))
        self.root.bind("<KP_Add>", lambda e: self._adjust_hovered(+1))
        self.root.bind("<minus>", lambda e: self._adjust_hovered(-1))
        self.root.bind("<KP_Subtract>", lambda e: self._adjust_hovered(-1))
        self.root.bind("<Up>", lambda e: self._adjust_hovered(+1))
        self.root.bind("<Down>", lambda e: self._adjust_hovered(-1))

    # ===== 推送信息视图 =====
    def _build_pattern_view(self, parent):
        wrap = tk.Frame(parent, bg=C["bg_top"])
        wrap.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        left = tk.Frame(wrap, bg=C["menu_bg"], width=260)
        left.pack(side=tk.LEFT, fill=tk.Y)
        left.pack_propagate(False)
        tk.Label(left, text="票列表", bg=C["menu_bg"], fg=C["text_mute"],
                 font=font(9), anchor="w").pack(fill=tk.X, padx=12, pady=(10, 4))
        lb_wrap = tk.Frame(left, bg=C["border_dk"])
        lb_wrap.pack(fill=tk.BOTH, expand=True, padx=(12, 6), pady=(0, 10))
        lb_inner = tk.Frame(lb_wrap, bg=C["output_bg"])
        lb_inner.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)
        sb = tk.Scrollbar(lb_inner)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self._pattern_listbox = tk.Listbox(
            lb_inner, bg=C["output_bg"], fg=C["text"], height=4,
            selectbackground=C["blue"], selectforeground="white",
            font=("Sans", 10), borderwidth=0, highlightthickness=0,
            activestyle="none", yscrollcommand=sb.set,
        )
        self._pattern_listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.config(command=self._pattern_listbox.yview)
        self._pattern_listbox.bind("<<ListboxSelect>>", self._pattern_on_select)

        plan_wrap = tk.Frame(left, bg=C["border_dk"])
        plan_wrap.pack(fill=tk.X, padx=(12, 6), pady=(0, 12))
        plan_inner = tk.Frame(plan_wrap, bg=C["panel"])
        plan_inner.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)
        tk.Label(plan_inner, text="出价计划", bg=C["panel"], fg=C["text_mute"],
                 font=font(9), anchor="w").pack(fill=tk.X, padx=10, pady=(8, 2))
        self._plan_rows = {}
        for _k, _c in (("entry", C["blue_lt"]), ("stop", C["red_lt"]),
                       ("target", C["success"]), ("be", C["text_dim"]),
                       ("abandon", C["text_dim"]), ("odds", C["text"]),
                       ("fee", C["text_dim"])):
            _lb = tk.Label(plan_inner, text="", bg=C["panel"], fg=_c,
                           font=font(9), anchor="w", justify="left")
            _lb.pack(fill=tk.X, padx=10)
            self._plan_rows[_k] = _lb
        tk.Frame(plan_inner, bg=C["panel"], height=6).pack(fill=tk.X)

        tk.Frame(wrap, bg=C["border_hi"], width=1).pack(side=tk.LEFT, fill=tk.Y)
        tk.Frame(wrap, bg=C["border_dk"], width=1).pack(side=tk.LEFT, fill=tk.Y)

        right = tk.Frame(wrap, bg=C["bg_top"])
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        info = tk.Frame(right, bg=C["menu_bg"], height=36)
        info.pack(fill=tk.X)
        info.pack_propagate(False)
        self._pattern_info = tk.Label(info, text="加载中...", bg=C["menu_bg"],
                                      fg=C["text"], font=font(10), anchor="w")
        self._pattern_info.pack(side=tk.LEFT, padx=12)

        cv_wrap = tk.Frame(right, bg=C["border_dk"])
        cv_wrap.pack(fill=tk.BOTH, expand=True, pady=(6, 6))
        cv_inner = tk.Frame(cv_wrap, bg=C["output_bg"])
        cv_inner.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)
        self._pattern_canvas = tk.Canvas(cv_inner, bg=C["output_bg"],
                                         highlightthickness=0, borderwidth=0)
        self._pattern_canvas.pack(fill=tk.BOTH, expand=True)

        det_wrap = tk.Frame(right, bg=C["border_dk"])
        det_wrap.pack(fill=tk.X)
        det_inner = tk.Frame(det_wrap, bg=C["panel"])
        det_inner.pack(fill=tk.X, padx=1, pady=1)
        self._pattern_detail = tk.Label(
            det_inner, text="", bg=C["panel"], fg=C["text_dim"],
            font=font(9), anchor="w", justify="left", wraplength=760,
        )
        self._pattern_detail.pack(fill=tk.X, padx=10, pady=6)

    def _pattern_after_load(self):
        """快照渲染完再刷新一次标题，此时 K 线末日期已算好"""
        self._pattern_render_list()
        self._show_db_cutoff()

    def _snapshot_cut(self):
        """快照里所有 K 线的最后一天"""
        best = ""
        for lst in (getattr(self, "_pattern_watch", None) or [],
                    getattr(self, "_pattern_rec", None) or []):
            for item in lst:
                for row in (item.get("kline_data") or []):
                    d = str(row.get("d") or "")
                    if d > best:
                        best = d
        return best

    def _show_db_cutoff(self):
        """在推送信息标题栏标明本地行情库截止到哪一天（后台线程，不卡界面）"""
        def work():
            cut, hit, total = _db_last_date()

            def apply():
                try:
                    if not self._pattern_border.winfo_ismapped():
                        return
                except Exception:
                    return
                snap = getattr(self, "_pattern_kline_cut", "") or self._snapshot_cut()
                parts = ["推送信息"]
                pt = getattr(self, "_pattern_cache_time", "") or ""
                if pt:
                    parts.append("推送 %s" % pt[5:16])
                if cut:
                    parts.append("库截止 %s（%d/%d 只）" % (cut, hit, total))
                else:
                    parts.append("库截止 未知")
                if snap:
                    parts.append("图K线至 %s" % snap)
                text = " · ".join(parts)
                self.center_title.config(text=text)

            try:
                self.root.after(0, apply)
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def _pattern_load_async(self):
        def work():
            try:
                import json as _json
                cache_file = os.path.join(cfg.DATA_DIR, "cache", "last_push.json")
                if not os.path.exists(cache_file):
                    self.root.after(0, lambda: self._pattern_info.config(
                        text="暂无推送记录。请在策略2里运行一次推送。",
                        fg=C["text_dim"]))
                    return
                with open(cache_file, "r", encoding="utf-8") as f:
                    cache = _json.load(f)
                self._pattern_watch = cache.get("watch", [])
                self._pattern_rec = cache.get("rec", [])
                self._pattern_senti = cache.get("senti", 0)
                self._pattern_score = cache.get("score", 0)
                self._pattern_cache_time = cache.get("time", "")
                self._pattern_strategy = cache.get("strategy", "")
                self._pattern_data = {}
                self.root.after(0, self._pattern_after_load)
            except Exception:
                tb = traceback.format_exc()
                print(tb)
                self.root.after(0, lambda: self._pattern_info.config(
                    text="读取缓存失败（见终端）", fg="#e05252"))
        threading.Thread(target=work, daemon=True).start()

    def _pattern_render_list(self):
        lb = self._pattern_listbox
        lb.delete(0, "end")
        lb.insert("end", "── 观察池 %d 只 ──" % len(self._pattern_watch))
        for s in self._pattern_watch:
            lb.insert("end", "  %s %s" % (s["code"], s["name"]))
        lb.insert("end", "── 推荐池 %d 只 ──" % len(self._pattern_rec))
        for s in self._pattern_rec:
            lb.insert("end", "  %s %s" % (s["code"], s["name"]))
        self._pattern_info.config(
            text="情绪 %.0f/100  评分 %.0f" % (self._pattern_senti, self._pattern_score),
            fg=C["success"])
        if self._pattern_watch:
            lb.selection_set(1)
            self._pattern_on_select(None)
        elif self._pattern_rec:
            lb.selection_set(len(self._pattern_watch) + 2)
            self._pattern_on_select(None)

    def _pattern_on_select(self, e):
        sel = self._pattern_listbox.curselection()
        if not sel:
            return
        text = self._pattern_listbox.get(sel[0])
        if "──" in text:
            return
        parts = text.strip().split(" ", 1)
        if not parts or not parts[0]:
            return
        code = parts[0]
        target = None
        for s in self._pattern_watch:
            if s["code"] == code:
                target = (s, True); break
        if not target:
            for s in self._pattern_rec:
                if s["code"] == code:
                    target = (s, False); break
        if target:
            self._pattern_show(*target)

    def _pattern_live_plan(self, code):
        """按本地库最新收盘算一份出价计划（与策略2 同一套 make_plan）"""
        try:
            hfq = dp.load_local_data(code)
            if hfq is None or len(hfq) < 60:
                return None
            d = strategy2.add_indicators(hfq)
            row = d.iloc[-1]
            close = float(row["收盘"])
            raw = close
            if ("原始收盘" in d.columns and pd.notna(row.get("原始收盘"))
                    and float(row["原始收盘"]) > 0):
                raw = float(row["原始收盘"])
            offset = close - raw                      # 加法后复权：价 = 原始价 + 累计分红
            atr = float(row["ATR"]) if pd.notna(row["ATR"]) else 0.0
            ma20 = (float(row["MA20"]) - offset) if pd.notna(row["MA20"]) else 0.0
            plan = strategy2.make_plan(raw, atr, ma20, float(getattr(cfg, "CAPITAL", 3000)))
            if not plan or int(plan.get("shares") or 0) < 100:
                return None
            return plan
        except Exception:
            return None

    def _build_watch_view(self, parent):
        wrap = tk.Frame(parent, bg=C["bg_top"])
        wrap.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        left = tk.Frame(wrap, bg=C["menu_bg"], width=200)
        left.pack(side=tk.LEFT, fill=tk.Y)
        left.pack_propagate(False)
        lb_wrap = tk.Frame(left, bg=C["border_dk"])
        lb_wrap.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        lb_inner = tk.Frame(lb_wrap, bg=C["output_bg"])
        lb_inner.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)
        self._watch_list = tk.Listbox(lb_inner, bg=C["output_bg"], fg=C["text"],
                                      selectbackground=C["blue"], selectforeground="white",
                                      font=("Sans", 10), borderwidth=0, highlightthickness=0,
                                      activestyle="none")
        self._watch_list.pack(fill=tk.BOTH, expand=True)
        self._watch_list.bind("<<ListboxSelect>>", self._watch_on_select)
        tk.Frame(wrap, bg=C["border_hi"], width=1).pack(side=tk.LEFT, fill=tk.Y)

        right = tk.Frame(wrap, bg=C["bg_top"])
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        cv_box = tk.Frame(right, bg=C["border_dk"])
        cv_box.pack(fill=tk.BOTH, expand=True)
        cv_inner = tk.Frame(cv_box, bg=C["output_bg"])
        cv_inner.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)
        self._watch_canvas = tk.Canvas(cv_inner, bg=C["output_bg"],
                                       highlightthickness=0, bd=0)
        self._watch_canvas.pack(fill=tk.BOTH, expand=True)
        self._watch_canvas.bind("<Configure>", lambda e: self._watch_redraw())
        self._watch_last = None

        info_box = tk.Frame(right, bg=C["border_dk"])
        info_box.pack(fill=tk.X, pady=(6, 0))
        inner = tk.Frame(info_box, bg=C["panel"])
        inner.pack(fill=tk.X, padx=1, pady=1)
        self._watch_rows = []
        for _i in range(11):
            _lb = tk.Label(inner, text="", bg=C["panel"], fg=C["text"], font=font(9),
                           anchor="w", justify="left")
            _lb.pack(fill=tk.X, padx=14, pady=1)
            self._watch_rows.append(_lb)
        self._watch_btn = tk.Button(inner, text="开始跟踪", command=self._watch_toggle,
                                    bg=C["panel2"], fg=C["text"], font=font(10),
                                    relief="flat", cursor="hand2")
        self._watch_btn.pack(fill=tk.X, padx=14, pady=(8, 10))

    def _watch_chart(self, a, df):
        def _apply():
            self._watch_last = (a, df)
            self._watch_draw_intraday()
        try:
            self.root.after(0, _apply)
        except Exception:
            pass

    def _watch_redraw(self):
        if getattr(self, "_watch_last", None):
            self._watch_draw_intraday()

    def _watch_draw_intraday(self):
        cv = getattr(self, "_watch_canvas", None)
        last = getattr(self, "_watch_last", None)
        if cv is None or not last:
            return
        a, df = last
        try:
            cv.delete("all")
            if df is None or len(df) == 0:
                return
            d = df.copy()
            today = d["时间"].dt.date.max()
            t = d[d["时间"].dt.date == today].reset_index(drop=True)
            if t.empty:
                return
            W = cv.winfo_width()
            H = cv.winfo_height()
            if W < 80 or H < 60:
                self.root.after(120, self._watch_draw_intraday)
                return
            pt, pb, pl, pr = 14, 20, 8, 60
            cw = W - pl - pr
            ch = H - pt - pb
            if cw < 40 or ch < 30:
                return
            hi = float(t["高"].max())
            lo = float(t["低"].min())
            pcv = a.get("prev_close")
            if pcv:
                hi = max(hi, pcv)
                lo = min(lo, pcv)
            rng = (hi - lo) or 0.001
            hi += rng * 0.06
            lo -= rng * 0.06
            rng = hi - lo

            def y_of(v):
                return pt + (hi - v) / rng * ch

            n = len(t)
            step = cw / max(n, 1)
            bw = max(min(step * 0.62, 14), 1.5)
            for i in range(n):
                o = float(t["开"].iloc[i])
                h = float(t["高"].iloc[i])
                l = float(t["低"].iloc[i])
                c = float(t["收"].iloc[i])
                cx = pl + (i + 0.5) * step
                color = "#ff4040" if c >= o else "#00e676"
                cv.create_line(cx, y_of(h), cx, y_of(l), fill=color, width=1)
                bt = min(y_of(o), y_of(c))
                bh = max(abs(y_of(c) - y_of(o)), 1)
                cv.create_rectangle(cx - bw / 2, bt, cx + bw / 2, bt + bh,
                                    fill=color, outline=color)
            if pcv:
                yp = y_of(pcv)
                cv.create_line(pl, yp, W - pr, yp, fill="#888888", dash=(4, 4))
                cv.create_text(W - pr + 4, yp, text="昨收 %.3f" % pcv, fill="#888888",
                               anchor="w", font=("Courier", 8))
            vw = a.get("vwap")
            if vw:
                yv = y_of(vw)
                cv.create_line(pl, yv, W - pr, yv, fill="#ffeb3b", dash=(2, 3))
                cv.create_text(W - pr + 4, yv, text="均价 %.3f" % vw, fill="#ffeb3b",
                               anchor="w", font=("Courier", 8))
            cv.create_text(W - pr + 4, pt + 2, text="%.3f" % float(t["高"].max()),
                           fill="white", anchor="nw", font=("Courier", 8))
            cv.create_text(W - pr + 4, H - pb - 2, text="%.3f" % float(t["低"].min()),
                           fill="white", anchor="sw", font=("Courier", 8))
            for i in sorted(set([0, n // 2, n - 1])):
                cv.create_text(pl + (i + 0.5) * step, H - 6,
                               text=t["时间"].iloc[i].strftime("%H:%M"),
                               fill="#888888", font=("Sans", 8))
            cv.create_text(pl + 4, pt + 2, text="今日 5 分钟  %d 根" % n,
                           fill="#888888", anchor="nw", font=("Sans", 8))
        except Exception:
            pass

    def _watch_load_list(self):
        items = []
        try:
            with open(os.path.join(cfg.CACHE_DIR, "last_push.json"), "r", encoding="utf-8") as f:
                d = json.load(f)
            for side, arr in (("观察", d.get("watch") or []), ("推荐", d.get("rec") or [])):
                for it in arr:
                    items.append((it.get("code"), it.get("name") or "", side))
        except Exception:
            items = []
        self._watch_items = items
        self._watch_list.delete(0, tk.END)
        for code, name, side in items:
            self._watch_list.insert(tk.END, "%s  %s  [%s]" % (code, name, side))
        if not items:
            self._watch_list.insert(tk.END, "（暂无数据）")

    def _watch_on_select(self, e=None):
        sel = self._watch_list.curselection()
        if not sel:
            return
        items = getattr(self, "_watch_items", [])
        if sel[0] >= len(items):
            return
        code = items[sel[0]][0]
        self._watch_code = code
        if self._watch_rows:
            self._watch_rows[0].config(text="%s %s" % (code, items[sel[0]][1]))
        threading.Thread(target=self._watch_preview, args=(code,), daemon=True).start()

    def _watch_preview(self, code):
        try:
            from core import watcher
            df = watcher.refresh(code)
            if df is None or len(df) == 0:
                self._watch_push("没有分钟线数据")
                return
            a = watcher.analyze(code, df)
            for line in watcher.format_lines(a):
                self._watch_push(line)
            self._watch_chart(a, df)
        except Exception as e:
            self._watch_push("读取失败: %s" % e)

    def _watch_toggle(self):
        flag = getattr(self, "_watch_flag", None)
        if flag and not flag.get("stop"):
            flag["stop"] = True
            self._watch_btn.config(text="开始跟踪")
            self._watch_push("信息跟踪已停止")
            return
        code = getattr(self, "_watch_code", None) or self._pattern_current
        if not code:
            messagebox.showinfo("提示", "先在票列表里选一只票")
            return
        plan = None
        try:
            plan = self._pattern_live_plan(code)
        except Exception:
            plan = None
        stop = plan.get("stop") if plan else None
        target = plan.get("target") if plan else None
        levels = {code: {"stop": stop, "target": target, "name": ""}}
        self._watch_flag = {"stop": False}
        self._watch_buf = []
        self._watch_btn.config(text="停止跟踪")
        self._watch_push("信息跟踪 %s   止损 %s / 目标 %s" % (
            code, ("%.3f" % stop) if stop else "未定", ("%.3f" % target) if target else "未定"))
        threading.Thread(target=self._watch_run, args=(code, levels), daemon=True).start()

    def _watch_run(self, code, levels):
        try:
            from core import watcher
            lv = levels.get(code) or {}
            df = watcher.refresh(code)
            a = watcher.analyze(code, df, lv.get("stop"), lv.get("target"), lv.get("name", ""))
            for line in watcher.format_lines(a):
                self._watch_push(line)
            self._watch_chart(a, df)
            watcher.loop([code], levels, 60, out=self._watch_push,
                         on_data=self._watch_chart,
                         # 面板只做界面展示，不能真的推微信（loop 默认 push=True）
                         push=False,
                         should_stop=lambda: self._watch_flag.get("stop", True))
        except Exception as e:
            self._watch_push("信息跟踪出错: %s" % e)

    def _watch_push(self, text):
        def _apply():
            try:
                self.log.insert(tk.END, text + "\n")
                self.log.see(tk.END)
                self._watch_buf.append(text)
                del self._watch_buf[:-len(self._watch_rows)]
                for _i, _lb in enumerate(self._watch_rows):
                    _lb.config(text=self._watch_buf[_i] if _i < len(self._watch_buf) else "")
            except Exception:
                pass
        try:
            self.root.after(0, _apply)
        except Exception:
            pass

    def _pattern_plan_lines(self, plan):
        if not plan:
            return []
        return [
            ("entry", "买入 %.3f　%d份 ≈%d元" % (plan["entry"], plan["shares"], plan["amount"])),
            ("stop", "止损 %.3f（−%.1f%%）" % (plan["stop"], plan["stop_pct"])),
            ("target", "目标 %.3f（+%.1f%%）" % (plan["target"], plan["target_pct"])),
            ("be", "保本 ≥%.3f→止损%.3f" % (plan["be_trigger"], plan["be_price"])),
            ("abandon", "放弃 次日开盘≥%.3f" % plan["abandon_open"]),
            ("odds", "赔率 %.2f　持有≤%d日" % (plan["odds"], plan["time_stop_days"])),
            ("fee", "扣费 盈+%d 亏−%d" % (plan["win"], plan["loss"])),
        ]

    def _pattern_update_plan(self, s):
        rows = getattr(self, "_plan_rows", None)
        if not rows:
            return
        for lb in rows.values():
            lb.config(text="")
        plan = self._pattern_live_plan(s["code"])
        if plan:
            for k, t in self._pattern_plan_lines(plan):
                rows[k].config(text=t)
            return
        price, stop, target = s.get("price"), s.get("stop_loss"), s.get("target_price")
        if price:
            rows["entry"].config(text="买入 %.3f（快照价）" % float(price))
            if stop:
                rows["stop"].config(text="止损 %.3f" % float(stop))
            if target:
                rows["target"].config(text="目标 %.3f" % float(target))
            rows["fee"].config(text="无实时计划（数据不足或不够1手）")
        else:
            rows["entry"].config(text="暂无出价计划")

    def _pattern_show(self, s, is_watch):
        side = "观察池" if is_watch else "推荐池"
        self._pattern_info.config(
            text="%s  %s  [%s]  买点评分 %s" % (
                s["code"], s["name"], side, s.get("buy_score", 0)))
        self._pattern_current = s["code"]
        self._pattern_draw_kline(s["code"])
        self._pattern_update_plan(s)
        parts = []
        if s.get("extra_info"):
            parts.append(s["extra_info"])
        try:
            bd = report._buy_detail_str(s.get("buy_detail"))
            if bd:
                parts.append("五维: " + bd)
        except Exception:
            pass
        self._pattern_detail.config(text="\n".join(parts) or "（无附加信息）")

    def _pattern_live_kline(self, code, cache_kl):
        """K线以本地库为准。last_push.json 里的 kline_data 是推送那一刻固化的，
        库更新后不会跟着变（表现为图上永远缺最新几根），所以这里用本地 CSV 重算最后 30 根。"""
        try:
            hfq = dp.load_local_data(code)
            if hfq is None or len(hfq) < 25 or "原始收盘" not in hfq.columns:
                return cache_kl
            qfq = dp.get_qfq_display(code, hfq)
            if qfq is None or len(qfq) < 25:
                return cache_kl
            d = qfq.copy()
            d["日期"] = pd.to_datetime(d["日期"], errors="coerce")
            d = d.dropna(subset=["日期"]).sort_values("日期").reset_index(drop=True)
            d = d[d["日期"].dt.weekday < 5].reset_index(drop=True)
            if len(d) < 25:
                return cache_kl
            d["MA5"] = d["收盘"].rolling(5).mean()
            d["MA10"] = d["收盘"].rolling(10).mean()
            d["MA20"] = d["收盘"].rolling(20).mean()
            out = []
            for _, r in d.tail(30).iterrows():
                def _f(k):
                    v = r[k]
                    return float(v) if pd.notna(v) else None
                out.append({"d": r["日期"].strftime("%Y-%m-%d"),
                            "o": _f("开盘"), "h": _f("最高"),
                            "l": _f("最低"), "c": _f("收盘"),
                            "m5": _f("MA5"), "m10": _f("MA10"),
                            "m20": _f("MA20")})
            return out or cache_kl
        except Exception:
            return cache_kl

    def _pattern_draw_kline(self, code):
        cv = self._pattern_canvas
        cv.delete("all")
        target = None
        for s in self._pattern_watch + self._pattern_rec:
            if s["code"] == code:
                target = s
                break
        if not target:
            return
        kl = self._pattern_live_kline(code, target.get("kline_data") or [])
        self._pattern_kline_cut = str(kl[-1].get("d") or "") if kl else ""
        if not kl:
            W = cv.winfo_width() or 400
            H = cv.winfo_height() or 300
            cv.create_text(W//2, H//2,
                           text="缓存中无 K 线数据（请重跑一次策略2推送）",
                           fill="#888", font=("Sans", 11))
            return
        if cv.winfo_width() < 100:
            self.root.after(80, lambda c=code: self._pattern_draw_kline(c))
            return
        self._pattern_draw_from_cache(cv, kl)

    def _pattern_draw_from_cache(self, cv, kl):
        W = cv.winfo_width(); H = cv.winfo_height()
        pt, pb, pl, pr = 28, 26, 12, 68
        cw = W - pl - pr; ch = H - pt - pb
        if cw < 50 or ch < 50:
            return
        vals = []
        for row in kl:
            for k in ("h", "l", "m5", "m10", "m20"):
                v = row.get(k)
                if v is not None:
                    vals.append(v)
        if not vals:
            return
        pmax, pmin = max(vals), min(vals)
        rng = pmax - pmin or 1

        def y_of(pv):
            return pt + (pmax - pv) / rng * ch

        def x_of(i):
            return pl + (i + 0.5) * (cw / len(kl))

        cw_c = max(cw / len(kl) * 0.6, 3)
        for i, row in enumerate(kl):
            o, h, l, c = row.get("o"), row.get("h"), row.get("l"), row.get("c")
            if None in (o, h, l, c):
                continue
            cx = x_of(i)
            yo, yh, yl, yc = y_of(o), y_of(h), y_of(l), y_of(c)
            bt = min(yo, yc); bh = max(abs(yc - yo), 1)
            color = "#ff4040" if c >= o else "#00e676"
            cv.create_line(cx, yh, cx, yl, fill=color, width=1)
            cv.create_rectangle(cx - cw_c/2, bt, cx + cw_c/2, bt + bh,
                                fill=color, outline=color)

        for key, color in (("m5", "#ffeb3b"), ("m10", "#40c4ff"), ("m20", "#e040fb")):
            pts = []
            for i, row in enumerate(kl):
                v = row.get(key)
                if v is not None:
                    pts.extend([x_of(i), y_of(v)])
            if len(pts) >= 4:
                cv.create_line(*pts, fill=color, width=2)

        cv.create_text(W-4, pt+2, text="%.3f" % pmax, fill="white",
                       anchor="ne", font=("Courier", 9))
        cv.create_text(W-4, H-pb-2, text="%.3f" % pmin, fill="white",
                       anchor="se", font=("Courier", 9))
        fd = kl[0]["d"][5:] if kl[0].get("d") else ""
        ld = kl[-1]["d"][5:] if kl[-1].get("d") else ""
        cv.create_text(pl, H-6, text=fd, fill="#888", anchor="w", font=("Sans", 9))
        cv.create_text(W-pr, H-6, text=ld, fill="#888", anchor="e", font=("Sans", 9))
        cv.create_text(10, 10, text="MA5 MA10 MA20", fill="#ffeb3b",
                       anchor="nw", font=("Sans", 9))

    def _switch_center(self, mode, save=True):
        for b in (self._out_border, self._form_border, self._pattern_border, self.watch_border):
            b.pack_forget()
        self._switch_btn_output.set_pressed(mode == "output")
        self._switch_btn_form.set_pressed(mode == "form")
        self._switch_btn_pattern.set_pressed(mode == "pattern")

        if mode == "output":
            self._unbind_spinner_keys()
            self._out_border.pack(fill=tk.BOTH, expand=True, pady=(6, 0))
            self.center_title.config(text="数据输出")
        elif mode == "watch":
            self._unbind_spinner_keys()
            self.watch_border.pack(fill=tk.BOTH, expand=True, pady=(6, 0))
            self.center_title.config(text="信息跟踪 · 5 分钟")
            self._watch_load_list()
        elif mode == "pattern":
            self._unbind_spinner_keys()
            self._pattern_border.pack(fill=tk.BOTH, expand=True, pady=(6, 0))
            self.center_title.config(text="推送信息 · 上次推送快照")
            self._show_db_cutoff()
            self._pattern_loaded = True
            self._pattern_load_async()      # 每次进来都重读 last_push.json，保证是最近一次策略2
        else:
            self._form_border.pack(fill=tk.BOTH, expand=True, pady=(6, 0))
            self.center_title.config(text="操作面板")
        if save:
            self.ui_state["center_mode"] = mode
            _save_ui_state(self.ui_state)

    def _show_form(self, title, build_func):
        for w in self.form_view.winfo_children():
            w.destroy()
        inner_border = tk.Frame(self.form_view, bg=C["panel_hi"])
        inner_border.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)
        inner = tk.Frame(inner_border, bg=C["panel"])
        inner.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)
        content = tk.Frame(inner, bg=C["panel"])
        content.pack(fill=tk.BOTH, expand=True, padx=36, pady=28)
        tk.Label(
            content, text=title, bg=C["panel"], fg=C["text"],
            font=font(14, "bold"),
        ).pack(anchor="w", pady=(0, 20))
        build_func(content)
        self.form_view.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)
        self._switch_center("form")

    def _render_out(self, text):
        """任务输出写入日志：@@PROGRESS 行原地刷新成一行进度条；回车符只保留最后一段（PANEL_PROGRESS）"""
        text = getattr(self, "_out_carry", "") + text
        self._out_carry = ""
        lines = text.split("\n")
        tail = lines.pop()                      # 还没收到换行的半行
        if tail.startswith("@"):                # 可能是被拆开的进度标记，留到下次拼
            self._out_carry, tail = tail, ""
        out = []
        for ln in lines:
            if "\r" in ln:
                parts = [p for p in ln.split("\r") if p]
                ln = parts[-1] if parts else ""
            if ln.startswith("@@PROGRESS "):
                if out:
                    self.log.insert(tk.END, "".join(out))
                    out = []
                self._progress_line(ln)
            else:
                out.append(ln + "\n")
        if tail:
            out.append(tail.rsplit("\r", 1)[-1])
        if out:
            self.log.insert(tk.END, "".join(out))
        self.log.see(tk.END)

    def _progress_line(self, ln):
        import time as _t
        try:
            _, frac, *rest = ln.split(" ", 2)
            k, n = (int(x) for x in frac.split("/"))
        except ValueError:
            return
        name = rest[0] if rest else ""
        if k == 0 or not hasattr(self, "_prog_t0"):
            self.log.tag_remove("prog", "1.0", tk.END)      # 新一轮，旧进度行不再刷新
            self._prog_t0 = _t.time()
        used = _t.time() - self._prog_t0
        fmt = lambda s: f"{int(s) // 60}:{int(s) % 60:02d}"
        w = 24
        fill = round(w * k / n) if n else w
        s = (f"抓取 {'█' * fill}{'░' * (w - fill)} {k}/{n} {(k * 100 // n) if n else 100:>3}%  "
             f"{name}  已用 {fmt(used)}")
        if 0 < k < n:
            s += f"  剩约 {fmt(used / k * (n - k))}"
        s += "\n"
        r = self.log.tag_ranges("prog")
        if r:
            start = str(r[0])
            self.log.delete(r[0], r[1])
            self.log.insert(start, s, "prog")
        else:
            self.log.insert(tk.END, s, "prog")
            try:
                self.log.tag_configure("prog", foreground=C["blue_lt"])
            except Exception:
                pass
        if k >= n:
            self.log.tag_remove("prog", "1.0", tk.END)      # 完成后定格

    def _write_log(self, text):
        self.log.insert(tk.END, text)
        self.log.see(tk.END)

    def _clear_log(self):
        self.log.delete("1.0", tk.END)
        self._write_log("输出已清空\n")

    def set_status(self, text, color=None):
        self.status_label.config(text=text, fg=color or C["text_dim"])

    def run_task(self, task_name, display_name, args=None):
        if self.running:
            messagebox.showwarning("提示", "已有任务运行中，请等待", parent=self.root)
            return
        self.running = True
        self.set_status(f"运行中: {display_name}", C["blue_lt"])
        self._switch_center("output")
        self._write_log(f"\n{'─' * 50}\n{display_name}\n{'─' * 50}\n")
        self.task_queue = mp.Queue()
        p = mp.Process(target=_worker_entry, args=(task_name, args or {}, self.task_queue))
        p.daemon = True
        self.task_proc = p
        p.start()
        self._poll_queue(display_name)

    def _drain_queue(self):
        buffer = []
        finished = False
        error_data = None
        if self.task_queue is None:
            return buffer, finished, error_data
        while True:
            try:
                msg_type, data = self.task_queue.get_nowait()
            except Exception:
                break
            if msg_type == "__out__":
                buffer.append(data)
            elif msg_type == "__done__":
                finished = True
            elif msg_type == "__error__":
                error_data = data
                finished = True
        return buffer, finished, error_data

    def _poll_queue(self, display_name):
        def poll():
            buffer, finished, error_data = self._drain_queue()
            if buffer:
                try:
                    self._render_out("".join(buffer))
                    self.log.see(tk.END)
                except Exception:
                    pass
            if error_data:
                try:
                    self.log.insert(tk.END, f"\n[错误]\n{error_data}")
                    self.log.see(tk.END)
                except Exception:
                    pass
            proc = getattr(self, "task_proc", None)
            alive = proc is not None and proc.is_alive()
            if finished or not alive:
                if not finished:
                    extra, finished2, error2 = self._drain_queue()
                    if extra:
                        try:
                            self._render_out("".join(extra))
                            self.log.see(tk.END)
                        except Exception:
                            pass
                    if error2:
                        try:
                            self.log.insert(tk.END, f"\n[错误]\n{error2}")
                            self.log.see(tk.END)
                        except Exception:
                            pass
                    if not finished2:
                        self._write_log("\n[警告] 任务进程已结束（未收到完成信号）\n")
                self._task_done(display_name)
                return
            self.root.after(100, poll)
        self.root.after(100, poll)

    def _task_done(self, display_name):
        proc = getattr(self, "task_proc", None)
        if proc is not None:
            try:
                proc.join(timeout=1)
            except Exception:
                pass
        self.task_proc = None
        self.running = False
        if display_name == "抓取数据" or display_name == "清空数据":
            _invalidate_etf_names()
        self.set_status(f"完成: {display_name}", C["success"])
        self._write_log(f"\n{display_name} 完成\n")
        if display_name == "策略2":
            self._pattern_loaded = True
            self._pattern_load_async()      # 跑完立即把推送信息换成这次的结果
            self._write_log("推送信息已同步到本次策略2结果\n")

    def on_fetch_data(self):
        self.run_task("fetch_data", "抓取数据")

    def on_view_data(self):
        self.run_task("view_data", "查看数据")

    def on_show_tree(self):
        self.run_task("show_tree", "查看结构")

    def on_view_cache(self):
        self._switch_center("output")
        self._write_log(f"\n缓存目录: {cfg.CACHE_DIR}\n")
        if not os.path.exists(cfg.CACHE_DIR):
            self._write_log("  不存在\n")
            return
        items = sorted(os.listdir(cfg.CACHE_DIR))
        if not items:
            self._write_log("  （空）\n")
            return
        for f in items:
            p = os.path.join(cfg.CACHE_DIR, f)
            try:
                if os.path.isdir(p):
                    n = len(os.listdir(p))
                    self._write_log(f"  {f}/  {n} 项\n")
                else:
                    self._write_log(f"  {f}  {os.path.getsize(p)} 字节\n")
            except Exception as e:
                self._write_log(f"  {f}  读取失败: {e}\n")

    def on_clear_cache(self):
        # 这些是真实台账/历史，不是缓存，清缓存绝不能碰
        keep_files = {"ui_state.json", "forward_records.json",
                      "watch_state.json", "watch_alert.log"}
        if not messagebox.askyesno(
            "确认",
            "清空缓存？\n\n"
            "会删除：行情列表缓存、前复权缓存、推送快照、分时缓存。\n"
            "不会删除：前向验证台账、观察池历史、跟踪状态、界面状态。\n"
            "（不影响行情 CSV）",
            parent=self.root,
        ):
            return
        if os.path.exists(cfg.CACHE_DIR):
            for f in os.listdir(cfg.CACHE_DIR):
                if f in keep_files or f.startswith("history_"):
                    continue
                p = os.path.join(cfg.CACHE_DIR, f)
                try:
                    if os.path.isfile(p):
                        os.remove(p)
                    elif os.path.isdir(p):
                        if f == "qfq":
                            shutil.rmtree(p)
                        elif f == "minute":
                            for sub in os.listdir(p):
                                sp = os.path.join(p, sub)
                                if os.path.isfile(sp):
                                    os.remove(sp)
                except Exception:
                    pass
        self._switch_center("output")
        self._write_log("缓存已清空（保留前向台账、观察池历史、跟踪状态、ui_state.json）\n")

    def on_clear_data(self):
        msg = f"即将清空全部本地行情数据:\n{cfg.ETF_DATA_DIR}\n\n此操作不可恢复。"
        if not messagebox.askyesno("确认", msg, parent=self.root):
            return
        if not messagebox.askyesno("再次确认", "真的要删除全部 CSV 数据吗？", parent=self.root):
            return
        self.run_task("clear_data", "清空数据")

    def on_run_strategy2(self):
        self.run_task("strategy2", "策略2")

    def on_check_holdings(self):
        self.run_task("holdings", "持仓检查")

    def on_forward_log(self):
        self.run_task("forward", "前向记录")

    def _bt_get(self):
        try:
            return int(round(float(cfg.CAPITAL)))
        except Exception:
            return 3000

    def _bt_save(self, v):
        self._bt_job = None
        try:
            # 2026-12-01：资金改持久化到 <app_home>/config/app_config.json（settings.set_capital），
            # 不再回写 settings.py —— 冻结打包后 settings.py 在 _internal 里，回写会随升级丢失。
            if hasattr(cfg, "set_capital"):
                cfg.set_capital(int(v))
            else:
                cfg.CAPITAL = int(v)
        except Exception as e:
            if hasattr(self, "_bt_note"):
                self._bt_note.config(text=f"保存失败: {e}")
            return
        if hasattr(self, "status_label"):
            self.status_label.config(text=f"回测资金 {int(v):,} 元")

    def _bt_refresh(self):
        if hasattr(self, "_bt_lbl"):
            self._bt_lbl.config(text=f"{self._bt_value:,}")

    def _bt_step(self, direction, event=None):
        mult = 10 if (event is not None and getattr(event, "state", 0) & 0x0001) else 1
        v = max(self.BT_MIN, min(self.BT_MAX, self._bt_value + direction * self.BT_STEP * mult))
        if v == self._bt_value:
            return "break"
        self._bt_value = v
        self._bt_refresh()
        if getattr(self, "_bt_job", None):
            try:
                self._capital_wrap.after_cancel(self._bt_job)
            except Exception:
                pass
        self._bt_job = self._capital_wrap.after(600, lambda: self._bt_save(self._bt_value))
        return "break"

    def _bt_wheel(self, event):
        return self._bt_step(1 if getattr(event, "delta", 0) > 0 else -1, event)

    def _build_menu_capital(self, parent):
        """左列最底下：回测资金（滚轮调整，只作回测/仓位参数，不记账）"""
        old = getattr(self, "_capital_wrap", None)
        if old is not None:
            try:
                old.destroy()
            except Exception:
                pass

        wrap = tk.Frame(parent, bg=C["panel"])
        wrap.pack(side=tk.BOTTOM, fill=tk.X, padx=8, pady=(10, 12))
        self._capital_wrap = wrap
        tk.Frame(wrap, bg=C["border_hi"], height=1).pack(fill=tk.X, pady=(0, 8))

        tk.Label(wrap, text="回测资金", bg=C["panel"], fg=C["text"],
                 font=("Sans", 10, "bold")).pack(anchor="w")

        row = tk.Frame(wrap, bg=C["panel"])
        row.pack(anchor="w", pady=(6, 0))

        self._bt_value = self._bt_get()
        self._bt_job = None
        self._bt_lbl = tk.Label(
            row, text="", bg=C.get("panel2", C["panel"]), fg=C["text"],
            font=("Sans", 15, "bold"), padx=8, pady=2, cursor="sb_v_double_arrow",
        )
        self._bt_lbl.pack(side=tk.LEFT)
        tk.Label(row, text="元", bg=C["panel"], fg=C["text_mute"],
                 font=("Sans", 8)).pack(side=tk.LEFT, padx=(6, 0))

        self._bt_note = tk.Label(wrap, text="滚轮调整 · 按住 Shift 加速", bg=C["panel"],
                                 fg=C["text_mute"], font=("Sans", 8))
        self._bt_note.pack(anchor="w", pady=(4, 0))

        for w in (wrap, row, self._bt_lbl):
            w.bind("<MouseWheel>", self._bt_wheel)
            w.bind("<Button-4>", lambda e: self._bt_step(+1, e))
            w.bind("<Button-5>", lambda e: self._bt_step(-1, e))

        self._bt_refresh()

    # --- 兼容旧调用点（总资产/加入提出已移除）---
    def _load_capital(self):
        return self._bt_get()

    def _save_capital(self, value):
        self._bt_value = int(value)
        self._bt_refresh()
        self._bt_save(int(value))

    # 说明（2026-11-25 清理 4.5）：原 _cap_value/_cap_set/_cap_refresh/_asset_refresh/_asset_apply
    # 五个空方法已删除——它们是"本金/总资产"模块的残骸，全项目零调用点（grep 各命中 1 次即定义本身）。
    # 保留 _load_capital/_save_capital 两个薄封装，因为名字仍能表达意图，删了要改文档。
    # === 资金菜单区（结束）===



def main():
    try:
        mp.set_start_method("spawn")
    except RuntimeError:
        pass
    root = tk.Tk()
    QuantPanel(root)
    root.mainloop()


if __name__ == "__main__":
    main()
