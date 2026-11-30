#!/usr/bin/env python3
"""抓取数据 - 调用 main_body/main.py"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "main_body"))

from main import update_data

if __name__ == "__main__":
    update_data()
    input("\n按回车键关闭...")
