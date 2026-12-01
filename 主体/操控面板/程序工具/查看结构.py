#!/usr/bin/env python3
"""查看项目结构（树状图）"""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 要忽略的目录
IGNORE_DIRS = {"venv", "__pycache__", ".git", ".idea"}


def show_tree(path, prefix="", max_depth=4, depth=0):
    if depth > max_depth:
        return
    try:
        items = sorted(os.listdir(path))
    except Exception:
        return

    # 过滤
    items = [i for i in items if i not in IGNORE_DIRS and not i.endswith(".pyc")]

    for i, item in enumerate(items):
        full = os.path.join(path, item)
        is_last = (i == len(items) - 1)
        connector = "└── " if is_last else "├── "

        if os.path.isdir(full):
            print(f"{prefix}{connector}{item}/")
            extension = "    " if is_last else "│   "
            show_tree(full, prefix + extension, max_depth, depth + 1)
        else:
            size = os.path.getsize(full)
            print(f"{prefix}{connector}{item}  ({size} 字节)")


if __name__ == "__main__":
    print(f"\n项目根目录: {ROOT}\n")
    print(f"{os.path.basename(ROOT)}/")
    show_tree(ROOT)
    print()
    input("按回车键关闭...")
