#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""备份面板 v2.0：快照回档 + Git 版本，一个窗口两个标签
快照存放在 py_envs/归档/backup/

  venv/bin/python 操控面板/备份面板.py                打开界面
  venv/bin/python 操控面板/备份面板.py --backup 备注   命令行备份（原 回档管理.py --backup）
  venv/bin/python 操控面板/备份面板.py --list         列出全部快照

2026-10-28 合并：本文件已并入原 回档管理.py 与 git管理.py，不再依赖那两个文件。
"""
import os
import re
import sys
import json
import time
import queue
import shutil
import tarfile
import datetime
import tempfile
import threading
import traceback
import subprocess
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, scrolledtext, simpledialog

ROOT = Path(__file__).resolve().parent.parent          # py_envs
BDIR = ROOT / "归档" / "backup"
SELF_REL = Path(__file__).resolve().relative_to(ROOT)  # 回档时不覆盖自己
INDEX_FILE = BDIR / ".index.json"
SKIP_DIRS = {"venv", "归档", ".backup", "backup", "__pycache__", ".git", ".mypy_cache", ".idea"}
NAME_RE = re.compile(r"^(\d{8})_(\d{6})(?:_(.*))?\.tar\.gz$")
KEEP_LATEST = 5


# ==================== 快照核心 ====================

def fmt_size(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.2f} GB"


def _load_index():
    try:
        return json.loads(INDEX_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_index(idx):
    try:
        BDIR.mkdir(exist_ok=True)
        INDEX_FILE.write_text(json.dumps(idx, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


def list_snapshots():
    idx = _load_index()
    out = []
    if not BDIR.is_dir():
        return out
    for p in BDIR.glob("*.tar.gz"):
        m = NAME_RE.match(p.name)
        if not m:
            continue
        d, t, note = m.groups()
        try:
            dt = datetime.datetime.strptime(d + t, "%Y%m%d%H%M%S")
        except ValueError:
            continue
        out.append({
            "path": p, "name": p.name, "dt": dt,
            "date": dt.strftime("%Y-%m-%d"), "time": dt.strftime("%H:%M:%S"),
            "note": note or "", "size": p.stat().st_size,
            "files": idx.get(p.name, {}).get("files"),
        })
    # 排序：先按备注分组（升序），同组内按时间倒序（最新在上）
    out.sort(key=lambda s: s["dt"], reverse=True)
    out.sort(key=lambda s: (s["note"] == "", s["note"]))   # 空备注沉到最后
    return out


def make_backup(note="", log=print):
    """打包整个项目（不含 venv/归档/__pycache__），先写 .part 再改名，避免半成品"""
    BDIR.mkdir(exist_ok=True)
    note = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", note or "").strip("_")[:30]
    while True:
        ts = time.strftime("%Y%m%d_%H%M%S")
        out = BDIR / (f"{ts}_{note}.tar.gz" if note else f"{ts}.tar.gz")
        if not out.exists():
            break
        time.sleep(1)
    tmp = out.with_name(out.name + ".part")
    total = 0
    for _r, _d, _f in os.walk(ROOT):
        _d[:] = [x for x in _d if x not in SKIP_DIRS]
        total += sum(1 for x in _f if not x.endswith(".pyc") and ".bak_" not in x)
    n = 0
    log(f"开始打包 共 {total} 个文件 -> {tmp.name}\n")
    try:
        with tarfile.open(tmp, "w:gz") as tar:
            for root, dirs, files in os.walk(ROOT):
                dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
                for fn in sorted(files):
                    if fn.endswith(".pyc") or ".bak_" in fn:
                        continue
                    p = Path(root) / fn
                    tar.add(p, arcname=str(p.relative_to(ROOT)))
                    n += 1
                    if n % 20 == 0 or n == total:
                        _pct = 100 * n / total if total else 100
                        log(f"\r  已打包 {n}/{total} ({_pct:.0f}%)")
        log("\n")
        tmp.rename(out)
    except (Exception, KeyboardInterrupt):
        tmp.unlink(missing_ok=True)
        log(f"\n打包中断，已清理临时文件 {tmp.name}\n")
        raise
    idx = _load_index()
    idx[out.name] = {"files": n}
    _save_index(idx)
    log(f"已备份 {n} 个文件 -> {out.name}  ({fmt_size(out.stat().st_size)})\n")
    return out


def view_snapshot(path, log=print):
    with tarfile.open(path, "r:gz") as tar:
        members = [m for m in tar.getmembers() if m.isfile()]
    groups = {}
    for m in members:
        top = m.name.split("/", 1)[0] if "/" in m.name else "(根目录)"
        g = groups.setdefault(top, [0, 0])
        g[0] += 1
        g[1] += m.size
    log(f"{Path(path).name}\n共 {len(members)} 个文件\n")
    for top, (n, size) in sorted(groups.items()):
        log(f"  {top:<16} {n:>5} 个  {fmt_size(size)}\n")
    code = sorted((m for m in members
                   if m.name.endswith((".py", ".json")) and not m.name.startswith("data/")),
                  key=lambda x: x.name)
    if code:
        log("代码与配置：\n")
        for m in code:
            log(f"  {m.name}  {fmt_size(m.size)}\n")
    idx = _load_index()
    idx.setdefault(Path(path).name, {})["files"] = len(members)
    _save_index(idx)


def restore_snapshot(path, code_only, log=print):
    """先自动备份当前状态，再解压到临时目录逐个覆盖；code_only 时跳过 data/"""
    log("回档前先备份当前状态...\n")
    make_backup("回档前自动", log)
    n = skipped = 0
    with tempfile.TemporaryDirectory() as tmpd:
        with tarfile.open(path, "r:gz") as tar:
            try:
                tar.extractall(tmpd, filter="data")
            except TypeError:
                for m in tar.getmembers():
                    if m.name.startswith("/") or ".." in Path(m.name).parts:
                        raise RuntimeError(f"快照含不安全路径: {m.name}")
                tar.extractall(tmpd)
        tmpd = Path(tmpd)
        for f in sorted(tmpd.rglob("*")):
            if not f.is_file():
                continue
            rel = f.relative_to(tmpd)
            if rel == SELF_REL:
                continue
            if code_only and rel.parts and rel.parts[0] == "data":
                skipped += 1
                continue
            dest = ROOT / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dest)
            n += 1
    log(f"已还原 {n} 个文件" + (f"，跳过 data/ 下 {skipped} 个" if skipped else "") + "\n")
    log("回档前的状态已存为「回档前自动」快照，回错了可以再回档一次撤销。\n")


def delete_snapshots(paths):
    idx = _load_index()
    n = 0
    for p in paths:
        p = Path(p)
        if p.resolve().parent != BDIR.resolve():      # 只允许删 归档/backup/ 下的快照
            continue
        try:
            p.unlink()
            n += 1
        except FileNotFoundError:
            pass
        idx.pop(p.name, None)
    _save_index(idx)
    return n


# ==================== 界面风格（同量化面板）====================

C = {
    "bg_top": "#0f1216", "bg": "#161a1f", "panel": "#1e242b", "panel2": "#252c34",
    "panel_hi": "#2c343d", "border_dk": "#0a0d11", "border": "#2a323b",
    "border_hi": "#3a444f", "menu_bg": "#12161b",
    "blue_lt": "#5a92c7", "blue": "#3d78a8", "blue_hov": "#4d8abe", "blue_dk": "#244d73",
    "red_lt": "#c86060", "red": "#a84a4a", "red_hov": "#b85a5a", "red_dk": "#6a2a2a",
    "text": "#d0d6dd", "text_dim": "#7a828c", "text_mute": "#4a5158",
    "output_bg": "#0b0e12", "output_tx": "#9aa8b6", "success": "#4a9a6a",
}


def font(size=10, weight="normal", family="Sans"):
    return (family, size, weight)


class Btn3D(tk.Frame):
    """3D 实体按键，支持锁定按下"""

    def __init__(self, parent, text, command, kind="normal",
                 pady=8, padx=16, align="center", bg_parent=None, font_size=10):
        align = {"left": "w", "right": "e", "top": "n", "bottom": "s"}.get(align, align)
        pal = ("red_lt", "red", "red_hov", "red_dk") if kind == "danger" \
            else ("blue_lt", "blue", "blue_hov", "blue_dk")
        self._c = dict(zip(("light", "face", "hover", "dark"), (C[k] for k in pal)))
        self._pressed = False
        self._locked = False
        self._command = command
        bgp = bg_parent or self._c["dark"]
        super().__init__(parent, bg=bgp, bd=0, highlightthickness=0)
        self._top = tk.Frame(self, bg=self._c["light"], height=2)
        self._top.pack(fill=tk.X, side=tk.TOP)
        mid = tk.Frame(self, bg=bgp, bd=0)
        mid.pack(fill=tk.BOTH, expand=True)
        self._left = tk.Frame(mid, bg=self._c["light"], width=2)
        self._left.pack(side=tk.LEFT, fill=tk.Y)
        self._face = tk.Label(mid, text=text, bg=self._c["face"], fg="white",
                              font=font(font_size, "bold"), padx=padx, pady=pady,
                              cursor="hand2", relief=tk.FLAT, bd=0, anchor=align)
        self._face.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self._right = tk.Frame(mid, bg=self._c["dark"], width=2)
        self._right.pack(side=tk.LEFT, fill=tk.Y)
        self._bot = tk.Frame(self, bg=self._c["dark"], height=2)
        self._bot.pack(fill=tk.X, side=tk.BOTTOM)
        self._face.bind("<Enter>", self._on_enter)
        self._face.bind("<Leave>", self._on_leave)
        self._face.bind("<Button-1>", self._on_press)
        self._face.bind("<ButtonRelease-1>", self._on_release)

    def _apply(self):
        down = self._locked or self._pressed
        c = self._c
        self._face.config(bg=c["dark"] if down else c["face"])
        self._top.config(bg=c["dark"] if down else c["light"])
        self._left.config(bg=c["dark"] if down else c["light"])
        self._bot.config(bg=c["light"] if down else c["dark"])
        self._right.config(bg=c["light"] if down else c["dark"])

    def _on_enter(self, e):
        if not self._locked:
            self._face.config(bg=self._c["hover"])

    def _on_leave(self, e):
        self._pressed = False
        self._apply()

    def _on_press(self, e):
        self._pressed = True
        self._apply()

    def _on_release(self, e):
        if not self._pressed:
            return
        self._pressed = False
        self._apply()
        if self._command:
            self._command()

    def set_pressed(self, pressed):
        self._locked = pressed
        self._apply()

    def set_face_text(self, text):
        self._face.config(text=text)


W = {"check": 4, "date": 12, "time": 10, "note": 24, "size": 10, "files": 8}
COLS = [("date", "日期"), ("time", "时间"), ("note", "备注"), ("size", "大小"), ("files", "文件数")]


# ==================== 主界面 ====================

class BackupPanel:
    def __init__(self, root):
        self.root = root
        root.configure(bg=C["bg_top"])
        BDIR.mkdir(exist_ok=True)
        self.snaps = []
        self.sel_date = None
        self.checked = set()
        self.mode = "code"
        self.busy = False
        self.q = queue.Queue()
        self.delete_confirm = False
        self.row_widgets = {}
        self.date_btns = {}
        self._scrollers = []
        self._build_ui()
        self.log_write(f"项目目录: {ROOT}\n备份目录: {BDIR}\n")
        for p in BDIR.glob("*.tar.gz.part"):
            p.unlink(missing_ok=True)
            self.log_write(f"已清理未完成的备份: {p.name}\n")
        self.refresh()
        self.log_write(f"已载入 {len(self.snaps)} 份快照\n")

    # ---------- 布局 ----------
    def _build_ui(self):
        header = tk.Frame(self.root, bg=C["menu_bg"], height=54)
        header.pack(fill=tk.X)
        header.pack_propagate(False)
        tk.Frame(self.root, bg=C["border_hi"], height=1).pack(fill=tk.X)
        tk.Frame(self.root, bg=C["border_dk"], height=1).pack(fill=tk.X)
        tk.Label(header, text="备份管理", bg=C["menu_bg"], fg=C["text"],
                 font=font(15, "bold")).pack(side=tk.LEFT, padx=24)
        self.status_label = tk.Label(header, text="就绪", bg=C["menu_bg"],
                                     fg=C["text_dim"], font=font(10))
        self.status_label.pack(side=tk.RIGHT, padx=24)

        body = tk.Frame(self.root, bg=C["bg_top"])
        body.pack(fill=tk.BOTH, expand=True)

        left = tk.Frame(body, bg=C["menu_bg"], width=200)
        left.pack(side=tk.LEFT, fill=tk.Y)
        left.pack_propagate(False)
        tk.Frame(body, bg=C["border_hi"], width=1).pack(side=tk.LEFT, fill=tk.Y)
        tk.Frame(body, bg=C["border_dk"], width=1).pack(side=tk.LEFT, fill=tk.Y)
        tk.Label(left, text="备份日期", bg=C["menu_bg"], fg=C["text_mute"],
                 font=font(9), anchor="w").pack(fill=tk.X, padx=20, pady=(18, 8))
        date_wrap = tk.Frame(left, bg=C["menu_bg"])
        date_wrap.pack(fill=tk.BOTH, expand=True, padx=(14, 4), pady=(0, 14))
        self.date_canvas, self.date_inner = self._make_scroll(date_wrap, C["menu_bg"])

        tk.Frame(body, bg=C["border_hi"], width=1).pack(side=tk.RIGHT, fill=tk.Y)
        tk.Frame(body, bg=C["border_dk"], width=1).pack(side=tk.RIGHT, fill=tk.Y)
        right = tk.Frame(body, bg=C["menu_bg"], width=220)
        right.pack(side=tk.RIGHT, fill=tk.Y)
        right.pack_propagate(False)
        self._build_right(right)

        center = tk.Frame(body, bg=C["bg_top"])
        center.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        wrap = tk.Frame(center, bg=C["bg_top"])
        wrap.pack(fill=tk.BOTH, expand=True, padx=14, pady=14)

        tb = tk.Frame(wrap, bg=C["border_dk"])
        tb.pack(fill=tk.X)
        bar = tk.Frame(tb, bg=C["panel"])
        bar.pack(fill=tk.X, padx=1, pady=1)
        tk.Frame(bar, bg=C["panel_hi"], height=1).pack(fill=tk.X)
        row = tk.Frame(bar, bg=C["panel"])
        row.pack(fill=tk.X)
        self.center_title = tk.Label(row, text="备份列表 - 全部", bg=C["panel"], fg=C["text"],
                                     font=font(12, "bold"), padx=18, pady=11, anchor="w")
        self.center_title.pack(side=tk.LEFT)
        self.summary_label = tk.Label(row, text="", bg=C["panel"], fg=C["text_dim"], font=font(9))
        self.summary_label.pack(side=tk.RIGHT, padx=18)

        lb = tk.Frame(wrap, bg=C["border_dk"])
        lb.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 0))
        self.log = scrolledtext.ScrolledText(
            lb, height=9, wrap=tk.WORD, font=("Monospace", 10),
            bg=C["output_bg"], fg=C["output_tx"], insertbackground=C["text"],
            relief=tk.FLAT, bd=0, padx=14, pady=8, selectbackground=C["blue"])
        self.log.pack(fill=tk.X, padx=1, pady=1)

        tbl = tk.Frame(wrap, bg=C["border_dk"])
        tbl.pack(fill=tk.BOTH, expand=True, pady=(6, 0))
        inner = tk.Frame(tbl, bg=C["output_bg"])
        inner.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)
        hdr = tk.Frame(inner, bg=C["panel2"])
        hdr.pack(fill=tk.X)
        tk.Label(hdr, text="", bg=C["panel2"], width=W["check"], padx=2, pady=6).pack(side=tk.LEFT)
        for key, text in COLS:
            tk.Label(hdr, text=text, bg=C["panel2"], fg=C["text_dim"], font=font(9, "bold"),
                     width=W[key], anchor="w", padx=6, pady=6).pack(side=tk.LEFT)
        body_f = tk.Frame(inner, bg=C["output_bg"])
        body_f.pack(fill=tk.BOTH, expand=True)
        self.table_canvas, self.table_inner = self._make_scroll(body_f, C["output_bg"])

    def _build_right(self, right):
        def section(text, first=False):
            if not first:
                tk.Frame(right, bg=C["border"], height=1).pack(fill=tk.X, padx=14, pady=8)
            tk.Label(right, text=text, bg=C["menu_bg"], fg=C["text_mute"], font=font(9),
                     anchor="w").pack(fill=tk.X, padx=20, pady=((18 if first else 0), 6))

        def add(text, cmd, kind="normal"):
            b = Btn3D(right, text, cmd, kind=kind, pady=6, bg_parent=C["menu_bg"])
            b.pack(fill=tk.X, padx=14, pady=3)
            return b

        section("新建备份（备注可留空）", first=True)
        ew = tk.Frame(right, bg=C["border_dk"])
        ew.pack(fill=tk.X, padx=14, pady=(0, 4))
        self.note_entry = tk.Entry(ew, bg=C["output_bg"], fg=C["text"], insertbackground=C["text"],
                                   relief=tk.FLAT, bd=0, font=font(10), highlightthickness=0)
        self.note_entry.pack(fill=tk.X, padx=1, pady=1, ipady=5)
        self.note_entry.bind("<Return>", lambda e: self.on_new())
        add("新建备份", self.on_new)

        section("回档范围")
        self.mode_btns = {}
        for key, text in (("code", "仅代码配置"), ("all", "全部（含数据持仓）")):
            self.mode_btns[key] = add(text, lambda k=key: self._set_mode(k))
        self._set_mode(self.mode)
        add("回档选中", self.on_restore)

        section("选择与清理")
        add("全选当前", self.on_select_all)
        add(f"勾选旧的（留最新{KEEP_LATEST}份）", self.on_select_old)
        add("清空选择", self.on_clear_sel)
        self.delete_btn = add("删除选中", self.on_delete, kind="danger")

        section("其他")
        add("查看内容", self.on_view)
        add("刷新列表", self.refresh)
        add("打开备份目录", self.on_open_dir)

    def _make_scroll(self, parent, bg):
        canvas = tk.Canvas(parent, bg=bg, highlightthickness=0, bd=0)
        sb = tk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        inner = tk.Frame(canvas, bg=bg)
        win = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self._scrollers.append(canvas)
        return canvas, inner

    def _on_wheel(self, e):
        """滚轮滚动鼠标所在的那个列表"""
        try:
            w = self.root.winfo_containing(e.x_root, e.y_root)
        except Exception:
            return
        while w is not None and w not in self._scrollers:
            w = getattr(w, "master", None)
        if w is None:
            return
        up = getattr(e, "num", None) == 4 or getattr(e, "delta", 0) > 0
        w.yview_scroll(-1 if up else 1, "units")

    # ---------- 数据与渲染 ----------
    def log_write(self, text):
        self.log.insert(tk.END, text)
        self.log.see(tk.END)

    def set_status(self, text, color=None):
        self.status_label.config(text=text, fg=color or C["text_dim"])

    def _view(self):
        return [s for s in self.snaps if self.sel_date is None or s["date"] == self.sel_date]

    def _selected(self):
        return [s for s in self.snaps if s["name"] in self.checked]

    def refresh(self):
        self.snaps = list_snapshots()
        self.checked &= {s["name"] for s in self.snaps}
        if self.sel_date and self.sel_date not in {s["date"] for s in self.snaps}:
            self.sel_date = None
        self._render_dates()
        self._render_table()
        self._reset_delete_confirm()

    def _render_dates(self):
        for w in self.date_inner.winfo_children():
            w.destroy()
        counts = {}
        for s in self.snaps:
            counts[s["date"]] = counts.get(s["date"], 0) + 1
        items = [(None, f"全部  · {len(self.snaps)}")]
        items += [(d, f"{d}  · {n}") for d, n in sorted(counts.items(), reverse=True)]
        self.date_btns = {}
        for key, text in items:
            b = Btn3D(self.date_inner, text, lambda k=key: self._pick_date(k),
                      pady=8, padx=8, align="w", bg_parent=C["menu_bg"])
            b.pack(fill=tk.X, pady=3, padx=(0, 6))
            b.set_pressed(key == self.sel_date)
            self.date_btns[key] = b

    def _pick_date(self, key):
        self.sel_date = key
        for k, b in self.date_btns.items():
            b.set_pressed(k == key)
        self._render_table()
        self._reset_delete_confirm()

    def _render_table(self):
        for w in self.table_inner.winfo_children():
            w.destroy()
        self.row_widgets.clear()
        view = self._view()
        self.center_title.config(text=f"备份列表 - {self.sel_date or '全部'}")
        if not view:
            tk.Label(self.table_inner, text="（暂无备份，点右侧「新建备份」）", bg=C["output_bg"],
                     fg=C["text_mute"], font=font(10)).pack(pady=24)
        for s in view:
            row = tk.Frame(self.table_inner, bg=C["output_bg"])
            row.pack(fill=tk.X, pady=1)
            check = tk.Label(row, text="[ ]", bg=C["output_bg"], fg=C["text_mute"],
                             font=("Monospace", 11, "bold"), width=W["check"], anchor="w",
                             padx=2, pady=7, cursor="hand2")
            check.pack(side=tk.LEFT)
            fg = C["text_dim"] if s["note"].startswith(("回档前", "旧备份")) else C["text"]
            cells = [(s["date"], "date"), (s["time"], "time"), (s["note"] or "-", "note"),
                     (fmt_size(s["size"]), "size"),
                     ("-" if s["files"] is None else str(s["files"]), "files")]
            widgets = [row, check]
            for text, key in cells:
                lbl = tk.Label(row, text=text[:26], bg=C["output_bg"], fg=fg, font=font(10),
                               width=W[key], anchor="w", padx=6, pady=7, cursor="hand2")
                lbl.pack(side=tk.LEFT)
                widgets.append(lbl)
            for w in widgets:
                w.bind("<Button-1>", lambda e, n=s["name"]: self._toggle(n))
            self.row_widgets[s["name"]] = {"row": row, "check": check}
            if s["name"] in self.checked:
                self._set_row(s["name"], True)
        self.table_canvas.yview_moveto(0)
        self._update_summary()

    def _set_row(self, name, checked):
        rw = self.row_widgets.get(name)
        if not rw:
            return
        bg = C["panel2"] if checked else C["output_bg"]
        rw["row"].config(bg=bg)
        rw["check"].config(text="[X]" if checked else "[ ]",
                           fg=C["blue_lt"] if checked else C["text_mute"])
        for w in rw["row"].winfo_children():
            w.config(bg=bg)

    def _update_summary(self):
        total = sum(s["size"] for s in self.snaps)
        sel = self._selected()
        txt = f"共 {len(self.snaps)} 份 · {fmt_size(total)}"
        if sel:
            txt += f"    已勾选 {len(sel)} 份 · {fmt_size(sum(s['size'] for s in sel))}"
        self.summary_label.config(text=txt)

    def _toggle(self, name):
        if name in self.checked:
            self.checked.discard(name)
            self._set_row(name, False)
        else:
            self.checked.add(name)
            self._set_row(name, True)
        self._reset_delete_confirm()
        self._update_summary()

    def _set_mode(self, key):
        self.mode = key
        for k, b in self.mode_btns.items():
            b.set_pressed(k == key)

    def _reset_delete_confirm(self):
        if self.delete_confirm:
            self.delete_confirm = False
            self.delete_btn.set_face_text("删除选中")

    # ---------- 后台任务 ----------
    def _run_bg(self, title, fn):
        if self.busy:
            messagebox.showwarning("提示", "已有任务在运行，请稍等", parent=self.root)
            return
        self.busy = True
        self.set_status(f"运行中: {title}", C["blue_lt"])
        self.log_write(f"\n{'─' * 40}\n{title}\n{'─' * 40}\n")

        def work():
            try:
                fn(lambda s: self.q.put(("log", s)))
                self.q.put(("done", title))
            except Exception:
                self.q.put(("error", traceback.format_exc()))

        threading.Thread(target=work, daemon=True).start()
        self.root.after(100, self._poll)

    def _poll(self):
        finished = False
        while True:
            try:
                kind, data = self.q.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                self.log_write(data)
            elif kind == "done":
                finished = True
                self.set_status(f"完成: {data}", C["success"])
            else:
                finished = True
                self.log_write(f"[错误]\n{data}")
                self.set_status("出错", C["red_lt"])
        if finished:
            self.busy = False
            self.refresh()
            return
        self.root.after(100, self._poll)

    # ---------- 按钮动作 ----------
    def on_new(self):
        note = self.note_entry.get().strip()
        self.note_entry.delete(0, tk.END)
        self._run_bg("新建备份", lambda log: make_backup(note, log))

    def on_restore(self):
        sel = self._selected()
        if len(sel) != 1:
            messagebox.showinfo("提示", "请只勾选一份要回档的快照", parent=self.root)
            return
        s = sel[0]
        code_only = self.mode == "code"
        scope = "仅代码和配置（不动 data/ 行情与持仓）" if code_only else "全部文件（含 data/ 行情与持仓）"
        msg = (f"回档到：{s['date']} {s['time']}  {s['note']}\n范围：{scope}\n\n"
               "回档前会自动备份当前状态，回错可再回档撤销。\n"
               "请先关闭量化面板再继续。\n\n确认回档？")
        if not messagebox.askyesno("确认回档", msg, parent=self.root):
            return
        path = s["path"]
        self._run_bg("回档", lambda log: restore_snapshot(path, code_only, log))

    def on_view(self):
        sel = self._selected()
        if len(sel) != 1:
            messagebox.showinfo("提示", "请只勾选一份要查看的快照", parent=self.root)
            return
        path = sel[0]["path"]
        self._run_bg("查看内容", lambda log: view_snapshot(path, log))

    def on_open_dir(self):
        try:
            subprocess.Popen(["xdg-open", str(BDIR)])
        except Exception as e:
            self.log_write(f"打开失败: {e}\n备份目录: {BDIR}\n")

    def on_select_all(self):
        for s in self._view():
            self.checked.add(s["name"])
            self._set_row(s["name"], True)
        self._reset_delete_confirm()
        self._update_summary()

    def on_select_old(self):
        # 列表已改按备注排序，切片位置不再等于新旧：按真实时间挑「除最新 KEEP_LATEST 份之外」的
        by_time = sorted(self._view(), key=lambda s: s["dt"], reverse=True)
        old = by_time[KEEP_LATEST:]
        if not old:
            messagebox.showinfo("提示", f"当前列表不超过 {KEEP_LATEST} 份，没有可勾选的旧备份",
                                parent=self.root)
            return
        for s in old:
            self.checked.add(s["name"])
            self._set_row(s["name"], True)
        self.log_write(f"已勾选 {len(old)} 份较旧的快照（当前列表保留最新 {KEEP_LATEST} 份）\n")
        self._reset_delete_confirm()
        self._update_summary()

    def on_clear_sel(self):
        for n in list(self.checked):
            self._set_row(n, False)
        self.checked.clear()
        self._reset_delete_confirm()
        self._update_summary()

    def on_delete(self):
        if self.busy:
            messagebox.showwarning("提示", "有任务在运行，请稍后再删除", parent=self.root)
            return
        sel = self._selected()
        if not sel:
            messagebox.showinfo("提示", "请先勾选要删除的快照", parent=self.root)
            return
        if not self.delete_confirm:
            self.delete_confirm = True
            self.delete_btn.set_face_text(f"再点一次确认 ({len(sel)})")
            return
        self._reset_delete_confirm()
        size = sum(s["size"] for s in sel)
        msg = f"永久删除 {len(sel)} 份快照（{fmt_size(size)}）？\n删除后无法恢复。"
        if len(sel) == len(self.snaps):
            msg += "\n\n⚠ 这是全部快照，删除后将没有任何可回档的版本。"
        if not messagebox.askyesno("确认删除", msg, icon="warning", parent=self.root):
            return
        n = delete_snapshots([s["path"] for s in sel])
        self.log_write(f"\n已删除 {n} 份快照，释放 {fmt_size(size)}\n")
        for s in sel:
            self.log_write(f"  {s['date']} {s['time']}  {s['note']}\n")
        self.checked -= {s["name"] for s in sel}
        self.refresh()

    def _on_close(self):
        if self.busy and not messagebox.askyesno("退出", "有任务在运行，确定退出？", parent=self.root):
            return
        self.root.destroy()


# ==================== Git 版本（原 git管理.py）====================

def run_git(*args):
    try:
        r = subprocess.run(
            ["git"] + list(args), cwd=ROOT,
            capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30,
        )
        return r.returncode, r.stdout, r.stderr
    except Exception as e:
        return -1, "", str(e)


class GitPanel:
    def __init__(self, root):
        self.root = root
        self._cards = {}          # hash -> (card, time_label, msg_label)
        self._selected_hash = None
        self._build_ui()
        self.refresh()

    def _build_ui(self):
        header = tk.Frame(self.root, bg=C["menu_bg"], height=52)
        header.pack(fill=tk.X)
        header.pack_propagate(False)
        tk.Label(header, text="Git 版本管理", bg=C["menu_bg"], fg=C["text"],
                 font=font(14, "bold")).pack(side=tk.LEFT, padx=(18, 8))
        self.status_label = tk.Label(header, text="加载中...", bg=C["menu_bg"],
                                     fg=C["text_dim"], font=font(10))
        self.status_label.pack(side=tk.RIGHT, padx=20)

        tk.Frame(self.root, bg=C["border_hi"], height=1).pack(fill=tk.X)
        tk.Frame(self.root, bg=C["border_dk"], height=1).pack(fill=tk.X)

        body = tk.Frame(self.root, bg=C["bg_top"])
        body.pack(fill=tk.BOTH, expand=True)

        # ===== 左：提交历史（Canvas + Frame 卡片列表）=====
        left = tk.Frame(body, bg=C["menu_bg"], width=380)
        left.pack(side=tk.LEFT, fill=tk.Y)
        left.pack_propagate(False)
        tk.Label(left, text="提交历史（最近 30 条）", bg=C["menu_bg"],
                 fg=C["text_mute"], font=font(9), anchor="w").pack(
            fill=tk.X, padx=14, pady=(12, 4))
        lb_wrap = tk.Frame(left, bg=C["border_dk"])
        lb_wrap.pack(fill=tk.BOTH, expand=True, padx=(14, 6), pady=(0, 12))
        lb_inner = tk.Frame(lb_wrap, bg=C["output_bg"])
        lb_inner.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)

        self.canvas = tk.Canvas(lb_inner, bg=C["output_bg"],
                                highlightthickness=0, borderwidth=0)
        sb = tk.Scrollbar(lb_inner, command=self.canvas.yview)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.canvas.configure(yscrollcommand=sb.set)

        self.list_frame = tk.Frame(self.canvas, bg=C["output_bg"])
        self._canvas_win = self.canvas.create_window(
            (0, 0), window=self.list_frame, anchor="nw")
        self.list_frame.bind(
            "<Configure>",
            lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind(
            "<Configure>",
            lambda e: self.canvas.itemconfig(self._canvas_win, width=e.width))

        # 分隔线
        tk.Frame(body, bg=C["border_hi"], width=1).pack(side=tk.LEFT, fill=tk.Y)
        tk.Frame(body, bg=C["border_dk"], width=1).pack(side=tk.LEFT, fill=tk.Y)
        tk.Frame(body, bg=C["border_hi"], width=1).pack(side=tk.RIGHT, fill=tk.Y)
        tk.Frame(body, bg=C["border_dk"], width=1).pack(side=tk.RIGHT, fill=tk.Y)

        # ===== 右：操作（先 pack，避免被 center 挤）=====
        right = tk.Frame(body, bg=C["menu_bg"], width=240)
        right.pack(side=tk.RIGHT, fill=tk.Y)
        right.pack_propagate(False)
        tk.Frame(right, bg=C["menu_bg"], height=14).pack(fill=tk.X)
        for txt, cmd, kind in [
            ("刷新", self.refresh, "normal"),
            ("提交", self.on_commit, "normal"),
            ("看 diff", self.on_diff, "normal"),
            ("回滚", self.on_rollback, "danger"),
            ("开目录", self.on_open, "normal"),
        ]:
            Btn3D(right, txt, cmd, kind=kind, pady=9, padx=14,
                  align="left", bg_parent=C["menu_bg"],
                  font_size=10).pack(fill=tk.X, padx=14, pady=5)

        # ===== 中：输出（最后 pack + expand）=====
        center = tk.Frame(body, bg=C["bg_top"])
        center.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        wrap = tk.Frame(center, bg=C["bg_top"])
        wrap.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)
        tb = tk.Frame(wrap, bg=C["border_dk"])
        tb.pack(fill=tk.X)
        bar = tk.Frame(tb, bg=C["panel"])
        bar.pack(fill=tk.X, padx=1, pady=1)
        tk.Frame(bar, bg=C["panel_hi"], height=1).pack(fill=tk.X)
        row = tk.Frame(bar, bg=C["panel"])
        row.pack(fill=tk.X)
        tk.Label(row, text="输出", bg=C["panel"], fg=C["text"],
                 font=font(10, "bold"), pady=5).pack(side=tk.LEFT, padx=10)
        out_wrap = tk.Frame(wrap, bg=C["border_dk"])
        out_wrap.pack(fill=tk.BOTH, expand=True, pady=(4, 0))
        out_inner = tk.Frame(out_wrap, bg=C["output_bg"])
        out_inner.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)
        self.out = scrolledtext.ScrolledText(
            out_inner, bg=C["output_bg"], fg=C["output_tx"],
            font=("Courier", 10), borderwidth=0, highlightthickness=0,
            insertbackground=C["text"], wrap="word",
        )
        self.out.pack(fill=tk.BOTH, expand=True)

    def log(self, msg):
        self.out.insert("end", msg + "\n")
        self.out.see("end")

    def _bg(self, title, fn):
        self.log("\n>>> " + title)
        threading.Thread(target=fn, daemon=True).start()

    def refresh(self):
        def work():
            _, branch, _ = run_git("rev-parse", "--abbrev-ref", "HEAD")
            _, log_out, _ = run_git("log", "--oneline", "-30",
                                    "--pretty=format:%h|%ci|%s")
            _, st, _ = run_git("status", "--short")
            self.root.after(0, lambda: self._render(branch.strip(), log_out, st))
        self._bg("刷新", work)

    def _render(self, branch, log_out, st):
        for w in self.list_frame.winfo_children():
            w.destroy()
        self._cards = {}
        self._selected_hash = None
        lines = [x for x in log_out.splitlines() if x.strip()]
        for i, line in enumerate(lines):
            p = line.split("|", 2)
            if len(p) != 3:
                continue
            h, t, m = p
            short_t = t[5:16] if len(t) >= 16 else t

            card = tk.Frame(self.list_frame, bg=C["output_bg"], cursor="hand2")
            card.pack(fill=tk.X)
            tl = tk.Label(card, text="%02d  %s" % (i + 1, short_t),
                          bg=C["output_bg"], fg=C["text_dim"],
                          font=font(9), anchor="w")
            tl.pack(fill=tk.X, padx=10, pady=(6, 0))
            ml = tk.Label(card, text="    %s" % m[:38],
                          bg=C["output_bg"], fg=C["text"],
                          font=font(10), anchor="w")
            ml.pack(fill=tk.X, padx=10, pady=(0, 6))
            sep = tk.Frame(card, bg=C["border"], height=1)
            sep.pack(fill=tk.X)

            for w in (card, tl, ml):
                w.bind("<Button-1>", lambda e, hh=h: self._select(hh))
            self._cards[h] = (card, tl, ml)

        self.list_frame.update_idletasks()
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

        if st.strip():
            n = len(st.strip().splitlines())
            self.status_label.config(
                text="分支 %s  |  有 %d 个文件改动" % (branch or "?", n),
                fg=C["blue_lt"])
        else:
            self.status_label.config(
                text="分支 %s  |  工作区干净" % (branch or "?"),
                fg=C["success"])
        self.log("历史 %d 条，工作区 %s" % (
            len(lines), "有改动" if st.strip() else "干净"))

    def _select(self, h):
        for hh, (card, tl, ml) in self._cards.items():
            if hh == h:
                bg = C["blue"]
                card.configure(bg=bg)
                tl.configure(bg=bg, fg="white")
                ml.configure(bg=bg, fg="white")
            else:
                bg = C["output_bg"]
                card.configure(bg=bg)
                tl.configure(bg=bg, fg=C["text_dim"])
                ml.configure(bg=bg, fg=C["text"])
        self._selected_hash = h

    def on_commit(self):
        msg = simpledialog.askstring("提交", "提交说明:", parent=self.root)
        if not msg:
            return
        def work():
            run_git("add", "-A")
            code, out, err = run_git("commit", "-m", msg)
            self.root.after(0, lambda: self._after("提交", code, out, err))
        self._bg("提交: " + msg, work)

    def on_diff(self):
        def work():
            _, d1, _ = run_git("diff")
            _, d2, _ = run_git("diff", "--cached")
            text = d1 + d2
            self.root.after(0, lambda: self._diff(text))
        self._bg("查看 diff", work)

    def _diff(self, text):
        if not text.strip():
            self.log("(无未提交改动)")
        else:
            self.log(text[:6000])

    def on_rollback(self):
        h = self._selected_hash
        if not h:
            messagebox.showinfo("提示", "请先在左侧选中一条提交", parent=self.root)
            return
        _, st, _ = run_git("status", "--short")
        if st.strip():
            ok = messagebox.askyesno(
                "警告",
                "工作区有未提交改动，回滚会丢失！\n\n回滚到 %s？" % h,
                parent=self.root)
        else:
            ok = messagebox.askyesno(
                "确认", "回滚整个项目到 %s？\n（之后历史仍保留）" % h,
                parent=self.root)
        if not ok:
            return
        def work():
            code, out, err = run_git("reset", "--hard", h)
            self.root.after(0, lambda: self._after("回滚", code, out, err))
        self._bg("回滚到 " + h, work)

    def _after(self, name, code, out, err):
        if code == 0:
            self.log("OK " + name + "成功")
            if out.strip():
                self.log(out[:800])
        else:
            self.log("FAIL " + name + "失败: " + err[:800])
        self.refresh()

    def on_open(self):
        try:
            if sys.platform == "win32":
                os.startfile(ROOT)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", ROOT])
            else:
                subprocess.Popen(["xdg-open", ROOT])
        except Exception as e:
            self.log("打开失败: " + str(e))

# ==================== 合并外壳（窗口 + 标签）====================

class BackupShell:
    def __init__(self, root):
        self.root = root
        self.current = None
        root.title("备份面板")
        root.geometry("1180x760")
        root.minsize(1024, 700)
        root.configure(bg=C["bg_top"])
        self._build()
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            root.bind_all(seq, self._on_wheel, add="+")
        self.show("snap")

    def _build(self):
        head = tk.Frame(self.root, bg=C["menu_bg"], height=48)
        head.pack(fill=tk.X)
        head.pack_propagate(False)
        tk.Frame(self.root, bg=C["border_hi"], height=1).pack(fill=tk.X)
        tk.Frame(self.root, bg=C["border_dk"], height=1).pack(fill=tk.X)
        tk.Label(head, text="备份面板", bg=C["menu_bg"], fg=C["text"],
                 font=font(15, "bold")).pack(side=tk.LEFT, padx=(20, 8))
        bar = tk.Frame(head, bg=C["menu_bg"])
        bar.pack(side=tk.LEFT)
        self.tabs = {}
        for key, text in (("snap", "快照回档"), ("git", "Git 版本")):
            btn = Btn3D(bar, text, lambda k=key: self.show(k), pady=6, padx=16,
                        bg_parent=C["menu_bg"], font_size=10)
            btn.pack(side=tk.LEFT, padx=4, pady=8)
            self.tabs[key] = btn
        body = tk.Frame(self.root, bg=C["bg_top"])
        body.pack(fill=tk.BOTH, expand=True)
        self.pages = {"snap": tk.Frame(body, bg=C["bg_top"]),
                      "git": tk.Frame(body, bg=C["bg_top"])}
        for p in self.pages.values():
            p.place(x=0, y=0, relwidth=1, relheight=1)
        self.snap = BackupPanel(self.pages["snap"])
        self.git = GitPanel(self.pages["git"])

    def show(self, key):
        for k, btn in self.tabs.items():
            btn.set_pressed(k == key)
        self.pages[key].lift()
        self.current = key

    def _on_wheel(self, e):
        try:
            w = self.root.winfo_containing(e.x_root, e.y_root)
        except Exception:
            return
        while w is not None and not isinstance(w, tk.Canvas):
            w = getattr(w, "master", None)
        if w is None:
            return
        up = getattr(e, "num", None) == 4 or getattr(e, "delta", 0) > 0
        w.yview_scroll(-1 if up else 1, "units")

    def _on_close(self):
        if getattr(self.snap, "busy", False):
            if not messagebox.askyesno("退出", "备份任务还在运行，确定退出？",
                                       parent=self.root):
                return
        self.root.destroy()


def main():
    args = sys.argv[1:]
    if args[:1] == ["--backup"]:
        make_backup(" ".join(args[1:]), lambda s: print(s, end="", flush=True))
        return
    if args[:1] == ["--list"]:
        snaps = list_snapshots()
        print(f"共 {len(snaps)} 份快照，合计 {fmt_size(sum(s['size'] for s in snaps))}")
        for s in snaps:
            print(f"  {s['date']} {s['time']}  {fmt_size(s['size']):>9}  {s['note']}")
        return
    root = tk.Tk()
    BackupShell(root)
    root.mainloop()


if __name__ == "__main__":
    main()
