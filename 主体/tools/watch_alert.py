"""
盯盘 CLI（独立脚本；面板里也能当模块调 watcher.loop）

用法
  venv/bin/python tools/watch_alert.py --code 159205 --stop 1.244 --target 1.401 --once
  venv/bin/python tools/watch_alert.py --code 159205 --stop 1.244 --target 1.401 --loop
  venv/bin/python tools/watch_alert.py --code 159205 --once --no-push

--stop / --target 不填就只按分时均价 / 开盘30分钟区间 / 量能判断
缓存：data/cache/minute/{code}_5m.csv（只留最近 2 个交易日）
状态：data/cache/watch_state.json（当天已推过的条件）
日志：data/cache/watch_alert.log
"""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "main_body"))

from core import watcher


def main():
    ap = argparse.ArgumentParser(description="5 分钟盯盘")
    ap.add_argument("--code", required=True, help="ETF 代码，如 159205")
    ap.add_argument("--name", default="", help="名称，只用于显示")
    ap.add_argument("--stop", type=float, default=None, help="止损价")
    ap.add_argument("--target", type=float, default=None, help="目标价")
    ap.add_argument("--interval", type=float, default=watcher.POLL, help="轮询秒数，默认 60")
    ap.add_argument("--days", type=int, default=watcher.KEEP_DAYS, help="缓存保留交易日数，默认 2")
    ap.add_argument("--once", action="store_true", help="只跑一次")
    ap.add_argument("--no-push", action="store_true", help="只打印不推微信")
    ap.add_argument("--no-cache", action="store_true", help="不写缓存，直接抓")
    args = ap.parse_args()

    push = not args.no_push
    levels = {args.code: {"stop": args.stop, "target": args.target, "name": args.name}}

    if args.once:
        df = watcher.fetch_min(args.code) if args.no_cache else watcher.refresh(args.code, args.days)
        a = watcher.analyze(args.code, df, args.stop, args.target, args.name)
        if not a:
            print("没有可用分钟线")
            return 1
        for line in watcher.format_lines(a):
            print(line)
        print("窗口 %d 根 / 今日 %d 根" % (a["bars_total"], a["bars_today"]))
        state = watcher.load_state()
        fired = watcher.check_alerts(a, state)
        if push:
            watcher.save_state(state)
        if fired:
            for f in fired:
                print(">>", f)
            if push:
                ok, msg = watcher.push_alerts(a, fired)
                print("[推送]", "成功" if ok else "失败", msg)
        else:
            print("（本次无触发）")
        return 0

    watcher.loop([args.code], levels, args.interval, push=push, days=args.days)
    return 0


if __name__ == "__main__":
    sys.exit(main())