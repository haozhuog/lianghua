#!/usr/bin/env python3
"""策略2 - 均线乖离率反转"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "main_body"))

# 路径修正：策略2.py -> 策略2 -> 策略 -> 操控面板 -> py_envs
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))), "main_body"))
from core import data_processor as dp
from core import strategy2 as strategy
from core import pool_manager
from core import report

EXCLUDE_CODES = {"511010", "511660", "511880", "511990", "511260"}


def main():
    print("=" * 70)
    print("策略2 - 均线乖离率反转")
    print("=" * 70)

    data_dict = dp.load_all_clean()
    if not data_dict:
        print("无可用数据")
        input("\n按回车键关闭...")
        return

    results, market_senti, market_score = strategy.analyze_all(data_dict)
    if not results:
        print("\n市场情绪 {:.0f}/100　市场评分 {:.0f}/100".format(market_senti, market_score))
        print("今日无符合条件的票")
        input("\n按回车键关闭...")
        return

    print(f"\n市场情绪 {market_senti:.0f}/100　市场评分 {market_score:.0f}/100")
    print(f"分析总数 {len(results)} 只\n")

    # 同类去重
    results = pool_manager.dedup_similar(results, report.get_etf_name)

    # 分池（用"策略2"分开的历史记录）
    watch_raw, rec_raw = pool_manager.split_pools(
        results,
        strategy_name="策略2",
        recent_days=5,
        max_watch=3,
        total_max=6,
        exclude_codes=EXCLUDE_CODES,
    )

    # 补充信息
    watch_pool = [report.enrich(r, data_dict, is_watch=True) for r in watch_raw]
    rec_pool = [report.enrich(r, data_dict, is_watch=False) for r in rec_raw]

    # 终端输出
    report.print_pools("策略2", watch_pool, rec_pool)

    # 推送
    report.save_push_cache("策略2 均线反转", watch_pool, rec_pool,
                           market_senti, market_score, data_dict)

    report.push("策略2 均线反转", watch_pool, rec_pool, market_senti, market_score)

    # 清理 qfq 缓存
    keep = set()
    for s in watch_pool:
        keep.add(s["code"])
    for s in rec_pool:
        keep.add(s["code"])
    try:
        dp.clean_qfq_cache(keep)
    except Exception:
        pass

    input("\n按回车键关闭...")


if __name__ == "__main__":
    main()
