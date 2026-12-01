"""
Smoke test（P1-3）

为什么需要：项目零测试，改代码全靠人眼。这个脚本只做「改完能跑、关键口径没跑偏」的
最低限度检查，不追求覆盖率，**跑一遍 10 秒内**。

用法
    启动.bat tools/smoke_test.py
    启动.bat tools/smoke_test.py -v     # 显示每项细节

检查项
  A. 全项目能编译
  B. 关键模块能导入（含 tkinter 环境）
  C. 策略2 门控口径（用构造数据）
  D. make_plan 边界（止损夹取 3~6%、目标不超 +8%、赔率>0）
  E. 复权口径（加法：收盘 − 原始收盘 = 累计分红，单调不减）
  F. 持仓离场判定（四种情形各一）
  G. 前向记录（record/fill/stats 不报错）
  H. 相似词表（无重复、无英文）
  I. token 不落明文在 settings
"""
import glob
import io
import os
import py_compile
import sys
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "main_body"))
os.chdir(ROOT)

VERBOSE = "-v" in sys.argv
PASS, FAIL, SKIP = [], [], []


def ok(name, detail=""):
    PASS.append(name)
    print("  [OK]   %s%s" % (name, ("  " + detail) if (VERBOSE and detail) else ""))


def bad(name, err):
    # E-65：异常对象 str() 常为空（如 StopIteration），必须带上类型与 repr，否则失败项只显示空白
    text = "%s: %r" % (type(err).__name__, err) if isinstance(err, BaseException) else str(err)
    FAIL.append((name, text))
    print("  [FAIL] %s\n         %s" % (name, text[:300]))


def skip(name, why):
    SKIP.append(name)
    print("  [SKIP] %s  (%s)" % (name, why))


def section(t):
    print("\n== %s ==" % t)


class _Skip(Exception):
    """环境不满足（缺数据目录等）：记为 SKIP 而不是 FAIL"""


# ---------- A. 编译 ----------
section("A. 全项目编译")
files = []
for pat in ("main_body/**/*.py", "操控面板/**/*.py", "tools/**/*.py"):
    files.extend(glob.glob(pat, recursive=True))
files = [f for f in files if "__pycache__" not in f]
import tempfile
errs = []
tmpdir = tempfile.mkdtemp(prefix="smoke_pyc_")
for f in files:
    try:
        out = os.path.join(tmpdir, os.path.basename(f) + "c")
        py_compile.compile(f, doraise=True, cfile=out)
    except Exception as e:
        errs.append("%s: %s" % (f, e))
if errs:
    bad("编译 %d 个文件" % len(files), "\n".join(errs[:5]))
else:
    ok("编译 %d 个文件" % len(files))

# ---------- B. 导入 ----------
section("B. 关键模块导入")
MODS = ["config.settings", "core.strategy2", "core.data_processor", "core.report",
        "core.pool_manager", "core.signal_history", "core.watcher",
        "core.forward_log", "core.holdings", "core.notifier", "core.sina_today"]
for m in MODS:
    try:
        __import__(m)
        ok("import " + m)
    except Exception as e:
        bad("import " + m, e)

try:
    import tkinter  # noqa: F401
    ok("import tkinter")
except Exception as e:
    skip("import tkinter", "无图形环境: %s" % str(e)[:60])

# ---------- C. 策略2 六门 ----------
section("C. 策略2 六门判定")
try:
    from core import strategy2 as s2
    assert len(s2.GATE_NAMES) == 6, "门控数量应为 6（2026-12 增加「赔率够」），实际 %d" % len(s2.GATE_NAMES)
    ok("GATE_NAMES 为 6 门", str(s2.GATE_NAMES))
    # E-50：没有空间的计划必须被拒（目标 +0.5% < MIN_TARGET_PCT；+2% 低赔率也需受 MIN_ODDS 约束）
    assert s2.make_plan(1.0, 0.02, 1.005, 3000) is None, "目标过近的计划未拒绝"
    p_low_odds = s2.make_plan(1.0, 0.06, 1.02, 3000)
    assert p_low_odds is not None and not p_low_odds["ok_odds"], "低赔率门槛未识别"
    p_far = s2.make_plan(1.0, 0.03, 1.10, 3000)
    assert p_far and p_far["odds"] >= s2.MIN_ODDS and p_far["ok_odds"], "赔率门槛未生效"
    # 参数夹取范围
    assert 0 < s2.STOP_MIN_PCT < s2.STOP_MAX_PCT <= 10, "止损夹取区间异常"
    ok("止损夹取 %s%%~%s%%" % (s2.STOP_MIN_PCT, s2.STOP_MAX_PCT))
    assert s2.TARGET_MAX_PCT <= 20, "目标封顶异常"
    ok("目标封顶 %s%%" % s2.TARGET_MAX_PCT)
    assert s2.TIME_STOP_DAYS > 0
    ok("时间止损 %d 交易日" % s2.TIME_STOP_DAYS)
