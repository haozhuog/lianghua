"""
前向验证记录 CLI —— 薄包装，实现见 main_body/core/forward_log.py（本文件只做 argparse + 转发）

用法（在 主体\\零散文件\\ 下执行，路径相对 主体\\）
    启动.bat tools/forward_log.py --record     # 记录今天的出票（会离线跑一遍策略2）
    启动.bat tools/forward_log.py --fill       # 回填 N 日收益与状态（读本地 CSV）
    启动.bat tools/forward_log.py --stats      # 看统计
    启动.bat tools/forward_log.py --fill --stats
"""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "main_body"))

from core import forward_log as fl


def do_record():
    """离线跑一遍策略2，把出票写进台账（不推送、不写推送缓存）"""
    from core import data_processor as dp
    from core import strategy2
    from core import pool_manager
    from core import report

    data_dict = dp.load_all_clean()
    if not data_dict:
        print("本地无可用数据，先补行情")
        return 1
    results, ms, msc = strategy2.analyze_all(data_dict)
    if not results:
        print("策略2 今日无出票")
        return 0
    results = pool_manager.dedup_similar(results, report.get_etf_name)
    for r in results:
        r["_name"] = report.get_etf_name(r["code"])
    wr, rr = pool_manager.split_pools(results, "策略2", 5, 3, 6,
                                      strategy2.EXCLUDE_CODES)
    # split_pools 只读历史，观察池历史由调用方显式落盘
    from core import signal_history as sh
    sh.record_today("策略2", [r["code"] for r in wr] + [r["code"] for r in rr])
    n, msg = fl.record(wr, rr, data_dict)
    print("观察池 %d 只 / 推荐池 %d 只" % (len(wr), len(rr)))
    print(msg)
    return 0


def main():
    ap = argparse.ArgumentParser(description="前向验证记录")
    ap.add_argument("--record", action="store_true", help="记录今天的出票")
    ap.add_argument("--fill", action="store_true", help="回填 N 日收益与状态")
    ap.add_argument("--stats", action="store_true", help="看统计")
    args = ap.parse_args()

    if not (args.record or args.fill or args.stats):
        ap.print_help()
        return 0

    if args.record:
        rc = do_record()
        if rc:
            return rc
    if args.fill:
        total, changed = fl.fill()
        print("回填完成：共 %d 条信号，本次更新 %d 项" % (total, changed))
    if args.stats:
        print()
        print(fl.format_stats())
    return 0


if __name__ == "__main__":
    sys.exit(main())
