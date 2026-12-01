#!/usr/bin/env python3
"""控制面板 - 清空所有本地数据"""
import os
import sys
import shutil
_PROJ_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _p in (os.path.join(_PROJ_ROOT, "main_body"), _PROJ_ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from config import settings as cfg

if __name__ == "__main__":
    print(f"即将清空: {cfg.ETF_DATA_DIR}")
    confirm = input("确认清空所有数据？(yes/no): ").strip().lower()
    if confirm == "yes":
        if os.path.exists(cfg.ETF_DATA_DIR):
            shutil.rmtree(cfg.ETF_DATA_DIR)
        os.makedirs(cfg.ETF_DATA_DIR, exist_ok=True)
        print("已清空。")
    else:
        print("已取消。")
    input("\n按回车键关闭...")