except Exception as e:
    bad("策略2 参数", e)

# ---------- D. make_plan 边界 ----------
section("D. make_plan 边界")
try:
    from core import strategy2 as s2
    cases = [
        ("低波动", 1.000, 0.005, 1.050),   # ATR 0.5% → 止损应被 3% 地板接管
        ("中波动", 1.000, 0.030, 1.050),   # ATR 3% → 止损约 3%
        ("高波动", 1.000, 0.100, 1.050),   # ATR 10% → 止损被 6% 封顶
    ]
    for name, price, atr, ma20 in cases:
        p = s2.make_plan(price, atr, ma20, 3000)
        if p is None:
            skip("make_plan %s" % name, "目标空间 < %.1f%% 或无 MA20 空间，按新门槛拒绝" % s2.MIN_TARGET_PCT)
            continue
        if p.get("shares", 0) < 100:
            skip("make_plan %s" % name, "资金不足 1 手")
            continue
        stop_pct = p["stop_pct"]
        assert s2.STOP_MIN_PCT - 0.01 <= stop_pct <= s2.STOP_MAX_PCT + 0.01, \
            "%s 止损 %.2f%% 超出夹取区间" % (name, stop_pct)
        assert p["target"] > price, "%s 目标未高于买入价" % name
        assert p["target_pct"] <= s2.TARGET_MAX_PCT + 0.01, \
            "%s 目标涨幅 %.2f%% 超过封顶" % (name, p["target_pct"])
        assert p["odds"] > 0, "%s 赔率非正" % name
        assert p["stop"] < price < p["target"], "%s 价位顺序错乱" % name
        ok("make_plan %s 止损%.2f%% 目标+%.2f%% 赔率%.2f" % (
            name, stop_pct, p["target_pct"], p["odds"]))
except Exception as e:
    bad("make_plan 边界", e)

# ---------- E. 复权口径 ----------
section("E. 复权口径（加法后复权）")
try:
    from core import data_processor as dp
    data = dp.load_all_clean()
    ok("加载本地 %d 只" % len(data))
    if not data:
        skip("offset 单调性", "无本地数据（先跑一次 main）")
        checked = 0
    viol = []
    for code, df in list(data.items())[:60]:
        if "原始收盘" not in df.columns:
            continue
        sub = df[["收盘", "原始收盘"]].dropna()
        if len(sub) < 100:
            continue
        off = (sub["收盘"] - sub["原始收盘"])
        # 加法口径：offset 应单调不减（分红只增不减）
        diff = off.diff().dropna()
        neg = int((diff < -1e-6).sum())
        checked += 1
        if neg > 3:   # 允许极少数异常点
            viol.append("%s: %d 处 offset 回退" % (code, neg))
    if viol:
        bad("offset 单调性（查 %d 只）" % checked, "\n".join(viol[:5]))
    else:
        ok("offset 单调性（查 %d 只，无系统性回退）" % checked)
except Exception as e:
    bad("复权口径", e)

