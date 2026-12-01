"""
数据处理主入口 - 动态同步 + 增量更新

流程：
  1. 动态获取当天成交额前N
  2. 对比本地库：
     - 库里有 + 在前N → 检查数据是否最新，不最新就抓取
     - 库里没有 + 在前N → 抓取
     - 库里有 + 不在前N → 删除

E-66：原 update_data 是 183 行的单体函数（取数→计算→判定→输出全塞一起），
这里按「规划 → 删除 → 抓取 → 快照 → 汇总」拆成小函数，行为与输出文案保持不变。
"""
import os
import time
import random
import datetime
import pandas as pd
from tqdm import tqdm

from config import settings as cfg
from core import data_processor as dp
from core.logging_setup import get_logger as _get_logger

_log = _get_logger(__name__)

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def print_banner():
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"""
╔══════════════════════════════════════════════════════════╗
║                    数据同步程序启动                       ║
╠══════════════════════════════════════════════════════════╣
║  启动时间: {now}                          ║
║  数据源:   新浪财经（后复权）                            ║
║  目标池:   成交额前 {cfg.DYNAMIC_ETF_COUNT} 只                         ║
║  模式:     动态同步 + 增量更新                           ║
╚══════════════════════════════════════════════════════════╝
""")


def get_target_date(now=None):
    return dp.get_target_date(now=now)


def get_local_codes():
    """扫描本地所有ETF代码"""
    codes = {}
    if not os.path.exists(cfg.ETF_DATA_DIR):
        return codes
    for f in os.listdir(cfg.ETF_DATA_DIR):
        if f.endswith(".csv"):
            code = f.split("_")[0]
            codes[code] = f
    return codes


# ==================== 1. 规划 ====================

def plan_sync(target_list, list_source, local_codes):
    """算出 保留/需更新/新增/待删除 四类（纯计算，无副作用）"""
    target_set = set(target_list)
    local_set = set(local_codes.keys())
    target_date = get_target_date()

    to_keep = local_set & target_set
    to_fetch_new = target_set - local_set
    to_delete = local_set - target_set

    to_update, skip_count = [], 0
    for code in to_keep:
        local_last = dp.get_local_latest_date(code)
        if local_last is None:
            to_update.append(code)
            continue
        try:
            local_date = datetime.datetime.strptime(str(local_last), "%Y%m%d").date()
        except (TypeError, ValueError):
            _log.warning("本地日期无法解析，按需更新: %s -> %r", code, local_last)
            to_update.append(code)
            continue
        if local_date < target_date:
            to_update.append(code)
        else:
            skip_count += 1

    return {
        "target_date": target_date,
        "to_keep": to_keep,
        "to_fetch_new": to_fetch_new,
        "to_update": to_update,
        "to_delete": to_delete,
        "skip_count": skip_count,
        # 回退到配置列表只说明接口抖动，不代表排名真的变了：这种情况一律不删
        "safe_to_prune": list_source != "fallback",
    }


def print_plan(plan):
    print("同步计划:")
    print(f"  保留已最新: {plan['skip_count']} 只")
    print(f"  保留需更新: {len(plan['to_update'])} 只")
    print(f"  新增(需抓取): {len(plan['to_fetch_new'])} 只")
    n_del = len(plan["to_delete"])
    if plan["safe_to_prune"]:
        print(f"  删除(不在前{cfg.DYNAMIC_ETF_COUNT}): {n_del} 只")
    else:
        print(f"  删除: 0 只（目标池来自配置列表回退，跳过删除 {n_del} 只）")
    print()


# ==================== 2. 删除 ====================

