#!/usr/bin/env python3
"""控制面板 - 清空今日 ETF 列表缓存"""
import os
import sys
import shutil
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from config import settings as cfg

if __name__ == "__main__":
    print(f"即将清空: {cfg.CACHE_DIR}")
    if os.path.exists(cfg.CACHE_DIR):
        shutil.rmtree(cfg.CACHE_DIR)
    os.makedirs(cfg.CACHE_DIR, exist_ok=True)
    print("已清空。")
    input("\n按回车键关闭...")
