#!/usr/bin/env bash
# 命令行入口：补行情 + 出选股信号（不推送）
# 注意：会联网抓新浪/东财，别在交易时段跑。
set -e
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$HERE/启动.sh" main_body/main.py "$@"
