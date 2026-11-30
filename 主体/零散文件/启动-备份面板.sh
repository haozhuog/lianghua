#!/usr/bin/env bash
# 启动备份/回档面板
set -e
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ]; then
  echo "错误：没有图形环境（DISPLAY 为空）。" >&2
  exit 1
fi
exec "$HERE/启动.sh" "操控面板/备份面板.py" "$@"
