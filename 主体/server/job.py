"""
job 子进程入口：由 desktop.py --job <name> [--args json] 启动（冻结后是同一个 exe）

stdout 协议（TaskManager 逐行解析）：
  @@PROGRESS i/n code     进度（沿用 main.py 现有格式）
  @@EVENT {json}          结构化事件 {"type": progress|phase|result|error|watch, "data": {...}}
  其余行                  日志
退出码：0 正常；1 异常（已额外发 @@EVENT error）；被 TaskManager terminate 时由其标记 cancelled
"""
import contextlib
import datetime
import importlib.util
import json
import os
import shutil
import sys
import threading
import time
import traceback

from config import settings as cfg

try:                                    # E-49：job 子进程也可能在无 core 的环境（打包）里跑
    from core.logging_setup import get_logger as _get_logger
    _log = _get_logger("job")
except Exception:                       # pragma: no cover - 兜底
    import logging as _logging
    _log = _logging.getLogger("job")

LOCK_EXEMPT_JOBS = frozenset({"watch_loop"})
_JOB_LOCK_THREAD_LOCK = threading.Lock()
# 重入只能同线程：记持有者线程 id + depth，别的线程即使在本进程内也要真去抢文件锁
_JOB_LOCK_DEPTH = 0
_JOB_LOCK_PATH = None
_JOB_LOCK_OWNER = None


def _job_lock_file():
    cache_dir = getattr(cfg, "CACHE_DIR", None)
    if not cache_dir:
        from config import app_paths
        cache_dir = os.path.join(app_paths.app_home(), "data", "cache")
    return os.path.join(cache_dir, ".job.lock")


def _try_lock_fd(fd):
    if sys.platform == "win32":
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_fd(fd):
    if sys.platform == "win32":
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_UN)


def peek_job_lock():
    """非阻塞探测当前是否有跨进程任务持有 .job.lock。"""
    p = _job_lock_file()
    with _JOB_LOCK_THREAD_LOCK:
        if _JOB_LOCK_DEPTH > 0 and _JOB_LOCK_OWNER == threading.get_ident() and _JOB_LOCK_PATH == os.path.abspath(p):
            return False
    if not os.path.exists(p):
        return False
    fd = None
    try:
        fd = os.open(p, os.O_CREAT | os.O_RDWR, 0o600)
        if os.fstat(fd).st_size == 0:
            os.write(fd, b" ")
        _try_lock_fd(fd)
        _unlock_fd(fd)
        return False
    except OSError:
        return True
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


@contextlib.contextmanager
def job_process_lock(job_name="", blocking=True, log=None, poll_interval=0.25):
    """跨进程批处理文件锁：阻止计划任务 --job daily 与界面触发的任务并发读写磁盘。"""
    global _JOB_LOCK_DEPTH, _JOB_LOCK_PATH, _JOB_LOCK_OWNER
    if job_name in LOCK_EXEMPT_JOBS:
        yield
        return
    p = _job_lock_file()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    me = threading.get_ident()

    with _JOB_LOCK_THREAD_LOCK:
        # 只有「同一线程、同一个锁文件」才算重入；别的线程必须重新抢文件锁
        if _JOB_LOCK_DEPTH > 0 and _JOB_LOCK_OWNER == me and _JOB_LOCK_PATH == os.path.abspath(p):
            _JOB_LOCK_DEPTH += 1
            reentrant = True
        else:
            reentrant = False

    if reentrant:
        try:
            yield
        finally:
            with _JOB_LOCK_THREAD_LOCK:
                _JOB_LOCK_DEPTH = max(0, _JOB_LOCK_DEPTH - 1)
                if _JOB_LOCK_DEPTH == 0:
                    _JOB_LOCK_PATH = None
                    _JOB_LOCK_OWNER = None
        return

    fd = os.open(p, os.O_CREAT | os.O_RDWR, 0o600)
    acquired = False
    warned = False
    try:
        if os.fstat(fd).st_size == 0:
            os.write(fd, b" ")
        while True:
            try:
                _try_lock_fd(fd)
                acquired = True
                break
            except OSError as e:
                if not blocking:
                    raise RuntimeError("已有另一个量化后台任务/计划任务正在运行") from e
                if not warned:
                    warned = True
                    msg = "[锁] 检测到另一个后台或计划任务正在运行，等待其释放互斥锁..."
                    if log is not None:
                        log(msg)
                    else:
                        print(msg, flush=True)
                time.sleep(poll_interval)
        with _JOB_LOCK_THREAD_LOCK:
            _JOB_LOCK_DEPTH += 1
            _JOB_LOCK_PATH = os.path.abspath(p)
            _JOB_LOCK_OWNER = me
        yield
    finally:
        if acquired:
            with _JOB_LOCK_THREAD_LOCK:
                _JOB_LOCK_DEPTH = max(0, _JOB_LOCK_DEPTH - 1)
                if _JOB_LOCK_DEPTH == 0:
                    _JOB_LOCK_PATH = None
                    _JOB_LOCK_OWNER = None
            try:
                _unlock_fd(fd)
            except OSError:
                pass
        try:
            os.close(fd)
        except OSError:
            pass


