"""
应用根目录与用户配置解析（开发态 / 冻结 exe 两套）

app_home() 三级优先：
  1. 环境变量 QUANT_HOME
  2. PyInstaller 冻结时：exe 所在目录（dist/量化面板/）
  3. 开发态：源码根（主体/）

目录约定（相对 app_home）：
  data/            数据：ETF CSV、缓存、台账
  归档/backup/     快照
  config/          app_config.json（用户配置）与 secret.json（凭据，不进版本库）
"""
import contextlib
import json
import os
import sys
import threading

_CONFIG_THREAD_LOCK = threading.Lock()

DEFAULTS = {
    "capital": None,        # None → 沿用 settings.CAPITAL 默认值
    "port": 8765,
    "daily_time": "15:40",
    "theme": "light",
    "last_port": None,      # 最近一次实际监听端口（单实例检测用）
}


def app_home():
    env = (os.environ.get("QUANT_HOME") or "").strip()
    if env:
        return os.path.abspath(os.path.expanduser(env))
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def config_dir():
    return os.path.join(app_home(), "config")


def config_file():
    return os.path.join(config_dir(), "app_config.json")


def load_app_config():
    """读取用户配置；缺文件 / 坏 JSON 一律回退默认值，不抛异常。"""
    cfg = dict(DEFAULTS)
    try:
        with open(config_file(), "r", encoding="utf-8") as f:
            user = json.load(f)
        if isinstance(user, dict):
            cfg.update({k: v for k, v in user.items() if k in DEFAULTS})
    except FileNotFoundError:
        pass          # 首次运行/便携版没有配置文件是常态，不算异常
    except Exception as e:
        # E-49：配置读不出来就用默认值，但必须留痕（否则用户改了配置却「没生效」无从查）
        print(f"[配置] 读取 {config_file()} 失败，已回退默认值: {e}")
    try:
        port = int(cfg.get("port") or DEFAULTS["port"])
    except (TypeError, ValueError):
        port = DEFAULTS["port"]
    cfg["port"] = port if 1024 <= port <= 65535 else DEFAULTS["port"]
    return cfg


@contextlib.contextmanager
def _locked_config(lock_name):
    """线程锁 + 跨进程文件锁，保护配置读-改-写原子性。"""
    cfg_dir = config_dir()
    os.makedirs(cfg_dir, exist_ok=True)
    lock_path = os.path.join(cfg_dir, lock_name)
    with _CONFIG_THREAD_LOCK:
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if sys.platform == "win32":
                import msvcrt
                if os.fstat(fd).st_size == 0:
                    os.write(fd, b" ")
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            try:
                if sys.platform == "win32":
                    import msvcrt
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass


def _atomic_write_json(path, data, mode=None):
    try:
        from core.atomic_io import atomic_write_json
        atomic_write_json(path, data, indent=2, mode=mode)
        return
    except ImportError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        if mode is not None:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
            try:
                os.chmod(tmp, mode)
            except OSError:
                pass
            f = os.fdopen(fd, "w", encoding="utf-8")
        else:
            f = open(tmp, "w", encoding="utf-8")
        with f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise


def save_app_config(patch):
    """并发加锁合并写入用户配置（唯一临时文件 + os.replace）。返回写入后的完整配置。"""
    with _locked_config(".app_config.lock"):
        cfg = load_app_config()
        cfg.update({k: v for k, v in patch.items() if k in DEFAULTS})
        _atomic_write_json(config_file(), cfg)
        return cfg


def secret_candidates():
    """按优先级列出 secret.json 候选路径：QUANT_SECRET → <app_home>/config/secret.json → 开发态旧位置。"""
    out = []
    env = (os.environ.get("QUANT_SECRET") or "").strip()
    if env:
        out.append(os.path.abspath(os.path.expanduser(env)))
    out.append(os.path.join(config_dir(), "secret.json"))
    out.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "secret.json"))
    return out


def secret_file():
    """返回第一个存在的 secret.json；都不存在时返回默认写入位置 <app_home>/config/secret.json。"""
    cands = secret_candidates()
    for p in cands:
        if os.path.isfile(p):
            return p
    return os.path.join(config_dir(), "secret.json")


def read_secret():
    path = secret_file()
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as e:
        print(f"[警告] 读取 {path} 失败（{e}），暂按空配置处理")
        return {}


def write_secret(data):
    """整文件加锁写入 secret.json（唯一临时文件 + 原子替换）。只允许写默认位置，不碰环境变量/旧位置。

    E-61：secret.json 含推送 token，临时文件创建时即设为 0600，防止替换前瞬间被同机用户读到。
    """
    path = os.path.join(config_dir(), "secret.json")
    with _locked_config(".secret.lock"):
        _atomic_write_json(path, data, mode=(None if os.name == "nt" else 0o600))
    return path
