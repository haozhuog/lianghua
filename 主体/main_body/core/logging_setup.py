"""
统一日志（E-48）：RotatingFileHandler 5MB × 3，控制台保持原样

为什么需要：全项目 54 处 print、0 处 logging。服务跑在 subprocess 里时 print 走 stdout，
TaskManager 能收；但桌面态/计划任务态下这些行直接丢失，出问题没有任何留痕。
这里的做法是「不改变输出行为」的最小侵入：
  - 日志同时写 <CACHE_DIR>/log/quant.log（轮转 5MB×3）与 stderr；
  - 业务代码可以继续 print（会被 JobContext/TaskManager 采集），
    但**异常与降级**必须走 log.warning/error，这样才有 exc_info 与时间戳。
"""
import logging
import logging.handlers
import os
import sys
import threading

LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s | %(message)s"
MAX_BYTES = 5 * 1024 * 1024
BACKUP_COUNT = 3
_LOCK = threading.Lock()
_CONFIGURED = False


def log_dir(cache_dir=None):
    if cache_dir is None:
        try:
            from config import settings as cfg
            cache_dir = getattr(cfg, "CACHE_DIR", None)
        except Exception:
            cache_dir = None
    if not cache_dir:
        from config import app_paths
        cache_dir = os.path.join(app_paths.app_home(), "data", "cache")
    return os.path.join(cache_dir, "log")


def log_file(cache_dir=None):
    return os.path.join(log_dir(cache_dir), "quant.log")


class _SkipEchoConsole(logging.Filter):
    """echo() 已通过 print() 写 stdout，避免 TaskManager(stderr=STDOUT) 下再打一份到 stderr。"""
    def filter(self, record):
        return not getattr(record, "echo_printed", False)


def setup(level=None, cache_dir=None, force=False):
    """初始化根 logger（幂等）。返回日志文件路径。"""
    global _CONFIGURED
    with _LOCK:
        path = log_file(cache_dir)
        if _CONFIGURED and not force:
            return path
        root = logging.getLogger()
        if isinstance(level, int):
            lvl = level
        else:
            lvl = (level or os.environ.get("QUANT_LOG_LEVEL", "INFO")).upper()
        root.setLevel(lvl)
        # 去掉旧的文件 handler（reload / 测试切换 QUANT_HOME 时）
        for h in list(root.handlers):
            if isinstance(h, logging.handlers.RotatingFileHandler):
                root.removeHandler(h)
                try:
                    h.close()
                except Exception:
                    pass
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            fh = logging.handlers.RotatingFileHandler(
                path, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8")
            fh.setFormatter(logging.Formatter(LOG_FORMAT))
            root.addHandler(fh)
        except Exception:
            # 磁盘不可写（只读安装目录）时不能因此让业务挂掉
            pass
        if sys.stderr is not None and not any(
                isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
                for h in root.handlers):
            sh = logging.StreamHandler(stream=sys.stderr)
            sh.setFormatter(logging.Formatter(LOG_FORMAT))
            sh.addFilter(_SkipEchoConsole())
            root.addHandler(sh)
        _CONFIGURED = True
        return path


def get_logger(name=None):
    """业务模块取 logger：未初始化时自动初始化，避免出现「绿色环保」的默认 handler"""
    if not _CONFIGURED:
        try:
            setup()
        except Exception:
            pass
    return logging.getLogger(name)


def echo(msg, level="info", name=None):
    """控制台照旧 print，同时把这一行写进日志文件。

    E-48：job 子进程的 print 会被 TaskManager 收走，但桌面态/计划任务态下就丢了；
    诊断性输出（警告、降级、保存失败）统一走这里，既有原样的中文提示，也能事后翻日志。
    """
    print(msg)
    lvl = level if isinstance(level, int) else getattr(logging, str(level).upper(), logging.INFO)
    get_logger(name).log(lvl, msg, extra={"echo_printed": True})


def tail(lines=200, cache_dir=None):
    """读日志尾部（面板「日志」页/健康检查用）"""
    if lines <= 0:
        return []
    path = log_file(cache_dir)
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().splitlines()[-lines:]
    except OSError:
        return []
