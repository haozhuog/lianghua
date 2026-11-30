#!/usr/bin/env bash
# py_envs 统一启动器（Linux Mint 22.3 / Ubuntu 24.04 系）
# 用法: ./启动.sh <脚本.py> [参数...]
#   ./启动.sh 操控面板/分析面板.py
#   ./启动.sh main_body/main.py
#
# 它做两件事：
#  1) 用项目自带的 venv（Python 3.12 + pandas 3.0.5 等）而不是系统 python
#  2) 把 extralibs/ 里本地解包的 tkinter/Tcl/Tk/BLT 挂上（免 root 安装）

set -e
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
EXTRA="$HERE/extralibs/root"

export PYTHONPATH="$HERE/extralibs/pylib${PYTHONPATH:+:$PYTHONPATH}"
export LD_LIBRARY_PATH="$EXTRA/usr/lib/x86_64-linux-gnu:$EXTRA/usr/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export TCL_LIBRARY="$EXTRA/usr/share/tcltk/tcl8.6"
export TK_LIBRARY="$EXTRA/usr/share/tcltk/tk8.6"

# matplotlib 缓存目录（家目录只读时需要；这里固定放到项目内，最稳）
export MPLCONFIGDIR="${MPLCONFIGDIR:-$HERE/data/cache/mpl}"
mkdir -p "$MPLCONFIGDIR" 2>/dev/null || true

cd "$HERE"
exec "$HERE/venv/bin/python" "$@"
