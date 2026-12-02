"""
只读服务层：把 main_body/core 的现成函数包成 JSON 结构（不复制业务逻辑）
"""
import datetime
import glob
import json
import math
import os
import subprocess
import sys
import threading
import time

import pandas as pd

from config import settings as cfg, app_paths
from . import paths

_META = {}
_LOCK = threading.Lock()


# ==================== 数据状态 ====================

def _field(line, idx):
    try:
        parts = line.decode("utf-8", errors="replace").strip().split(",")
        return parts[idx] if 0 <= idx < len(parts) else ""
    except Exception:
        return ""


def _read_csv_meta(path):
    """行数 / 首末日期 / 复权标记 —— 只扫字节，不用 pandas"""
    first = last = adjusted = ""
    rows = 0
    try:
        with open(path, "rb") as f:
            lines = f.read().split(b"\n")
        if lines and lines[0].startswith(b"\xef\xbb\xbf"):
            lines[0] = lines[0][3:]
        header = lines[0].decode("utf-8", errors="replace").strip().split(",") if lines else []
        di = header.index("日期") if "日期" in header else 0
        ai = header.index("复权") if "复权" in header else -1
        body = [ln for ln in lines[1:] if ln.strip()]
        rows = len(body)
        if body:
            first = _field(body[0], di)
            last = _field(body[-1], di)
            adjusted = _field(body[-1], ai) if ai >= 0 else ""
    except OSError:
        pass
    return {"rows": rows, "first": first, "last": last, "adjusted": adjusted}


def data_status():
    files = sorted(glob.glob(os.path.join(cfg.ETF_DATA_DIR, "*.csv")))
    items = []
    now = time.time()
    with _LOCK:
        for p in files:
            try:
                st = os.stat(p)
            except OSError:
                continue
            key = (st.st_mtime_ns, st.st_size)
            m = _META.get(p)
            if not m or m["key"] != key:
                m = {"key": key, **_read_csv_meta(p)}
                _META[p] = m
            base = os.path.basename(p)[:-4]
            code, _, name = base.partition("_")
            items.append({
                "code": code, "name": name or code, "file": os.path.basename(p),
                "rows": m["rows"], "first": m["first"], "last": m["last"],
                "adjusted": m["adjusted"], "size": st.st_size, "mtime": st.st_mtime,
            })
        for p in list(_META):
            if p not in files:
                _META.pop(p, None)
    latest = max((i["last"] for i in items if i["last"]), default=None)
    oldest = min((i["first"] for i in items if i["first"]), default=None)
    return {
        "count": len(items), "latest_date": latest, "oldest_date": oldest,
        "total_rows": sum(i["rows"] for i in items),
        "cache_size": dir_size(cfg.CACHE_DIR),
        "etf_dir": cfg.ETF_DATA_DIR, "items": items, "generated_at": now,
    }


def dir_size(path):
    total = 0
    for r, _d, fs in os.walk(path):
        for f in fs:
            try:
                total += os.path.getsize(os.path.join(r, f))
            except OSError:
                pass
    return total


def _entry(path):
    st = os.stat(path)
    if os.path.isdir(path):
        n = sum(len(fs) for _r, _d, fs in os.walk(path))
        return {"name": os.path.basename(path), "is_dir": True, "size": dir_size(path),
                "files": n, "mtime": st.st_mtime}
    return {"name": os.path.basename(path), "is_dir": False, "size": st.st_size,
            "files": 1, "mtime": st.st_mtime}


def cache_info():
    entries = []
    if os.path.isdir(cfg.CACHE_DIR):
        for n in sorted(os.listdir(cfg.CACHE_DIR)):
            try:
                entries.append(_entry(os.path.join(cfg.CACHE_DIR, n)))
            except OSError:
                pass
    entries.sort(key=lambda e: (not e["is_dir"], e["name"]))
    return {"dir": cfg.CACHE_DIR, "size": dir_size(cfg.CACHE_DIR), "entries": entries}


