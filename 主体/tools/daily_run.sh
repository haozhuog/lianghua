#!/usr/bin/env bash
# ***** 已失效（2026-11-30 项目迁至 Windows 外置硬盘，仅留档，不要运行）*****
# 本脚本依赖 venv/ 与 extralibs/，这两个目录在本项目已不存在。
# Windows 下请用同目录的 启动.bat / 启动-*.bat（见 AI/目录与入口约定.md 第三节）。
# 收盘后自动跑批（P0-3）
#
# 做三件事：
#   1) 补当天行情（main.py，联网）
#   2) 跑策略2 出信号 + 推送 + 写前向记录
#   3) 回填前向记录收益 + 跑持仓离场判定
#
# 失败处理：任一步失败都会推一条微信告警（用 secret.json 里的 token），
#          并把完整日志留在 data/cache/daily_run_YYYYMMDD.log
#
# 手动跑：./tools/daily_run.sh
# 定时：Linux 下用 crontab 调本脚本（原先的 tools/daily_run.cron 已不存在；
#       Windows 下请用「任务计划程序」调用 零散文件/启动.bat main_body/main.py 等，见 AI/目录与入口约定.md）

set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$HERE" || exit 1

DAY="$(date '+%Y%m%d')"
LOG="data/cache/daily_run_${DAY}.log"
PY="$HERE/venv/bin/python"   # 已失效：venv/ 不存在，见文件头

mkdir -p data/cache
: > "$LOG"

log() { echo "[$(date '+%H:%M:%S')] $*" | tee -a "$LOG"; }

# 推微信告警（直接调 notifier，避免脚本里再拼 HTTP）
alert() {
    local title="$1"
    local body="$2"
    "$PY" - "$title" "$body" <<'PYEOF' >> "$LOG" 2>&1
import sys, os
sys.path.insert(0, os.path.join(os.getcwd(), "main_body"))
try:
    from core import notifier
    ok, msg = notifier.send_pushplus_html(sys.argv[2], title=sys.argv[1])
    print("告警推送: %s %s" % ("成功" if ok else "失败", msg))
except Exception as e:
    print("告警推送异常: %s" % e)
PYEOF
}

log "===== 收盘跑批开始 ====="

# ---------- 1) 补行情 ----------
log "[1/3] 补当天行情"
if ! "$PY" main_body/main.py >> "$LOG" 2>&1; then
    log "!! 补行情失败"
    alert "量化跑批失败：补行情" "main.py 执行失败，详见 data/cache/daily_run_${DAY}.log"
    exit 1
fi
LAG="$("$PY" - <<'PYEOF'
import glob, os, collections
c = collections.Counter()
for f in glob.glob("data/ETF/*.csv"):
    try:
        with open(f, encoding="utf-8") as fh:
            lines = fh.read().strip().splitlines()
        if len(lines) >= 2:
            c[lines[-1].split(",")[0]] += 1
    except Exception:
        pass
if c:
    top = max(c.items(), key=lambda kv: kv[1])
    print("%s %d" % top)
PYEOF
)"
log "  数据末行分布最大项: $LAG"

# ---------- 2) 策略2 ----------
log "[2/3] 跑策略2（出信号 + 推送 + 前向记录）"
if ! "$PY" - >> "$LOG" 2>&1 <<'PYEOF'
import sys, os
sys.path.insert(0, os.path.join(os.getcwd(), "main_body"))
from core import data_processor as dp, strategy2, pool_manager, report, forward_log as fl
from core import signal_history as sh

data = dp.load_all_clean()
print("加载 %d 只" % len(data))
results, ms, msc = strategy2.analyze_all(data)
print("市场情绪 %.0f  市场评分 %.0f  通过五门 %d 只" % (ms, msc, len(results)))
if not results:
    print("今日无出票（空仓是常态，不是故障）")
    fl.fill()
    raise SystemExit(0)

results = pool_manager.dedup_similar(results, report.get_etf_name)
wr, rr = pool_manager.split_pools(results, "策略2", 5, 3, 6, strategy2.EXCLUDE_CODES)
sh.record_today("策略2", [r["code"] for r in wr] + [r["code"] for r in rr])
watch = [report.enrich(r, data, True) for r in wr]
rec = [report.enrich(r, data, False) for r in rr]
report.print_pools("策略2", watch, rec)
n, msg = fl.record(wr, rr, data)
print("前向记录: " + msg)
report.save_push_cache("策略2 均线反转", watch, rec, ms, msc, data)
ok, msg = report.push("策略2 均线反转", watch, rec, ms, msc)
print("推送: %s %s" % ("成功" if ok else "失败", msg))
if not ok:
    raise SystemExit(2)
PYEOF
then
    log "!! 策略2 或推送失败"
    alert "量化跑批失败：策略2/推送" "详见 data/cache/daily_run_${DAY}.log"
    exit 1
fi

# ---------- 3) 回填 + 持仓 ----------
log "[3/3] 回填前向收益 + 持仓离场判定"
"$PY" - >> "$LOG" 2>&1 <<'PYEOF'
import sys, os
sys.path.insert(0, os.path.join(os.getcwd(), "main_body"))
from core import forward_log as fl
from core import holdings as hd

total, changed = fl.fill()
print("前向回填: %d 条信号，更新 %d 项" % (total, changed))
print()
print(fl.format_stats())
print()
print("持仓离场判定")
print("=" * 56)
print(hd.format_all())
PYEOF

# 有紧急离场信号时单独推一条
URGENT="$("$PY" - <<'PYEOF'
import sys, os
sys.path.insert(0, os.path.join(os.getcwd(), "main_body"))
from core import holdings as hd
rs = hd.check_all()
u = [r for r in rs if r.get("level", 0) >= 3]
if u:
    lines = []
    for r in u:
        lines.append("%s %s  %s" % (r["code"], r["name"], r["verdict"]))
    print("<br>".join(lines))
PYEOF
)"
if [ -n "$URGENT" ]; then
    log "  发现需要处理的持仓，单独告警"
    alert "持仓离场提醒" "$URGENT"
fi

log "===== 收盘跑批完成 ====="
exit 0
