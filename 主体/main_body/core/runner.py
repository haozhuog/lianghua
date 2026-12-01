"""策略 2 统一跑批编排：分析面板、独立入口 策略2.py、Web 后台 job_strategy2 共用。"""
import os
import traceback

from config import settings as cfg

from core.logging_setup import get_logger as _get_logger

_log = _get_logger(__name__)


def run_strategy2(
    strategy_name="策略2",
    push_title="策略2 均线反转",
    push=True,
    analyzer=None,
    log=None,
    on_phase=None,
    clean_cache=True,
):
    """执行完整策略 2 流程：加载→分析→去重→分池→记录→enrich→缓存→前向→推送。"""
    from core import data_processor as dp
    from core import forward_log, pool_manager, report, signal_history
    if analyzer is None:
        from core import strategy2 as analyzer

    emit = log or print
    phase = on_phase or (lambda *_a, **_k: None)

    data_dict = dp.load_all_clean()
    if not data_dict:
        emit("无可用数据")
        return {"ok": False, "empty_data": True, "message": "无可用数据"}

    emit(f"成功加载 {len(data_dict)} 只")
    phase("analyze")
    results, ms, msc = analyzer.analyze_all(data_dict)
    if not results:
        emit(f"市场情绪 {ms:.0f}/100   市场评分 {msc:.0f}/100")
        emit("无有效结果")
        return {"ok": True, "empty": True, "senti": ms, "score": msc, "watch": [], "rec": []}

    emit(f"市场情绪 {ms:.0f}/100   市场评分 {msc:.0f}/100")
    phase("pools", senti=ms, score=msc)

    results = pool_manager.dedup_similar(results, report.get_etf_name)
    exclude_codes = getattr(analyzer, "EXCLUDE_CODES", set())
    wr, rr = pool_manager.split_pools(results, strategy_name, 5, 3, 6, exclude_codes)
    for r in wr + rr:
        r["_name"] = r.get("_name") or report.get_etf_name(r["code"])

    # split_pools 只读历史，观察池/推荐池当日记录由调用方显式落盘
    signal_history.record_today(strategy_name, [r["code"] for r in wr] + [r["code"] for r in rr])

    watch = [report.enrich(r, data_dict, True) for r in wr]
    rec = [report.enrich(r, data_dict, False) for r in rr]
    report.print_pools(strategy_name, watch, rec)

    try:
        report.save_push_cache(push_title, watch, rec, ms, msc, data_dict)
        emit("推送缓存已更新: " + os.path.join(cfg.CACHE_DIR, "last_push.json"))
    except Exception:
        emit("[警告] 写推送缓存失败，推送信息仍为上一次快照")
        traceback.print_exc()

    # 前向验证记录：传原始结果（含 plan/levels），不能传 enrich 后的展示字典
    try:
        _n, msg = forward_log.record(wr, rr, data_dict)
        emit("前向记录: " + msg)
    except Exception as e:
        emit(f"[警告] 前向记录写入失败: {e}")

    pushed = False
    push_message = ""
    if push:
        pushed, push_message = report.push(push_title, watch, rec, ms, msc)
        emit("推送成功" if pushed else f"推送失败: {push_message}")
    else:
        emit("已跳过微信推送（push=false）")

    if clean_cache:
        try:
            dp.clean_qfq_cache({s["code"] for s in watch + rec})
        except Exception as e:
            _log.warning("run_strategy2 失败: %s", e, exc_info=True)

    out = {
        "ok": True,
        "senti": ms,
        "score": msc,
        "watch": [s["code"] for s in watch],
        "rec": [s["code"] for s in rec],
        "pushed": bool(pushed),
        "push_message": push_message,
    }
    if push and not pushed:
        out["ok"] = False
        out["message"] = f"推送失败: {push_message}"
    return out