def tree_info():
    def children(path):
        out = []
        if os.path.isdir(path):
            for n in sorted(os.listdir(path)):
                try:
                    out.append(_entry(os.path.join(path, n)))
                except OSError:
                    pass
        return out

    return {
        "home": app_paths.app_home(),
        "data": {"dir": cfg.DATA_DIR, "children": children(cfg.DATA_DIR)},
        "archive": {"dir": cfg.ARCHIVE_DIR, "children": children(cfg.ARCHIVE_DIR)},
        "config": {"dir": cfg.CONFIG_DIR, "children": children(cfg.CONFIG_DIR)},
        "sizes": {"data": dir_size(cfg.DATA_DIR), "etf": dir_size(cfg.ETF_DATA_DIR),
                  "cache": dir_size(cfg.CACHE_DIR), "backup": dir_size(cfg.BACKUP_DIR)},
    }


# ==================== K 线 / 策略缓存 ====================

def _name_of(code):
    from core import data_processor as dp
    for p in dp.find_etf_files(code) or []:
        base = os.path.basename(p)[:-4]
        _c, _, name = base.partition("_")
        if name:
            return name
    return code


def kline(code, days=120, plan=True):
    from core import data_processor as dp
    df = dp.load_local_data(code)
    if df is None or df.empty:
        return None
    q = dp.get_qfq_display(code, df)
    if q is None or q.empty:
        return None
    q = q.copy()
    q["_dt"] = pd.to_datetime(q["日期"], errors="coerce")
    q = q.dropna(subset=["_dt"]).sort_values("_dt").drop(columns=["_dt"]).reset_index(drop=True)
    if q.empty:
        return None
    days = max(10, min(int(days or 120), 1000))
    q["MA5"] = q["收盘"].rolling(5).mean()
    q["MA10"] = q["收盘"].rolling(10).mean()
    q["MA20"] = q["收盘"].rolling(20).mean()
    q = q.tail(days)
    out = {"code": code, "name": _name_of(code), "dates": [], "open": [], "high": [], "low": [],
           "close": [], "volume": [], "ma5": [], "ma10": [], "ma20": [], "raw_close": [],
           "plan": None, "days": len(q)}
    cols = (("open", "开盘"), ("high", "最高"), ("low", "最低"), ("close", "收盘"),
            ("volume", "成交量"), ("ma5", "MA5"), ("ma10", "MA10"), ("ma20", "MA20"),
            ("raw_close", "原始收盘"))
    for _, r in q.iterrows():
        out["dates"].append(str(r["日期"])[:10])
        for k, col in cols:
            if col in r.index:
                v = r[col]
                try:
                    fv = float(v)
                    out[k].append(round(fv, 4) if math.isfinite(fv) else None)
                except (TypeError, ValueError):
                    out[k].append(None)
            else:
                out[k].append(None)
    if plan:
        out["plan"] = plan_for(code)
    return out


def last_run(with_kline=False):
    p = os.path.join(cfg.CACHE_DIR, "last_push.json")
    if not os.path.isfile(p):
        return None
    try:
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return None
    for s in d.get("watch", []) + d.get("rec", []):
        if with_kline:
            s["kline_data"] = s.get("kline_data") or []
        else:
            s.pop("kline_data", None)
    d["file"] = p
    d["mtime"] = os.path.getmtime(p)
    return d


def plan_for(code):
    """从 last_push.json 找该代码的买点/止损/目标（没在池子里返回 None）"""
    d = last_run(with_kline=False) or {}
    for s in d.get("watch", []) + d.get("rec", []):
        if str(s.get("code")) == str(code):
            # E-53：把赔率口径一起带出去，前端才知道这个赔率是策略1 还是策略2 的算法
            return {k: s.get(k) for k in ("price", "stop_loss", "target_price", "buy_score",
                                          "odds", "odds_basis", "price_basis", "source_basis",
                                          "level", "score", "satisfied", "cond_total",
                                          "risk_level", "extra_info", "buy_detail")}
    return None


