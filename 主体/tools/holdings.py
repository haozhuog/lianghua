"""
持仓台账 CLI —— 薄包装，实现见 main_body/core/holdings.py（本文件只做 argparse + 转发）

用法（在 主体\\零散文件\\ 下执行，路径相对 主体\\）
    # 列出并跑离场判定
    启动.bat tools/holdings.py --check

    # 登记买入（价格、股数必填；日期默认今天）
    启动.bat tools/holdings.py --buy 560860 1.110 100 --date 2026-11-24 --note 建仓

    # 登记卖出
    启动.bat tools/holdings.py --sell 560860 --price 1.160 --date 2026-11-26

    # 只看台账，不算离场
    启动.bat tools/holdings.py --list

    # 已平仓记录
    启动.bat tools/holdings.py --closed
"""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "main_body"))

from core import holdings as hd


def main():
    ap = argparse.ArgumentParser(description="持仓台账 + 离场判定（策略2 规则）")
    ap.add_argument("--check", action="store_true", help="跑离场判定")
    ap.add_argument("--list", action="store_true", help="只列台账")
    ap.add_argument("--closed", action="store_true", help="看已平仓记录")
    ap.add_argument("--buy", nargs=3, metavar=("CODE", "PRICE", "SHARES"), help="登记买入")
    ap.add_argument("--sell", metavar="CODE", help="登记卖出")
    ap.add_argument("--price", type=float, help="卖出价")
    ap.add_argument("--date", help="日期 YYYY-MM-DD，默认今天")
    ap.add_argument("--note", default="", help="备注")
    ap.add_argument("--name", default="", help="名称")
    args = ap.parse_args()

    if args.buy:
        code, price, shares = args.buy
        ok, msg = hd.buy(code, float(price), int(shares), args.date, args.note, args.name)
        print(msg)
        return 0 if ok else 1

    if args.sell:
        ok, msg = hd.sell(args.sell, args.price, args.date, args.note)
        print(msg)
        return 0 if ok else 1

    if args.closed:
        c = hd.load_closed()
        if not c:
            print("暂无已平仓记录")
            return 0
        for k, h in c.items():
            print("%s %s  买 %.3f(%s) → 卖 %s  收益 %s%%  %s 元" % (
                h.get("code"), h.get("name"),
                h.get("buy_price") or 0, h.get("buy_date"),
                ("%.3f" % h["sell_price"]) if h.get("sell_price") else "未填",
                h.get("pnl_pct", "-"), h.get("pnl_amount", "-")))
        return 0

    if args.list:
        hs = hd.load_holdings()
        if not hs:
            print("当前无持仓")
            return 0
        for code, h in hs.items():
            print("%s %s  买入 %.3f（%s）%d 股  %s" % (
                code, h.get("name"), h.get("buy_price") or 0,
                h.get("buy_date"), h.get("shares") or 0, h.get("notes") or ""))
        return 0

    # 默认 --check
    print(hd.format_all())
    return 0


if __name__ == "__main__":
    sys.exit(main())