# ---------- F. 持仓离场判定 ----------
section("F. 持仓离场判定")
try:
    from core import holdings as hd
    from core import data_processor as dp
    import pandas as pd
    data = dp.load_all_clean()
    if not data:
        # E-65：没有本地数据时这里是 StopIteration（空消息），应显式 SKIP 而不是 FAIL
        raise _Skip("无本地数据（先跑一次 main 抓数据）")
    code = "560860" if "560860" in data else next(iter(data))
    df = data[code]
    dates = [str(x)[:10] for x in df["日期"]]

    # 用临时台账，绝不碰真实持仓文件（旧版会先删再恢复，进程被杀就丢台账）
    import tempfile
    _tmp = tempfile.mkdtemp(prefix="smoke_holdings_")
    hd.FILE = os.path.join(_tmp, "holdings.json")
    hd.CLOSED = os.path.join(_tmp, "closed.json")

    def _raw_px(df, i):
        """取裸价收盘（与 buy_price / plan 同口径）"""
        if "原始收盘" in df.columns:
            v = pd.to_numeric(df["原始收盘"], errors="coerce").iloc[i]
            if pd.notna(v) and v > 0:
                return float(v)
        return float(df["收盘"].iloc[i])

    try:
        # 情形1：刚买入
        i = len(dates) - 3
        px = _raw_px(df, i)
        sh = int(3000 // (px * 100)) * 100
        hd.buy(code, px, sh, dates[i], "smoke-持有中")
        r = hd.check_one(code, hd.load_holdings()[code], data)
        assert "error" not in r, r.get("error")
        assert r["stop"] < px < r["target"], "止损/目标顺序错乱"
        assert r["hold_days"] >= 0
        ok("情形1 持有中 止损%.3f 目标%.3f" % (r["stop"], r["target"]))

        # 情形2：买入价虚高 → 必止损
        hd.sell(code, None, dates[i], "smoke")
        px2 = _raw_px(df, i) * 1.10
        sh2 = int(3000 // (px2 * 100)) * 100
        hd.buy(code, px2, sh2, dates[i], "smoke-止损")
        r2 = hd.check_one(code, hd.load_holdings()[code], data)
        assert any(s[0] == "止损" for s in r2["signals"]), "虚高买入价未触发止损"
        assert r2["level"] == 3, "止损应判 level 3"
        ok("情形2 止损 判出 %d 条信号" % len(r2["signals"]))

        # 情形3：目标价不变量——目标必须高于买入价，否则「到目标」永不成立
        hd.sell(code, None, dates[i], "smoke")
        px3 = _raw_px(df, i)
        sh3 = int(3000 // (px3 * 100)) * 100
        hd.buy(code, px3, sh3, dates[i], "smoke-目标")
        r3 = hd.check_one(code, hd.load_holdings()[code], data)
        assert r3["target"] > r3["buy_price"], \
            "目标 %.3f 未高于买入价 %.3f（MA20 在下方时 make_plan 本应拒绝出票）" % (
                r3["target"], r3["buy_price"])
        ok("情形3 目标不变量 目标%.3f > 买入%.3f" % (r3["target"], r3["buy_price"]))

        # 情形4：超 10 交易日
        hd.sell(code, None, dates[i], "smoke")
        if len(dates) > 15:
            i4 = len(dates) - 15
            px4 = _raw_px(df, i4)
            sh4 = int(3000 // (px4 * 100)) * 100
            hd.buy(code, px4, sh4, dates[i4], "smoke-超时")
            r4 = hd.check_one(code, hd.load_holdings()[code], data)
            assert r4["hold_days"] >= 10, "持有天数算错: %d" % r4["hold_days"]
            assert r4["time_left"] == 0, "时间止损剩余应为 0"
            ok("情形4 超时 %d 个交易日" % r4["hold_days"])
        else:
            skip("情形4 超时", "数据不足 15 天")
    finally:
        import shutil
        shutil.rmtree(_tmp, ignore_errors=True)
except _Skip as e:
    skip("持仓离场判定", str(e))
except Exception as e:
    bad("持仓离场判定", e)
    if VERBOSE:
        traceback.print_exc()

# ---------- G. 前向记录 ----------
section("G. 前向记录")
try:
    from core import forward_log as fl
    # 用临时台账，不碰真实前向记录
    import tempfile
    _tmp = tempfile.mkdtemp(prefix="smoke_forward_")
    fl.FILE = os.path.join(_tmp, "forward_records.json")
    fl.LEGACY_FILE = os.path.join(_tmp, "nope.json")
    try:
        d = fl.load()
        assert d.get("signals") == {}, "空台账读取异常"
        st = fl.stats()
        assert st.get("total") == 0
        txt = fl.format_stats(st)
        assert "暂无数据" in txt, "空台账文案异常"
        ok("空台账 load/stats/format 正常")
        total, changed = fl.fill()
        ok("空台账 fill 不报错（%d 条，更新 %d）" % (total, changed))
    finally:
        import shutil
        shutil.rmtree(_tmp, ignore_errors=True)
except Exception as e:
    bad("前向记录", e)

# ---------- H. 相似词表 ----------
section("H. 相似词表")
try:
    from core.pool_manager import SIMILAR_KEYWORDS as K
    dup = [x for x in set(K) if K.count(x) > 1]
    assert not dup, "存在重复项: %s" % dup
    # 放行中文指数代号（A500/A50 等是正规名称的一部分），只查真正的英文单词
    eng = [x for x in K if x.isascii() and not any(c.isdigit() for c in x)]
    assert not eng, "混入英文: %s" % eng
    assert "券商" in K and "医药" in K, "同义写法未补全"
    ok("词表 %d 项，无重复、无英文" % len(K))
except Exception as e:
    bad("相似词表", e)

# ---------- I. token 不外露 ----------
section("I. token 明文检查")
try:
    from config import settings as cfg
    tok = getattr(cfg, "PUSHPLUS_TOKEN", None)
    assert tok == "" or tok is None, "settings.py 里仍有 token 明文"
    ok("settings.PUSHPLUS_TOKEN 为空")
    # secret.json 必须被 gitignore
    gi = io.open(os.path.join(ROOT, ".gitignore"), encoding="utf-8").read()
    assert "secret.json" in gi, ".gitignore 未包含 secret.json"
    ok(".gitignore 含 secret.json")
except Exception as e:
    bad("token 明文检查", e)

# ---------- 汇总 ----------
print("\n" + "=" * 56)
print("通过 %d   失败 %d   跳过 %d" % (len(PASS), len(FAIL), len(SKIP)))
if FAIL:
    print("\n失败项：")
    for name, err in FAIL:
        print("  - %s: %s" % (name, str(err)[:200]))
    sys.exit(1)
print("全部通过")
sys.exit(0)