class JobContext:
    """job 内部的输出桥：log / progress / phase / result"""

    def __init__(self):
        self.failed = False
        self.failure = None
        self.results = []

    def log(self, msg=""):
        print(msg, flush=True)

    def progress(self, i, n, code=""):
        print(f"@@PROGRESS {i}/{n} {code}", flush=True)

    def phase(self, name, **extra):
        self.event("phase", {"name": name, **extra})

    def event(self, type_, data):
        print("@@EVENT " + json.dumps({"type": type_, "data": data},
                                      ensure_ascii=False, default=str), flush=True)

    def result(self, data):
        self.results.append(data)
        if isinstance(data, dict) and data.get("ok") is False:
            if not self.failed:
                self.failure = str(data.get("message") or data.get("error") or "任务返回失败")
            self.failed = True
        self.event("result", data)


def _jsonable(obj):
    """把 DataFrame/numpy/日期 等转成可 JSON 的结构"""
    try:
        json.dumps(obj, ensure_ascii=False)
        return obj
    except (TypeError, ValueError):
        pass
    if hasattr(obj, "to_dict"):
        try:
            return obj.to_dict(orient="records")
        except Exception:
            pass
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_jsonable(v) for v in obj]
    if hasattr(obj, "item"):
        try:
            return obj.item()
        except Exception:
            pass
    if isinstance(obj, (datetime.date, datetime.datetime)):
        return obj.isoformat()
    return str(obj)


# ==================== 各 job ====================

