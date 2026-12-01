#!/usr/bin/env python3
"""策略2 - 均线乖离率反转（独立入口）

实现见 main_body/core/strategy2.py（212 行，真正的策略逻辑）；
本文件只是给 面板/"运行策略2" 按钮用的薄包装，同名是为了沿用旧入口路径，不要在这里写策略。
"""
import os
import sys

# 路径：策略2.py -> 策略2 -> 策略 -> 操控面板 -> 主体
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "main_body"))
from core import runner
from core import strategy2 as strategy

EXCLUDE_CODES = strategy.EXCLUDE_CODES


def main():
    print("=" * 70)
    print("策略2 - 均线乖离率反转")
    print("=" * 70)

    res = runner.run_strategy2(
        strategy_name="策略2",
        push_title="策略2 均线反转",
        push=True,
        log=print,
    )
    if res.get("empty"):
        print("今日无符合条件的票")

    input("\n按回车键关闭...")


if __name__ == "__main__":
    main()
