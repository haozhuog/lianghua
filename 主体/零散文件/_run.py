"""统一启动器（Windows）· 中文路径解析在这里完成。

为什么要有这一层：
    批处理（.bat）会被 cmd 按当前代码页解析，中文路径在不同机器/代码页下
    可能被读成乱码，导致「文件不存在」。Python 源码则固定按 UTF-8 解析，
    与本机代码页无关。所以：
        .bat    只负责纯 ASCII 的动作：找到便携 Python
        _run.py 负责一切含中文的路径解析

布局（本文件在 <板>/主体/零散文件/_run.py）：
    <板>/
    ├── 主体/            项目代码 + 数据 + git 仓库
    ├── VSCode启动/      便携 Python / VSCode / Git
    ├── AI/              给 AI 的文档
    └── 打开VSCode.bat

用法：
    启动.bat analysis           分析面板
    启动.bat backup             备份/回档面板
    启动.bat main               命令行跑批
    启动.bat tools\\smoke_test.py [参数...]   任意脚本（相对 主体/）

目录定位规则（不写死任何文件夹名）：
    项目根 = 含 main_body\\main.py 且含 data 的目录
"""

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))       # <板>/主体/零散文件
BODY = os.path.dirname(HERE)                            # <板>/主体
BOARD = os.path.dirname(BODY)                           # <板>

ALIASES = {
    "analysis": os.path.join("操控面板", "分析面板.py"),
    "backup": os.path.join("操控面板", "备份面板.py"),
    "main": os.path.join("main_body", "main.py"),
}


def find_project_root():
    """在 <板> 下递归找项目本体：含 main_body/main.py 且含 data/。"""
    hits = []
    for dirpath, dirnames, filenames in os.walk(BOARD):
        # 跳过明显的噪音目录，别在备份/依赖里乱翻
        dirnames[:] = [
            d for d in dirnames if d not in (".git", "__pycache__", "runtime", "node_modules")
        ]
        if "main.py" in filenames:
            if os.path.basename(dirpath) == "main_body" and os.path.isdir(
                os.path.join(os.path.dirname(dirpath), "data")
            ):
                hits.append(os.path.dirname(dirpath))
        # 别陷得太深
        if dirpath.count(os.sep) - BOARD.count(os.sep) > 4:
            dirnames[:] = []

    if not hits:
        raise SystemExit(
            f"[ERROR] 找不到项目本体（需要 main_body/main.py 且含 data/）\n"
            f"        搜索位置: {BOARD}"
        )
    hits.sort(key=len)
    if len(hits) > 1:
        print("[WARN] 发现多个疑似项目目录，使用最外层的:", file=sys.stderr)
        for h in hits:
            print("       ", h, file=sys.stderr)
    return hits[0]


def main():
    if len(sys.argv) < 2:
        raise SystemExit("[ERROR] 缺少目标。用 analysis | backup | main | <脚本.py>")

    target = sys.argv[1]
    rest = sys.argv[2:]

    project = find_project_root()
    script = ALIASES.get(target, target)
    script_path = script if os.path.isabs(script) else os.path.join(project, script)

    if not os.path.isfile(script_path):
        raise SystemExit(f"[ERROR] 目标脚本不存在: {script_path}")

    env = dict(os.environ)
    env["PYTHONPATH"] = project + os.pathsep + os.path.join(project, "main_body")
    cache = os.path.join(project, "data", "cache", "mpl")
    os.makedirs(cache, exist_ok=True)
    env["MPLCONFIGDIR"] = cache

    return subprocess.call([sys.executable, script_path, *rest], cwd=project, env=env)


if __name__ == "__main__":
    sys.exit(main())
