#!/usr/bin/env python3
"""查看本地数据状态（含复权标记 + 数据新鲜度）"""
import os
import sys
import pandas as pd
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "main_body"))

from config import settings as cfg


def get_target_date():
    today = date.today()
    yesterday = today - timedelta(days=1)
    if yesterday.weekday() == 5:
        target = yesterday - timedelta(days=1)
    elif yesterday.weekday() == 6:
        target = yesterday - timedelta(days=2)
    else:
        target = yesterday
    # 工作日 15:30 后收盘数据已出，目标日用今天（OVERRIDE_TODAY_1530）
    import datetime as _dt
    _n = _dt.datetime.now()
    if _n.weekday() < 5 and _n.time() >= _dt.time(15, 30) and str(today)[:10] == _n.date().isoformat():
        target = today
    return target


if __name__ == "__main__":
    print("=" * 100)
    print("本地数据状态")
    print("=" * 100)

    if not os.path.exists(cfg.ETF_DATA_DIR):
        print("数据目录不存在")
        input("\n按回车键关闭...")
        sys.exit()

    files = [f for f in os.listdir(cfg.ETF_DATA_DIR) if f.endswith(".csv")]
    target = get_target_date()
    print(f"文件数: {len(files)}　目标日期: {target}（最近交易日）\n")

    if not files:
        print("无数据文件")
        input("\n按回车键关闭...")
        sys.exit()

    # save_etf_data 写入的标记是 "hfq"（后复权）/ "none"，不是 "qfq"
    stats = {"hfq": 0, "none": 0, "unknown": 0}
    behind_list = []

    print(f"{'代码':<8} {'名称':<20} {'行数':<7} {'最后日期':<12} {'状态':<10} {'复权':<8}")
    print("-" * 100)

    for f in sorted(files):
        path = os.path.join(cfg.ETF_DATA_DIR, f)
        code = f.split("_")[0]
        name = f.replace(".csv", "").replace(code + "_", "")

        try:
            df = pd.read_csv(path)

            if "复权" in df.columns and len(df) > 0:
                adj = df["复权"].iloc[-1]
                if adj == "hfq":
                    stats["hfq"] += 1
                    adj_mark = "后复权"
                elif adj == "none":
                    stats["none"] += 1
                    adj_mark = "未复权"
                else:
                    stats["unknown"] += 1
                    adj_mark = "?"
            else:
                stats["unknown"] += 1
                adj_mark = "无标记"

            if "日期" not in df.columns:
                print(f"{code:<8} {name[:18]:<20} 读取失败: 无日期列")
                continue

            dts = pd.to_datetime(df["日期"].astype(str).str[:10], errors="coerce").dropna()
            if dts.empty:
                print(f"{code:<8} {name[:18]:<20} 读取失败: 日期无效")
                continue

            last = dts.max().date()
            gap = (target - last).days

            if gap <= 0:
                status = "✓ 最新"
            elif gap <= 3:
                status = f"⚠ 落后{gap}天"
            else:
                status = f"✗ 落后{gap}天"
                behind_list.append((code, name, str(last), gap))

            print(f"{code:<8} {name[:18]:<20} {len(df):<7} {str(last):<12} {status:<10} {adj_mark:<8}")

        except Exception as e:
            print(f"{code:<8} {name[:18]:<20} 读取失败: {e}")

    print("-" * 100)

    print(f"\n【复权统计】")
    print(f"  后复权(hfq): {stats['hfq']} 只")
    print(f"  未复权(none): {stats['none']} 只")
    print(f"  无标记: {stats['unknown']} 只")

    if behind_list:
        print(f"\n【数据落后>3天: {len(behind_list)} 只】")
        for code, name, last, gap in behind_list[:30]:
            print(f"  {code}  {name[:18]}  最后 {last}  落后 {gap} 天")
        if len(behind_list) > 30:
            print(f"  （还有 {len(behind_list) - 30} 只）")
    else:
        print("\n✅ 所有数据都在3天以内")

    print("=" * 100)
    input("\n按回车键关闭...")
