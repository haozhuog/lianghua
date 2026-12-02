"""
历史推荐记录 - 按策略分开存储
每个策略一个文件：history_策略名.json

口径说明（2026-11-24 修 Q-10）
- 「最近 N 天」按**已记录的历史日期**回溯，不再按自然日：
  原来用 datetime.timedelta(days=i) 逐日历日查表，遇到周末/长假必然落空，
  导致观察池（依靠"近 5 天重复出现"判定）在假期后长期为 0 只。
- 历史最多保留 KEEP_MAX_DAYS 条（默认 120，留作前向验证样本）。
  KEEP_RECENT_DAYS 只是观察池的回看窗口说明，不参与裁剪——裁剪按日期倒序切片，
  最近的自然在里面，不需要单独"保底"（旧写法 max(10, 120) 恒等于 120，常量形同虚设）。
"""
import os
import json
import datetime
from config import settings as cfg
from core.file_lock import file_lock

KEEP_RECENT_DAYS = 10     # 观察池只需要近几天，这部分必须完整保留
KEEP_MAX_DAYS = 120       # 额外保留上限，供前向验证/回溯统计使用


def get_history_file(strategy_name):
    os.makedirs(cfg.CACHE_DIR, exist_ok=True)
    safe_name = strategy_name.replace("/", "_").replace("\\", "_")
    return os.path.join(cfg.CACHE_DIR, f"history_{safe_name}.json")


def load_history(strategy_name, strict=False):
    path = get_history_file(strategy_name)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("历史信号文件结构不是 JSON 对象")
        return data
    except Exception as e:
        from core.logging_setup import get_logger
        get_logger(__name__).warning("load_history 失败 %s: %s", path, e, exc_info=True)
        if strict:
            raise ValueError(f"历史信号文件损坏: {path}") from e
        return {}


def save_history(strategy_name, history):
    path = get_history_file(strategy_name)
    sorted_dates = sorted(history.keys(), reverse=True)
    keep = sorted_dates[:KEEP_MAX_DAYS]
    history = {d: history[d] for d in keep}
    from core.atomic_io import atomic_write_json
    atomic_write_json(path, history, indent=2)


def _lock_file(strategy_name):
    return get_history_file(strategy_name) + ".lock"


def record_today(strategy_name, codes):
    """记录今天的推荐（读改写全程持跨进程锁，避免并发覆盖）"""
    today = datetime.date.today().strftime("%Y-%m-%d")
    with file_lock(_lock_file(strategy_name), timeout=60):
        history = load_history(strategy_name, strict=True)
        history[today] = list(codes)
        save_history(strategy_name, history)


def recent_dates(history, days=5, exclude_today=True):
    """按已记录的日期倒序取最近 days 个交易日（跳过周末/长假空档）"""
    today = datetime.date.today().strftime("%Y-%m-%d")
    dates = sorted(history.keys(), reverse=True)
    if exclude_today:
        dates = [d for d in dates if d != today]
    return dates[:max(0, days)]


def get_recent_codes(strategy_name, days=5, exclude_today=True):
    """过去 N 个**有记录的交易日**推荐过的所有代码（不是 N 个自然日）"""
    history = load_history(strategy_name)
    recent = set()
    for d in recent_dates(history, days=days, exclude_today=exclude_today):
        recent.update(history.get(d) or [])
    return recent
