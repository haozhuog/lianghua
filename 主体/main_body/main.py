"""
数据处理主入口 - 动态同步 + 增量更新

流程：
  1. 动态获取当天成交额前N
  2. 对比本地库：
     - 库里有 + 在前N → 检查数据是否最新，不最新就抓取
     - 库里没有 + 在前N → 抓取
     - 库里有 + 不在前N → 删除
"""
import os
import time
import random
import datetime
import pandas as pd
from tqdm import tqdm

from config import settings as cfg
from core import data_processor as dp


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


def get_target_date():
    today = datetime.date.today()
    yesterday = today - datetime.timedelta(days=1)
    if yesterday.weekday() == 5:
        target = yesterday - datetime.timedelta(days=1)
    elif yesterday.weekday() == 6:
        target = yesterday - datetime.timedelta(days=2)
    else:
        target = yesterday
    # 工作日 15:30 后收盘数据已出，目标日用今天（OVERRIDE_TODAY_1530）
    import datetime as _dt
    _n = _dt.datetime.now()
    if _n.weekday() < 5 and _n.time() >= _dt.time(15, 30) and str(today)[:10] == _n.date().isoformat():
        target = today
    return target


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


def update_data():
    print_banner()

    # ===== 1. 动态获取前N =====
    print(f"正在获取当日成交额前{cfg.DYNAMIC_ETF_COUNT}...")
    target_list, list_source = dp.get_dynamic_etf_list(return_source=True)
    target_set = set(target_list)
    print(f"目标池: {len(target_list)} 只（来源: {list_source}）\n")

    # ===== 2. 扫描本地库 =====
    local_codes = get_local_codes()
    local_set = set(local_codes.keys())
    print(f"本地库: {len(local_codes)} 只\n")

    # ===== 3. 三类 =====
    to_keep = local_set & target_set
    to_fetch_new = target_set - local_set
    to_delete = local_set - target_set

    # ===== 4. 检查保留的是否需要更新 =====
    target_date = get_target_date()
    to_update = []
    skip_count = 0
    for code in to_keep:
        local_last = dp.get_local_latest_date(code)
        if local_last is not None:
            try:
                local_date = datetime.datetime.strptime(str(local_last), "%Y%m%d").date()
                if local_date < target_date:
                    to_update.append(code)
                else:
                    skip_count += 1
            except Exception:
                to_update.append(code)
        else:
            to_update.append(code)

    print(f"同步计划:")
    print(f"  保留已最新: {skip_count} 只")
    print(f"  保留需更新: {len(to_update)} 只")
    print(f"  新增(需抓取): {len(to_fetch_new)} 只")
    # 回退到配置列表只说明接口抖动，不代表排名真的变了：这种情况一律不删
    safe_to_prune = list_source != "fallback"
    if safe_to_prune:
        print(f"  删除(不在前{cfg.DYNAMIC_ETF_COUNT}): {len(to_delete)} 只")
    else:
        print(f"  删除: 0 只（目标池来自配置列表回退，跳过删除 {len(to_delete)} 只）")
    print()

    # ===== 5. 删除 =====
    if to_delete and safe_to_prune:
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
                except Exception:
                    pass
            if removed_any:
                deleted += 1
        print(f"✅ 已删除 {deleted} 只\n")
    elif to_delete:
        print(f"⚠️ 已跳过删除 {len(to_delete)} 只：目标池是配置列表回退，不代表真实排名\n")

    # ===== 6. 名称映射 =====
    print("正在获取 ETF 名称...")
    name_map = dp.get_all_etf_names()

    print(f"目标日期: {target_date}（{['周一','周二','周三','周四','周五','周六','周日'][target_date.weekday()]}）\n")

    # ===== 7. 抓取（新增 + 需更新）=====
    fetch_list = sorted(to_fetch_new) + sorted(to_update)
    if not fetch_list:
        print("无需抓取。")
    else:
        print(f"开始抓取 {len(fetch_list)} 只（新增 {len(to_fetch_new)} + 更新 {len(to_update)}）...\n")

    success = 0
    raw_saved = 0
    adjusted = 0
    not_adjusted = []
    raw_list = []
    failed = []
    too_old = []

    if fetch_list:
        import sys as _sys  # PANEL_PROGRESS：终端里用 tqdm，面板里输出 @@PROGRESS 行
        _tty = bool(getattr(_sys.stderr, "isatty", lambda: False)())
        pbar = tqdm(fetch_list, desc="抓取", ncols=100, unit="只", disable=not _tty)
        for i, code in enumerate(pbar):
            if not _tty:
                print(f"@@PROGRESS {i}/{len(fetch_list)} {code}", flush=True)
            df, is_adjusted = dp.fetch_with_retry(code)
            if df is None:
                failed.append(code)
                if i < len(fetch_list) - 1:
                    time.sleep(random.uniform(cfg.DELAY_MIN, cfg.DELAY_MAX))
                continue

            try:
                df["日期"] = pd.to_datetime(df["日期"].astype(str).str[:10], errors="coerce")
                last_date = df["日期"].dropna().max()
                if pd.notna(last_date):
                    gap = (target_date - last_date.date()).days
                    if gap > 0:
                        too_old.append((code, str(last_date.date()), gap))
            except Exception:
                pass

            name = name_map.get(code, code)
            cleaned = dp.clean_data(df)

            if cleaned is not None:
                cleaned["清洗"] = "ok"
                dp.save_etf_data(code, cleaned, name=name, adjusted=is_adjusted)
                success += 1
            else:
                raw_df = df.copy()
                raw_df["日期"] = pd.to_datetime(raw_df["日期"].astype(str).str[:10], errors="coerce")
                raw_df = raw_df.dropna(subset=["日期"]).sort_values("日期").reset_index(drop=True)
                raw_df = dp.fix_breaks(raw_df)
                raw_df["日期"] = raw_df["日期"].dt.strftime("%Y-%m-%d")
                raw_df["清洗"] = "raw"
                dp.save_etf_data(code, raw_df, name=name, adjusted=is_adjusted)
                raw_saved += 1
                raw_list.append(code)

            if is_adjusted:
                adjusted += 1
            else:
                not_adjusted.append(code)

            if i < len(fetch_list) - 1:
                time.sleep(random.uniform(cfg.DELAY_MIN, cfg.DELAY_MAX))
        pbar.close()
        if not _tty:
            print(f"@@PROGRESS {len(fetch_list)}/{len(fetch_list)} 完成", flush=True)

    # ===== 7.5 目标日是今天但新浪日线还没出：用新浪行情快照补当天一行（SINA_TODAY）=====
    if target_date == datetime.date.today():
        try:
            from core import sina_today
            snap, snap_msg = sina_today.append_today(target_date)
            print("\n" + snap_msg)
            added = set(snap["added"])
            too_old = [x for x in too_old if x[0] not in added]
        except Exception as e:
            print(f"\n[快照补当天失败，已抓数据不受影响] {type(e).__name__}: {e}")

    # ===== 8. 总结 =====
    print("\n========== 同步总结 ==========")
    print(f"保留已最新:      {skip_count} 只")
    print(f"删除(不在前{cfg.DYNAMIC_ETF_COUNT}): {len(to_delete)} 只")
    print(f"新增:            {len(to_fetch_new)} 只")
    print(f"更新:            {len(to_update)} 只")
    print(f"抓取成功:        {success} 只")
    if raw_saved:
        print(f"保存原始(raw):   {raw_saved} 只")
        print(f"  {', '.join(raw_list[:10])}")
    if success > 0:
        print(f"复权成功: {adjusted} 只")
    if too_old:
        print(f"\n⚠ 数据仍落后目标日期: {len(too_old)} 只")
        for code, last, gap in too_old[:10]:
            print(f"    {code} 最后 {last} 落后 {gap} 天")
        if len(too_old) > 10:
            print(f"    （还有 {len(too_old)-10} 只）")
    if failed:
        print(f"\n抓取失败: {len(failed)} 只")
        print(f"  {', '.join(failed[:10])}{' ...' if len(failed) > 10 else ''}")
    print("=============================")
    print(f"\n本地库现在共 {len(get_local_codes())} 只")
    return {"ok": not failed, "failed": failed, "success": success,
            "raw_saved": raw_saved, "stale": len(too_old)}


if __name__ == "__main__":
    update_data()