def history_signals(days=30, strategy="策略2"):
    from core import signal_history
    h = signal_history.load_history(strategy)
    out = []
    for d in sorted(h.keys(), reverse=True)[: int(days or 30)]:
        out.append({"date": d, "codes": list(h[d] or [])})
    return {"strategy": strategy, "days": out}


# ==================== Git ====================

def git_status():
    from core import backup as bk
    git = bk.find_git()
    if not git:
        return {"available": False, "path": None, "branch": None, "log": [], "status": []}
    code, branch, _ = bk.run_git("rev-parse", "--abbrev-ref", "HEAD")
    if code != 0:
        return {"available": True, "path": git, "repo": False, "branch": None, "log": [], "status": []}
    _, log_out, _ = bk.run_git("log", "--oneline", "-30")
    _, st, _ = bk.run_git("status", "--short")
    return {"available": True, "path": git, "repo": True, "branch": branch.strip(),
            "log": [l for l in log_out.splitlines() if l.strip()],
            "status": [l for l in st.splitlines() if l.strip()]}


# ==================== 设置 ====================

def _mask(token):
    if not token:
        return ""
    if len(token) <= 8:
        return "*" * len(token)
    return token[:4] + "*" * (len(token) - 8) + token[-4:]


def get_settings():
    env_tok = (os.environ.get("PUSHPLUS_TOKEN") or "").strip()
    quant_secret = (os.environ.get("QUANT_SECRET") or "").strip()
    token = env_tok or (app_paths.read_secret().get("PUSHPLUS_TOKEN") or "").strip()
    v = paths.version_info()
    return {
        "capital": int(cfg.CAPITAL), "daily_time": cfg.DAILY_TIME,
        "port": int(app_paths.load_app_config().get("port") or cfg.DEFAULT_PORT),
        "theme": app_paths.load_app_config().get("theme") or "light",
        "pushplus_configured": bool(token), "pushplus_masked": _mask(token),
        "pushplus_from_env": bool(env_tok),
        "pushplus_from_quant_secret": bool(quant_secret),
        "data_dir": cfg.DATA_DIR, "etf_dir": cfg.ETF_DATA_DIR,
        "home": app_paths.app_home(), "backup_dir": cfg.BACKUP_DIR,
        "config_file": app_paths.config_file(), "secret_file": app_paths.secret_file(),
        "exe": paths.exe_path(), "frozen": paths.is_frozen(),
        "static_dir": paths.static_dir(), "static_ok": paths.static_ready(),
        "version": v.get("version"), "sha": v.get("sha"), "build_time": v.get("build_time"),
        "python": sys.version.split()[0], "pid": os.getpid(),
    }