def prune_local(plan, local_codes):
    """删除不在目标池的本地文件，返回删除的代码数"""
    to_delete = plan["to_delete"]
    if not to_delete:
        return 0
    if not plan["safe_to_prune"]:
        print(f"⚠️ 已跳过删除 {len(to_delete)} 只：目标池是配置列表回退，不代表真实排名\n")
        return 0

    print(f"正在删除 {len(to_delete)} 只不在前{cfg.DYNAMIC_ETF_COUNT}的ETF...")
    deleted = 0
    for code in to_delete:
        paths = dp.find_etf_files(code) or (
            [os.path.join(cfg.ETF_DATA_DIR, local_codes[code])] if local_codes.get(code) else []
        )
        removed_any = False
        for path in paths:
            try:
                os.remove(path)
                removed_any = True
            except OSError as e:
                _log.warning("删除失败 %s: %s", path, e)
        if removed_any:
            deleted += 1
    print(f"✅ 已删除 {deleted} 只\n")
    return deleted


# ==================== 3. 抓取 ====================

def _progress_bar(items):
    """终端里用 tqdm；面板（stdout 被捕获）里改输出 @@PROGRESS 行"""
    import sys as _sys
    tty = bool(getattr(_sys.stderr, "isatty", lambda: False)())
    if tty:
        return tqdm(items, desc="抓取", ncols=100, unit="只"), True
    return items, False


def fetch_one(code, target_date, name_map, stats):
    """抓一只：清洗成功走 clean，失败落 raw 兜底。返回是否写入成功"""
    df, is_adjusted = dp.fetch_with_retry(code)
    if df is None:
        stats["failed"].append(code)
        return False

    try:
        df["日期"] = pd.to_datetime(df["日期"].astype(str).str[:10], errors="coerce")
        last_date = df["日期"].dropna().max()
        if pd.notna(last_date):
            gap = (target_date - last_date.date()).days
            if gap > 0:
                stats["too_old"].append((code, str(last_date.date()), gap))
    except Exception as e:
        _log.warning("判断数据新鲜度失败 %s: %s", code, e, exc_info=True)

    name = name_map.get(code, code)
    cleaned = dp.clean_data(df)
    if cleaned is not None:
        cleaned["清洗"] = "ok"
        dp.save_etf_data(code, cleaned, name=name, adjusted=is_adjusted)
        stats["success"] += 1
    else:
        raw_df = df.copy()
        raw_df["日期"] = pd.to_datetime(raw_df["日期"].astype(str).str[:10], errors="coerce")
        raw_df = raw_df.dropna(subset=["日期"]).sort_values("日期").reset_index(drop=True)
        raw_df = dp.fix_breaks(raw_df)
        raw_df["日期"] = raw_df["日期"].dt.strftime("%Y-%m-%d")
        raw_df["清洗"] = "raw"
        dp.save_etf_data(code, raw_df, name=name, adjusted=is_adjusted)
        stats["raw_saved"] += 1
        stats["raw_list"].append(code)

    if is_adjusted:
        stats["adjusted"] += 1
    else:
        stats["not_adjusted"].append(code)
    return True


def fetch_all(fetch_list, target_date, name_map, stats):
    """按列表抓取（含限速与进度输出）"""
    if not fetch_list:
        print("无需抓取。")
        return
    print(f"开始抓取 {len(fetch_list)} 只（新增 {len(stats['to_fetch_new'])} + "
          f"更新 {len(stats['to_update'])}）...\n")

    bar, tty = _progress_bar(fetch_list)
    for i, code in enumerate(bar):
        if not tty:
            print(f"@@PROGRESS {i}/{len(fetch_list)} {code}", flush=True)
        ok = fetch_one(code, target_date, name_map, stats)
        if i < len(fetch_list) - 1:
            time.sleep(random.uniform(cfg.DELAY_MIN, cfg.DELAY_MAX))
        if not ok:
            continue
    if tty:
        bar.close()
    else:
        print(f"@@PROGRESS {len(fetch_list)}/{len(fetch_list)} 完成", flush=True)


# ==================== 4. 当日快照 ====================