def job_fetch_data(ctx, args):
    """抓数据：直接复用 main_body/main.py::update_data（内部打印 @@PROGRESS）"""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "main_body", "main.py")
    if not os.path.isfile(path):  # 冻结态 main.py 在 _internal/main_body/
        path = os.path.join(getattr(sys, "_MEIPASS", ""), "main_body", "main.py")
    spec = importlib.util.spec_from_file_location("quant_main", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    before = _count_local()
    summary = _jsonable(mod.update_data() or {})
    after = _count_local()
    if not isinstance(summary, dict):
        summary = {}
    failed = summary.get("failed") or []
    ok = bool(summary.get("ok", True))
    message = ""
    if not ok:
        message = f"{len(failed)} 只抓取失败" if failed else "数据更新失败"
        ctx.log(message)
    ctx.result({"ok": ok, "message": message, "before": before, "after": after,
                "failed": failed, "success": summary.get("success"),
                "raw_saved": summary.get("raw_saved"), "stale": summary.get("stale")})


def _count_local():
    try:
        return len([f for f in os.listdir(cfg.ETF_DATA_DIR) if f.endswith(".csv")])
    except OSError:
        return 0


def job_strategy2(ctx, args):
    """策略2 全流程（复用 core.runner.run_strategy2）"""
    from core import runner

    def _on_phase(name, **extra):
        if name == "analyze":
            ctx.phase(name)
        else:
            ctx.event("phase", {"name": name, **extra})

    res = runner.run_strategy2(
        strategy_name="策略2",
        push_title="策略2",
        push=bool(args.get("push", True)),
        log=ctx.log,
        on_phase=_on_phase,
    )
    ctx.result(res)


def job_push_last(ctx, args):
    """手动推送：用 last_push.json 里的两池重新推送一次"""
    from core import report

    p = os.path.join(cfg.CACHE_DIR, "last_push.json")
    if not os.path.isfile(p):
        ctx.log("还没有策略结果（last_push.json 不存在），请先运行策略")
        ctx.result({"ok": False, "message": "没有可推送的策略结果"})
        return
    with open(p, "r", encoding="utf-8") as f:
        d = json.load(f)
    watch, rec = d.get("watch", []), d.get("rec", [])
    ctx.log(f"推送 {d.get('strategy')} @ {d.get('time')}：观察 {len(watch)} 只 / 推荐 {len(rec)} 只")
    ok, msg = report.push(d.get("strategy", "策略2"), watch, rec,
                          d.get("senti", 0), d.get("score", 0))
    ctx.result({"ok": bool(ok), "message": msg})


def job_holdings_check(ctx, args):
    from core import holdings as hd
    ctx.log("持仓台账检查（策略2 规则，按收盘价判定）")
    ctx.log("=" * 56)
    rs = hd.check_all()
    ctx.log(hd.format_all(rs))
    ctx.result({"ok": True, "rows": _jsonable(rs)})


def job_forward_fill(ctx, args):
    from core import forward_log as fl
    ctx.log("前向验证：回填 N 日收益")
    ctx.log("=" * 56)
    total, changed = fl.fill()
    ctx.log(f"回填: 共 {total} 条信号，更新 {changed} 项")
    ctx.log("")
    ctx.log(fl.format_stats())
    ctx.result({"ok": True, "total": total, "changed": changed, "stats": fl.stats()})


def _bars(df):
    out = []
    try:
        for _, r in df.iterrows():
            out.append({"t": r["时间"].strftime("%Y-%m-%d %H:%M"),
                        "o": float(r["开"]), "h": float(r["高"]), "l": float(r["低"]),
                        "c": float(r["收"]), "v": float(r["量"])})
    except Exception as e:
        # E-49：K 线解析失败会让前端只看到空图，必须留痕
        _log.warning("K 线解析失败（已有 %d 根）: %s", len(out), e, exc_info=True)
    return out


def job_watch_loop(ctx, args):
    """持续盯盘：codes + levels {code: {stop, target, name}}；TaskManager 取消时直接结束进程"""
    from core import watcher
    codes = args.get("codes") or []
    levels = args.get("levels") or {}
    interval = max(10, int(args.get("interval") or 60))
    push = bool(args.get("push", False))
    stop_file = args.get("stop_file")
    if isinstance(codes, str):
        codes = [codes]
    if not codes:
        ctx.result({"ok": False, "message": "没有要盯的代码"})
        return

    def should_stop():
        return bool(stop_file) and os.path.exists(stop_file)

    def out(text):
        ctx.log(str(text))

    def on_data(a, df):
        ctx.event("watch", {"code": a.get("code") if a else None,
                            "analysis": _jsonable(a),
                            "bars": _bars(df) if df is not None else []})

    ctx.phase("watch")
    # 由 watcher.loop 统一驱动首轮抓取、on_data 推送与告警持久化，避免首轮重复拉取
    watcher.loop(codes, levels, interval, out=out, push=push,
                 should_stop=should_stop, on_data=on_data)
    ctx.result({"ok": True, "stopped": True})


class _Tee:
    """把 job 输出同时写到原 stdout 和每日日志；无控制台时只写日志。"""

    def __init__(self, real_out, log_file):
        self.real_out = real_out
        self.log_file = log_file

    def write(self, s):
        if self.real_out is not None:
            self.real_out.write(s)
        self.log_file.write(s)

    def flush(self):
        if self.real_out is not None:
            self.real_out.flush()
        self.log_file.flush()

    def isatty(self):
        return False


def _ensure_console():
    """窗口化 exe 没有控制台时，给日志输出一个可写的兜底流。"""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        os.makedirs(cfg.CACHE_DIR, exist_ok=True)
        stream = open(os.path.join(cfg.CACHE_DIR, "job_console.log"), "a", encoding="utf-8")
    except Exception:
        stream = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream


def job_daily(ctx, args):
    """每日任务：抓数据 → 策略2 → 回填前向 → 持仓检查；失败推微信并写 data/cache/daily_run_YYYYMMDD.log"""
    from core import notifier
    os.makedirs(cfg.CACHE_DIR, exist_ok=True)
    log_path = os.path.join(cfg.CACHE_DIR, f"daily_run_{datetime.date.today():%Y%m%d}.log")
    real_out, real_err = sys.stdout, sys.stderr
    try:
        with open(log_path, "a", encoding="utf-8") as lf:
            sys.stdout = _Tee(real_out, lf)
            sys.stderr = sys.stdout
            failed = []
            ctx.log(f"===== 每日任务 {datetime.datetime.now():%Y-%m-%d %H:%M:%S} =====")
            steps = [
                ("fetch_data", lambda: job_fetch_data(ctx, {})),
                ("strategy2", lambda: job_strategy2(ctx, {"push": True})),
                ("forward_fill", lambda: job_forward_fill(ctx, {})),
                ("holdings_check", lambda: job_holdings_check(ctx, {})),
            ]
            for i, (name, fn) in enumerate(steps, 1):
                ctx.phase(name, step=i, total=len(steps))
                ctx.progress(i - 1, len(steps), name)
                ctx.log(f"\n===== [{i}/{len(steps)}] {name} =====")
                before_results = len(ctx.results)
                try:
                    fn()
                except Exception as e:
                    failed.append(f"{name}: {e}")
                    ctx.log(f"[失败] {name}: {e}")
                    traceback.print_exc()
                else:
                    bad = next((r for r in ctx.results[before_results:]
                                if isinstance(r, dict) and r.get("ok") is False), None)
                    if bad is not None:
                        reason = str(bad.get("message") or bad.get("error") or "子任务返回失败")
                        failed.append(f"{name}: {reason}")
                        ctx.log(f"[失败] {name}: {reason}")
            ctx.progress(len(steps), len(steps), "完成")
            if failed:
                msg = "\n".join(failed)
                ctx.log(f"每日任务有失败步骤:\n{msg}\n日志: {log_path}")
                try:
                    notifier.send_pushplus_html(
                        f"<h3>量化面板 每日任务失败</h3><pre>{msg}</pre><p>日志: {log_path}</p>",
                        title="量化面板 每日任务失败")
                except Exception as e:
                    # E-49：失败通知发不出去时至少要写日志，否则用户以为「任务没跑」
                    _log.warning("每日任务失败通知推送失败: %s", e, exc_info=True)
            else:
                ctx.log(f"每日任务全部完成，日志: {log_path}")
            result = {"ok": not failed, "failed": failed, "log": log_path}
            if failed:
                result["message"] = "每日任务有失败步骤: " + "；".join(failed)
            ctx.result(result)
    finally:
        sys.stdout = real_out
        sys.stderr = real_err


def job_backup_create(ctx, args):
    from core import backup as bk
    p = bk.make_backup(args.get("note", ""), log=ctx.log)
    pruned = bk.prune_snapshots(log=ctx.log)
    ctx.result({"ok": True, "name": p.name, "path": str(p), "size": p.stat().st_size,
                "pruned": pruned})


def job_backup_restore(ctx, args):
    from pathlib import Path
    from core import backup as bk
    bdir = bk.backup_dir().resolve()
    p = Path(str(args.get("path") or "")).resolve()
    if p.parent != bdir or not bk.NAME_RE.match(p.name) or not p.is_file():
        raise ValueError(f"非法或不存在的快照路径: {args.get('path')}")
    n = bk.restore_snapshot(
        str(p),
        bool(args.get("code_only")),
        log=ctx.log,
        protect=bk.DEFAULT_PROTECT,
    )
    ctx.result({"ok": True, "restored": n})


def job_git_commit(ctx, args):
    from core import backup as bk
    message = (args.get("message") or "").strip() or "update"
    code, out, err = bk.run_git("add", "-A")
    ctx.log(out or err)
    if code != 0:
        raise RuntimeError(err or out or f"git add 退出码 {code}")
    code, out, err = bk.run_git("commit", "-m", message)
    ctx.log(out or err)
    if code != 0:
        raise RuntimeError((err or out or f"git commit 退出码 {code}").strip())
    ctx.result({"ok": True, "message": message, "output": (out or "").strip()})


def job_clear_cache(ctx, args):
    """同 分析面板.on_clear_cache：保留 forward_records / watch_* / ui_state / server.port / .job.lock / history_*

    trade_calendar.json 也必须保留：删掉后 get_target_date() 会降级到「工作日推断」，
    遇节假日会把日期算错（E-36）。
    """
    keep_files = {"ui_state.json", "forward_records.json", "watch_state.json",
                  "watch_alert.log", "server.port", ".job.lock", "trade_calendar.json"}
    removed = 0
    if os.path.exists(cfg.CACHE_DIR):
        for f in os.listdir(cfg.CACHE_DIR):
            if f in keep_files or f.startswith("history_") or f.startswith("daily_run_"):
                continue
            p = os.path.join(cfg.CACHE_DIR, f)
            try:
                if os.path.isfile(p):
                    os.remove(p)
                    removed += 1
                elif os.path.isdir(p):
                    if f == "qfq":
                        shutil.rmtree(p)
                        removed += 1
                    elif f == "minute":
                        for sub in os.listdir(p):
                            sp = os.path.join(p, sub)
                            if os.path.isfile(sp):
                                os.remove(sp)
                                removed += 1
            except Exception as e:
                ctx.log(f"跳过 {f}: {e}")
    ctx.log(f"缓存已清空（{removed} 项；保留前向台账、观察池历史、跟踪状态、交易日历、ui_state.json、server.port、每日日志）")
    ctx.result({"ok": True, "removed": removed})


def job_clear_data(ctx, args):
    ctx.log(f"清空: {cfg.ETF_DATA_DIR}")
    if os.path.exists(cfg.ETF_DATA_DIR):
        shutil.rmtree(cfg.ETF_DATA_DIR)
    os.makedirs(cfg.ETF_DATA_DIR, exist_ok=True)
    ctx.log("已清空全部本地行情数据。")
    ctx.result({"ok": True})


JOBS = {
    "fetch_data": job_fetch_data,
    "strategy2": job_strategy2,
    "push_last": job_push_last,
    "holdings_check": job_holdings_check,
    "forward_fill": job_forward_fill,
    "watch_loop": job_watch_loop,
    "daily": job_daily,
    "backup_create": job_backup_create,
    "backup_restore": job_backup_restore,
    "git_commit": job_git_commit,
    "clear_cache": job_clear_cache,
    "clear_data": job_clear_data,
}


def run_job(name, args):
    fn = JOBS.get(name)
    if fn is None:
        raise KeyError(f"未知 job: {name}（可用: {', '.join(JOBS)}）")
    with job_process_lock(name):
        fn(JobContext(), args or {})


def main(argv=None):
    """命令行入口：--job NAME [--args JSON]"""
    _ensure_console()
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--job" not in argv:
        print("用法: --job <name> [--args json]", file=sys.stderr)
        return 2
    name = argv[argv.index("--job") + 1]
    args = {}
    if "--args" in argv:
        try:
            args = json.loads(argv[argv.index("--args") + 1]) or {}
        except Exception as e:
            print(f"--args 不是合法 JSON: {e}", file=sys.stderr)
            return 2
    ctx = JobContext()
    try:
        fn = JOBS.get(name)
        if fn is None:
            raise KeyError(f"未知 job: {name}（可用: {', '.join(JOBS)}）")
        with job_process_lock(name, log=ctx.log):
            fn(ctx, args)
        if ctx.failed:
            msg = ctx.failure or "任务返回失败"
            print("@@EVENT " + json.dumps({"type": "error", "data": {"message": msg}},
                                          ensure_ascii=False), flush=True)
            return 1
        return 0
    except Exception as e:
        traceback.print_exc()
        print("@@EVENT " + json.dumps({"type": "error", "data": {"message": str(e)}}, ensure_ascii=False), flush=True)
        return 1
