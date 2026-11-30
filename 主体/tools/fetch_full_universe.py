#!/usr/bin/env python3
"""
全量 ETF 历史库下载器（只存不改）

设计原则
--------
1. 只存不改：新浪返回什么就存什么，不做 fix_breaks、不做涨跌剔除、不删行。
   原库里那套"断崖修正"会把真实暴跌当异常抹掉，研库不能这么干。
2. 只做标注：额外加两列
      - 复权      hfq / none      数据是否带后复权
      - 异常跳空   0 / 1           相邻收盘比 >1.6 或 <0.6（疑似份额折算/拆分）
   标注不改变任何价格，下游想用就用，不想用就忽略。
3. 独立目录：写入 data/ETF_all/，完全不碰 data/ETF/ 和 main.py。
4. 断点续传：已存在且足够新的文件跳过；原子写入（tmp + replace）。

用法
----
    python tools/fetch_full_universe.py                 # 增量补齐
    python tools/fetch_full_universe.py --force         # 忽略已有，全部重下
    python tools/fetch_full_universe.py --limit 50      # 只跑前 50 只（测试）
    python tools/fetch_full_universe.py --delay 1.5     # 调整抓取间隔
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "main_body"))

import numpy as np
import pandas as pd

from config import settings as cfg
from core import data_processor as dp

OUT_DIR = os.path.join(cfg.DATA_DIR, "ETF_all")
LOG_DIR = os.path.join(ROOT, "logs")
LOG_FILE = os.path.join(LOG_DIR, "fetch_full.log")
MANIFEST = os.path.join(OUT_DIR, "manifest.json")
SUMMARY = os.path.join(OUT_DIR, "summary.csv")

BREAK_LOW, BREAK_HIGH = 0.6, 1.6
FRESH_DAYS = 6


def log(msg: str):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    os.makedirs(LOG_DIR, exist_ok=True)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def safe_name(name: str, code: str) -> str:
    s = "".join(ch for ch in str(name) if ch not in '\\/*?:"<>|').strip()
    return s or code


def annotate(df: pd.DataFrame, adjusted: bool) -> pd.DataFrame:
    """只加标记列，不改任何价格"""
    out = df.copy()
    out["复权"] = "hfq" if adjusted else "none"
    ratio = out["收盘"] / out["收盘"].shift(1)
    jump = (ratio > BREAK_HIGH) | (ratio < BREAK_LOW)
    out["异常跳空"] = jump.fillna(False).astype(int)
    return out


def save_atomic(df: pd.DataFrame, path: str):
    tmp = path + ".tmp"
    df.to_csv(tmp, index=False, encoding="utf-8-sig")
    os.replace(tmp, path)


def last_date_of(path: str) -> str | None:
    try:
        s = pd.read_csv(path, usecols=["日期"])["日期"]
        return str(s.iloc[-1])[:10] if len(s) else None
    except Exception:
        return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--delay", type=float, default=None, help="抓取间隔秒数（默认 2~4 随机）")
    args = ap.parse_args(argv)

    os.makedirs(OUT_DIR, exist_ok=True)
    os.makedirs(LOG_DIR, exist_ok=True)

    log("=" * 64)
    log("全量 ETF 历史库下载（只存不改模式）")

    names = dp.get_all_etf_names()
    if not names:
        log("获取 ETF 列表失败，终止")
        return 1
    codes = sorted(names.keys())
    if args.limit:
        codes = codes[: args.limit]
    log(f"目标 {len(codes)} 只 → {OUT_DIR}")

    tally = {"ok": [], "skip": [], "fail": []}
    rows_info = []
    t0 = time.time()
    lo, hi = (args.delay, args.delay) if args.delay else (2.0, 4.0)

    for i, code in enumerate(codes, 1):
        name = names.get(code, code)
        path = os.path.join(OUT_DIR, f"{code}_{safe_name(name, code)}.csv")

        if not args.force and os.path.exists(path):
            last = last_date_of(path)
            cutoff = (pd.Timestamp.now() - pd.Timedelta(days=FRESH_DAYS)).strftime("%Y-%m-%d")
            if last and last >= cutoff:
                tally["skip"].append(code)
                continue

        try:
            df, adjusted = dp.fetch_with_retry(code, max_retries=2)
            if df is None or df.empty:
                tally["fail"].append(code)
                log(f"({i}/{len(codes)}) {code} {name} 抓取失败")
                time.sleep(random.uniform(lo, hi))
                continue

            df = df.drop_duplicates(subset=["日期"]).sort_values("日期").reset_index(drop=True)
            out = annotate(df, adjusted)
            save_atomic(out, path)

            tally["ok"].append(code)
            rows_info.append({
                "code": code, "name": name, "rows": len(out),
                "first": str(out["日期"].iloc[0])[:10],
                "last": str(out["日期"].iloc[-1])[:10],
                "adjusted": "hfq" if adjusted else "none",
                "jumps": int(out["异常跳空"].sum()),
            })

        except Exception as e:
            tally["fail"].append(code)
            log(f"({i}/{len(codes)}) {code} 异常 {type(e).__name__}: {e}")

        if i % 25 == 0 or i == len(codes):
            el = max(time.time() - t0, 1e-9)
            rate = i / el
            eta = (len(codes) - i) / rate / 60 if rate > 0 else 0
            log(f"({i}/{len(codes)}) 成功{len(tally['ok'])} 跳过{len(tally['skip'])} "
                f"失败{len(tally['fail'])} | {rate:.2f} 只/秒 | 剩余约 {eta:.0f} 分钟")

        time.sleep(random.uniform(lo, hi))

    # 汇总
    if rows_info:
        pd.DataFrame(rows_info).sort_values("rows", ascending=False).to_csv(
            SUMMARY, index=False, encoding="utf-8-sig")

    payload = {
        "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "mode": "store-raw-no-modify",
        "total": len(codes),
        "ok": len(tally["ok"]),
        "skipped": len(tally["skip"]),
        "failed": len(tally["fail"]),
        "fail_codes": tally["fail"],
        "elapsed_min": round((time.time() - t0) / 60, 1),
    }
    with open(MANIFEST, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)

    log("=" * 64)
    log(f"完成：成功 {payload['ok']} / 跳过 {payload['skipped']} / 失败 {payload['failed']}")
    log(f"耗时 {payload['elapsed_min']} 分钟")
    log(f"清单 → {MANIFEST}")
    log(f"明细 → {SUMMARY}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
