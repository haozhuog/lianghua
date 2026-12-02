"""针对 React 19 前端审查 9 项问题的回归测试。"""

import json
import os
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[1]
WEB_SRC = ROOT / "web" / "src"


def test_holdings_buy_plan_shares_step_and_null_pnl():
    holdings = (WEB_SRC / "pages" / "holdings.jsx").read_text(encoding="utf-8")

    # 1. 买入表单允许非 100 整数倍的 >=100 份额（如 150 股）
    assert 'step="100"' not in holdings
    assert 'step="1"' in holdings

    # 2. 清空 stop/target 时删除旧 plan 对应键，且 null pnl_pct 渲染 muted 而不是绿色下跌
    assert "delete nextPlan.stop" in holdings
    assert "delete nextPlan.target" in holdings
    assert "function pnlTone" in holdings
    assert "r.pnl_pct >= 0 ? 'up' : 'down'" not in holdings
    assert "c.pnl_amount != null" in holdings

    # 3. 刷新按钮在 refreshing 时也禁用并旋转
    assert "disabled={loading || refreshing}" in holdings

    node = subprocess.run(["which", "node"], capture_output=True, text=True)
    if node.returncode == 0:
        js_check = """
const assert = require('assert');

function buildPlan(buyPlan, stopInput, targetInput) {
  const stopRaw = String(stopInput ?? '').trim();
  const targetRaw = String(targetInput ?? '').trim();
  const stopNum = stopRaw !== '' ? Number(stopRaw) : null;
  const targetNum = targetRaw !== '' ? Number(targetRaw) : null;
  const nextPlan = buyPlan ? { ...buyPlan } : {};
  if (stopNum != null) nextPlan.stop = stopNum;
  else delete nextPlan.stop;
  if (targetNum != null) nextPlan.target = targetNum;
  else delete nextPlan.target;
  for (const k of Object.keys(nextPlan)) {
    if (nextPlan[k] === undefined || nextPlan[k] === null) delete nextPlan[k];
  }
  return Object.keys(nextPlan).length ? nextPlan : undefined;
}

function pnlTone(v) {
  if (v == null) return 'text-muted-foreground';
  return v >= 0 ? 'up' : 'down';
}

const carried = { stop: 1.05, target: 1.25, score: 82 };
assert.deepStrictEqual(buildPlan(carried, '', ''), { score: 82 });
assert.deepStrictEqual(buildPlan(carried, '', '1.30'), { score: 82, target: 1.3 });
assert.strictEqual(buildPlan({ stop: 1.05 }, '', ''), undefined);
assert.strictEqual(pnlTone(null), 'text-muted-foreground');
assert.strictEqual(pnlTone(undefined), 'text-muted-foreground');
assert.strictEqual(pnlTone(0), 'up');
assert.strictEqual(pnlTone(-0.01), 'down');
"""
        r = subprocess.run(["node", "-e", js_check], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr


def test_watch_add_watch_merge_responsive_grid_and_timestamp():
    watch = (WEB_SRC / "pages" / "watch.jsx").read_text(encoding="utf-8")
    store = (WEB_SRC / "store.js").read_text(encoding="utf-8")

    # addWatch 场景 replaceCodes=false，异步 loadPlans 不覆盖已有 buyPrice/eff_stop
    assert "replaceCodes ? { ...prev, ...lv } : { ...lv, ...prev }" in watch
    # 窄屏响应式网格
    assert "minmax(min(100%,430px),1fr)" in watch
    # store 记录最近真实 watch 推送时间
    assert "watchUpdatedAt" in store and "watchUpdatedAt || Date.now() / 1000" in watch


def test_settings_persisted_theme_and_token_clear_behavior(home):
    from server import services

    # 主题默认值与 app_paths.DEFAULTS 一致为 light
    assert services.get_settings()["theme"] == "light"

    settings = (WEB_SRC / "pages" / "settings.jsx").read_text(encoding="utf-8")
    app = (WEB_SRC / "App.jsx").read_text(encoding="utf-8")
    assert "persistedTheme" in settings and "setPersistedTheme" in app
    assert "confirm({" in settings
    assert "setInfo((prev) =>" in settings


def test_charts_xss_escape_unused_cleanup_and_lazy_routes():
    charts = (WEB_SRC / "components" / "charts.jsx").read_text(encoding="utf-8")
    kline_dialog = (WEB_SRC / "components" / "kline-dialog.jsx").read_text(encoding="utf-8")
    backup = (WEB_SRC / "pages" / "backup.jsx").read_text(encoding="utf-8")
    app = (WEB_SRC / "App.jsx").read_text(encoding="utf-8")
    pkg = json.loads((ROOT / "web" / "package.json").read_text(encoding="utf-8"))

    # K 线 tooltip HTML 转义且移除未使用 Gauge
    assert "escHtml" in charts and "GaugeChart" not in charts and "export function Gauge" not in charts
    # 切码清空旧图
    assert "prevCodeRef" in kline_dialog and "setKline(null)" in kline_dialog
    # 备份页回档/删除运行中禁用
    assert backup.count("disabled={running}") >= 4
    # shadcn 位于 devDependencies
    assert "shadcn" not in pkg["dependencies"] and "shadcn" in pkg["devDependencies"]
    # 路由懒加载且移除未使用 ui 文件及空目录
    assert "lazy(() => import(" in app and "<Suspense" in app
    assert not (WEB_SRC / "components" / "charts").exists()
    for unused in (
        "alert-dialog.jsx",
        "calendar.jsx",
        "card.jsx",
        "field.jsx",
        "popover.jsx",
        "progress.jsx",
        "scroll-area.jsx",
        "select.jsx",
        "separator.jsx",
        "switch.jsx",
        "tooltip.jsx",
    ):
        assert not (WEB_SRC / "components" / "ui" / unused).exists()

    # 构建产物已完成代码分割，存在独立路由与 charts chunk
    dist_assets = ROOT / "web" / "dist" / "assets"
    js_files = [f for f in os.listdir(dist_assets) if f.endswith(".js")]
    assert any(f.startswith("charts-") for f in js_files)
    assert any(f.startswith("strategy-") for f in js_files)
    assert any(f.startswith("holdings-") for f in js_files)
    index_chunks = [f for f in js_files if f.startswith("index-")]
    assert len(index_chunks) == 1
    assert (dist_assets / index_chunks[0]).stat().st_size < 700_000
