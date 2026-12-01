"""逐个校验 ETF CSV：不仅要能解析，还必须有足够的数据行。

上次的检查只统计「解析异常数」，全零文件 read_csv 返回 0 行但不抛异常，
所以漏判了。这里显式校验行数。
"""

import glob
import os
import sys

# 一次性诊断脚本（2026-11-30 从 AI/ 移到 零散文件/；AI/ 只放文档）
# 用法：在 主体\零散文件\ 下  启动.bat _chk_etf.py
D = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "ETF")

import pandas as pd

files = sorted(glob.glob(os.path.join(D, "*.csv")))
print(f"CSV 总数: {len(files)}")

MIN_ROWS = 100          # 正常应有数百到上千行
empty, low, ok = [], [], 0
total_rows = 0

for f in files:
    name = os.path.basename(f)
    sz = os.path.getsize(f)
    try:
        df = pd.read_csv(f)
        n = len(df)
        total_rows += n
        if n == 0:
            empty.append((name, sz))
        elif n < MIN_ROWS:
            low.append((name, n, sz))
        else:
            ok += 1
    except Exception as e:
        empty.append((name, f"PARSE_FAIL {str(e)[:50]}"))

print(f"正常(>= {MIN_ROWS} 行): {ok}")
print(f"空文件(0 行)      : {len(empty)}")
print(f"行数偏少           : {len(low)}")
print(f"总数据行           : {total_rows:,}")

if empty:
    print("\n空文件清单:")
    for x in empty[:20]:
        print("  ", x)
if low:
    print("\n行数偏少:")
    for x in low[:10]:
        print("  ", x)

sys.exit(0 if not empty else 1)
