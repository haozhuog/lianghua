"""
job 子进程入口：由 desktop.py --job <name> [--args json] 启动（冻结后是同一个 exe）

stdout 协议（TaskManager 逐行解析）：
  @@PROGRESS i/n code     进度（沿用 main.py 现有格式）
  @@EVENT {json}          结构化事件 {"type": progress|phase|result|error|watch, "data": {...}}
  其余行                  日志
退出码：0 正常；1 异常（已额外发 @@EVENT error）；被 TaskManager terminate 时由其标记 cancelled
"""
import datetime
import importlib.util
import json
import os
import shutil
import sys
import traceback

from config import settings as cfg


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
    """策略2 全流程（同 分析面板._run_strategy）：加载→分析→去重→分池→记录→enrich→缓存→前向→推送"""
    from core import data_processor as dp
    from core import strategy2, pool_manager, report, signal_history, forward_log

    push = bool(args.get("push", True))
    name = "策略2"
    data_dict = dp.load_all_clean()
    if not data_dict:
        ctx.log("无可用数据")
        ctx.result({"ok": False, "message": "无可用数据"})
        return
    ctx.log(f"成功加载 {len(data_dict)} 只")
    ctx.phase("analyze")
    results, ms, msc = strategy2.analyze_all(data_dict)
    if not results:
        ctx.log(f"市场情绪 {ms:.0f}/100   市场评分 {msc:.0f}/100")
        ctx.log("无有效结果")
        ctx.result({"ok": True, "empty": True, "senti": ms, "score": msc, "watch": [], "rec": []})
        return
    ctx.log(f"市场情绪 {ms:.0f}/100   市场评分 {msc:.0f}/100")
    ctx.event("phase", {"name": "pools", "senti": ms, "score": msc})
    results = pool_manager.dedup_similar(results, report.get_etf_name)
    wr, rr = pool_manager.split_pools(results, name, 5, 3, 6, strategy2.EXCLUDE_CODES)
    for r in wr + rr:
        r["_name"] = r.get("_name") or report.get_etf_name(r["code"])
    signal_history.record_today(name, [r["code"] for r in wr] + [r["code"] for r in rr])
    watch = [report.enrich(r, data_dict, True) for r in wr]
    rec = [report.enrich(r, data_dict, False) for r in rr]
    report.print_pools(name, watch, rec)
    try:
        report.save_push_cache(name, watch, rec, ms, msc, data_dict)
        ctx.log("推送缓存已更新: " + os.path.join(cfg.CACHE_DIR, "last_push.json"))
    except Exception:
        ctx.log("[警告] 写推送缓存失败，推送信息仍为上一次快照")
        traceback.print_exc()
    try:
        _n, msg = forward_log.record(wr, rr, data_dict)
        ctx.log("前向记录: " + msg)
    except Exception as e:
        ctx.log(f"[警告] 前向记录写入失败: {e}")
    pushed = False
    push_message = ""
    if push:
        pushed, push_message = report.push(name, watch, rec, ms, msc)
        ctx.log("推送成功" if pushed else f"推送失败: {push_message}")
    else:
        ctx.log("已跳过微信推送（push=false）")
    try:
        dp.clean_qfq_cache({s["code"] for s in watch + rec})
    except Exception:
        pass
    result = {"ok": True, "senti": ms, "score": msc,
              "watch": [s["code"] for s in watch], "rec": [s["code"] for s in rec],
              "pushed": bool(pushed), "push_message": push_message}
    if push and not pushed:
        result["ok"] = False
        result["message"] = f"推送失败: {push_message}"
    ctx.result(result)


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
    except Exception:
        pass
    return out


def job_watch_loop(ctx, args):
    """持续盯盘：codes + levels {code: {stop, target, name}}；TaskManager 取消时直接结束进程"""
    from core import watcher
    codes = args.get("codes") or []
    levels = args.get("levels") or {}
    interval = int(args.get("interval") or 60)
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
                            "analysis": _jsonable(a), "bars": _bars(df)})

    ctx.phase("watch")
    for code in codes:
        lv = levels.get(code) or {}
        try:
            df = watcher.refresh(code)
            a = watcher.analyze(code, df, lv.get("stop"), lv.get("target"), lv.get("name", ""))
            for line in watcher.format_lines(a):
                ctx.log(line)
            on_data(a, df)
        except Exception as e:
            ctx.log(f"[信息跟踪] {code} 出错: {e}")
    watcher.loop(codes, levels, interval, out=out, push=False,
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
                except Exception:
                    pass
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
    from core import backup as bk
    n = bk.restore_snapshot(args["path"], bool(args.get("code_only")), log=ctx.log)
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
    """同 分析面板.on_clear_cache：保留 forward_records / watch_* / ui_state / history_*"""
    keep_files = {"ui_state.json", "forward_records.json", "watch_state.json", "watch_alert.log"}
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
    ctx.log(f"缓存已清空（{removed} 项；保留前向台账、观察池历史、跟踪状态、ui_state.json、每日日志）")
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
