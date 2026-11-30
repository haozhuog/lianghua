#!/usr/bin/env bash
# 启动主面板（Tkinter，需要图形桌面）
set -e
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ]; then
  echo "错误：没有图形环境（DISPLAY 为空），Tkinter 面板起不来。" >&2
  echo "请在桌面会话里运行，或先用命令行入口：./启动-命令行.sh" >&2
  exit 1
fi
exec "$HERE/启动.sh" "操控面板/分析面板.py" "$@"