def append_snapshot(target_date, stats):
    """目标日是今天但新浪日线还没出：用行情快照补当天一行（SINA_TODAY）"""
    if target_date != datetime.date.today():
        return
    try:
        from core import sina_today
        snap, snap_msg = sina_today.append_today(target_date)
        print("\n" + snap_msg)
        added = set(snap["added"])
        stats["too_old"] = [x for x in stats["too_old"] if x[0] not in added]
    except Exception as e:
        print(f"\n[快照补当天失败，已抓数据不受影响] {type(e).__name__}: {e}")
        _log.warning("快照补当天失败: %s", e, exc_info=True)


# ==================== 5. 汇总 ====================

def print_summary(plan, stats, deleted):
    print("\n========== 同步总结 ==========")
    print(f"保留已最新:      {plan['skip_count']} 只")
    if plan["safe_to_prune"]:
        print(f"删除(不在前{cfg.DYNAMIC_ETF_COUNT}): {deleted} 只")
    else:
        print(f"删除(不在前{cfg.DYNAMIC_ETF_COUNT}): 0 只（回退模式跳过 {len(plan['to_delete'])} 只）")
    print(f"新增:            {len(plan['to_fetch_new'])} 只")
    print(f"更新:            {len(plan['to_update'])} 只")
    print(f"抓取成功:        {stats['success']} 只")
    if stats["raw_saved"]:
        print(f"保存原始(raw):   {stats['raw_saved']} 只")
        print(f"  {', '.join(stats['raw_list'][:10])}")
    if stats["success"] > 0:
        print(f"复权成功: {stats['adjusted']} 只")
    if stats["too_old"]:
        print(f"\n⚠ 数据仍落后目标日期: {len(stats['too_old'])} 只")
        for code, last, gap in stats["too_old"][:10]:
            print(f"    {code} 最后 {last} 落后 {gap} 天")
        if len(stats["too_old"]) > 10:
            print(f"    （还有 {len(stats['too_old']) - 10} 只）")
    if stats["failed"]:
        print(f"\n抓取失败: {len(stats['failed'])} 只")
        more = " ..." if len(stats["failed"]) > 10 else ""
        print(f"  {', '.join(stats['failed'][:10])}{more}")
    print("=============================")
    print(f"\n本地库现在共 {len(get_local_codes())} 只")


def update_data():
    print_banner()

    # ===== 1. 动态获取前N =====
    print(f"正在获取当日成交额前{cfg.DYNAMIC_ETF_COUNT}...")
    target_list, list_source = dp.get_dynamic_etf_list(return_source=True)
    print(f"目标池: {len(target_list)} 只（来源: {list_source}）\n")

    # ===== 2. 扫描本地库 + 规划 =====
    local_codes = get_local_codes()
    print(f"本地库: {len(local_codes)} 只\n")
    plan = plan_sync(target_list, list_source, local_codes)
    print_plan(plan)

    # ===== 3. 删除 =====
    deleted = prune_local(plan, local_codes)

    # ===== 4. 名称与目标日 =====
    print("正在获取 ETF 名称...")
    name_map = dp.get_all_etf_names()
    td = plan["target_date"]
    print(f"目标日期: {td}（{WEEKDAYS[td.weekday()]}）\n")

    # ===== 5. 抓取 =====
    fetch_list = sorted(plan["to_fetch_new"]) + sorted(plan["to_update"])
    stats = {
        "success": 0, "raw_saved": 0, "adjusted": 0,
        "not_adjusted": [], "raw_list": [], "failed": [], "too_old": [],
        "to_fetch_new": plan["to_fetch_new"], "to_update": plan["to_update"],
    }
    fetch_all(fetch_list, td, name_map, stats)

    # ===== 6. 当日快照 =====
    append_snapshot(td, stats)

    # ===== 7. 汇总 =====
    print_summary(plan, stats, deleted)
    return {"ok": not stats["failed"], "failed": stats["failed"], "success": stats["success"],
            "raw_saved": stats["raw_saved"], "stale": len(stats["too_old"]), "deleted": deleted}


if __name__ == "__main__":
    update_data()
