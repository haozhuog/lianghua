#!/usr/bin/env python3
"""控制面板 - 清空缓存（保留台账与历史）"""
import os
import sys
import shutil
_PROJ_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _p in (os.path.join(_PROJ_ROOT, "main_body"), _PROJ_ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from config import settings as cfg

# 真实台账/历史与端口/互斥锁不是缓存，清缓存绝不能碰
KEEP_FILES = {"ui_state.json", "forward_records.json", "watch_state.json",
              "watch_alert.log", "server.port", ".job.lock"}


def _clear_cache(cache_dir):
    removed = 0
    for f in os.listdir(cache_dir):
        if f in KEEP_FILES or f.startswith("history_"):
            continue
        p = os.path.join(cache_dir, f)
        try:
            if os.path.isfile(p):
                os.remove(p)
                removed += 1
            elif os.path.isdir(p):
                shutil.rmtree(p)
                removed += 1
        except Exception as e:
            print(f"  跳过 {f}: {e}")
    return removed


if __name__ == "__main__":
    print(f"即将清空: {cfg.CACHE_DIR}")
    print("会删除：行情列表缓存、前复权缓存、推送快照、分时缓存")
    print("不会删除：前向验证台账、观察池历史、跟踪状态、界面状态")
    if input("确认清空？输入 yes 继续: ").strip().lower() != "yes":
        print("已取消。")
        input("\n按回车键关闭...")
        raise SystemExit(0)
    os.makedirs(cfg.CACHE_DIR, exist_ok=True)
    n = _clear_cache(cfg.CACHE_DIR)
    print(f"已清空（删除 {n} 项）。")
    input("\n按回车键关闭...")
