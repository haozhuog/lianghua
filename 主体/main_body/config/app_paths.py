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
import json
import os
import sys

DEFAULTS = {
    "capital": None,        # None → 沿用 settings.CAPITAL 默认值
    "port": 8765,
    "daily_time": "15:40",
    "theme": "dark",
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
    except Exception:
        pass
    try:
        port = int(cfg.get("port") or DEFAULTS["port"])
    except (TypeError, ValueError):
        port = DEFAULTS["port"]
    cfg["port"] = port if 1024 <= port <= 65535 else DEFAULTS["port"]
    return cfg


def save_app_config(patch):
    """合并写入用户配置（先写 .tmp 再 os.replace）。返回写入后的完整配置。"""
    cfg = load_app_config()
    cfg.update({k: v for k, v in patch.items() if k in DEFAULTS})
    os.makedirs(config_dir(), exist_ok=True)
    tmp = config_file() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, config_file())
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
    try:
        with open(secret_file(), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def write_secret(data):
    """整文件写入 secret.json（原子替换）。只允许写默认位置，不碰环境变量/旧位置。"""
    path = os.path.join(config_dir(), "secret.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path