def apply_settings(patch):
    patch = patch or {}
    from . import scheduler

    # 1) 先完整校验所有字段，避免半成功写入
    new_capital = None
    if patch.get("capital") is not None:
        v = int(float(patch["capital"]))
        if v < 100 or v > 100_000_000:
            raise ValueError("资金范围 100 ~ 1亿")
        new_capital = v

    new_daily_time = None
    if patch.get("daily_time"):
        new_daily_time = scheduler.normalize_time(str(patch["daily_time"]))

    new_theme = patch.get("theme") if patch.get("theme") in ("dark", "light") else None

    new_port = None
    if patch.get("port"):
        p = int(patch["port"])
        if not (1024 <= p <= 65535):
            raise ValueError("端口范围 1024 ~ 65535")
        new_port = p

    new_token = None
    if isinstance(patch.get("pushplus_token"), str):
        if os.environ.get("PUSHPLUS_TOKEN"):
            raise ValueError("token 由环境变量 PUSHPLUS_TOKEN 提供，请直接修改环境变量")
        if os.environ.get("QUANT_SECRET"):
            raise ValueError("token 由环境变量 QUANT_SECRET 指定的文件提供，请直接修改该文件")
        new_token = patch["pushplus_token"].strip()

    # 2) 全部通过后再按序落盘
    if new_capital is not None:
        cfg.set_capital(new_capital)
    old_daily = cfg.DAILY_TIME
    if new_daily_time is not None:
        cfg.set_daily_time(new_daily_time)
    cfg_patch = {}
    if new_theme is not None:
        cfg_patch["theme"] = new_theme
    if new_port is not None:
        cfg_patch["port"] = new_port
    if cfg_patch:
        app_paths.save_app_config(cfg_patch)
    if new_token is not None:
        target = os.path.join(app_paths.config_dir(), "secret.json")
        data = app_paths.read_secret() if os.path.isfile(target) else {}
        if new_token:
            data["PUSHPLUS_TOKEN"] = new_token
        else:
            data.pop("PUSHPLUS_TOKEN", None)
        app_paths.write_secret(data)

    res = get_settings()
    if new_daily_time is not None and new_daily_time != old_daily and scheduler.supported():
        try:
            q = scheduler.query()
            if q.get("registered"):
                ok_, msg = scheduler.register(new_daily_time)
                res["scheduler_sync"] = {"ok": ok_, "message": msg}
        except Exception as e:
            res["scheduler_sync"] = {"ok": False, "message": str(e)}
    return res


def open_folder(target):
    m = {"data": cfg.DATA_DIR, "home": app_paths.app_home(), "backup": cfg.BACKUP_DIR,
         "config": cfg.CONFIG_DIR, "etf": cfg.ETF_DATA_DIR}
    path = m.get(target)
    if not path:
        raise ValueError(f"未知目录: {target}")
    os.makedirs(path, exist_ok=True)
    try:
        if sys.platform == "win32":
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        raise ValueError(f"无法打开目录: {e}") from e
    return path


def selftest(net=False):
    """自检：目录可写 / 静态页 / 核心模块可导入 /（可选）网络"""
    checks = []

    def add(name, ok, detail=""):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    for label, d in (("data", cfg.DATA_DIR), ("cache", cfg.CACHE_DIR),
                     ("backup", cfg.BACKUP_DIR), ("config", cfg.CONFIG_DIR)):
        try:
            os.makedirs(d, exist_ok=True)
            probe = os.path.join(d, ".write_test")
            with open(probe, "w", encoding="utf-8") as f:
                f.write("ok")
            os.remove(probe)
            add(f"目录可写: {label}", True, d)
        except Exception as e:
            add(f"目录可写: {label}", False, f"{d}: {e}")
    add("静态页面", paths.static_ready(), paths.static_dir())
    try:
        import pandas
        import numpy
        from core import data_processor, holdings, forward_log, strategy2  # noqa: F401
        add("核心模块导入", True, f"pandas {pandas.__version__} numpy {numpy.__version__}")
    except Exception as e:
        add("核心模块导入", False, str(e))
    try:
        from server import tasks  # noqa: F401
        add("任务管理器", True)
    except Exception as e:
        add("任务管理器", False, str(e))
    if sys.platform == "win32":
        # 发布包必须带 pythonnet/clr_loader，否则 pywebview 会静默退回浏览器。
        try:
            import clr  # noqa: F401
            import webview  # noqa: F401
            add("WebView2 后端", True, f"pywebview {getattr(webview, '__version__', '')}")
        except Exception as e:
            add("WebView2 后端", False, str(e))
    if net:
        try:
            from core import data_processor as dp
            lst, src = dp.get_dynamic_etf_list(return_source=True)
            add("网络: 动态 ETF 列表", bool(lst), f"{len(lst or [])} 只，来源 {src}")
        except Exception as e:
            add("网络: 动态 ETF 列表", False, str(e))
    return {"ok": all(c["ok"] for c in checks), "checks": checks,
            "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "home": app_paths.app_home(), "frozen": paths.is_frozen()}
