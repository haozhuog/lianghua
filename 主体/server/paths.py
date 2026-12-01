"""
桌面版路径解析：静态资源、版本信息、job 子进程命令

开发态：source_root() = 主体/，静态页取 web/dist（若存在 server/static 则优先）
冻结态：source_root() 仍是 _internal 所在（PyInstaller 把 server/ 收进 _internal），
        静态页在 _internal/server/static；exe 在 app_home()
"""
import datetime
import json
import os
import sys

from config import app_paths


def is_frozen():
    return bool(getattr(sys, "frozen", False))


def source_root():
    """主体/（开发态）；冻结态为 _internal/。"""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def bundle_dir():
    return getattr(sys, "_MEIPASS", None) or source_root()


def static_dir():
    d = os.path.join(bundle_dir(), "server", "static")
    if os.path.isdir(d) and os.path.isfile(os.path.join(d, "index.html")):
        return d
    return os.path.join(source_root(), "web", "dist")


def static_ready():
    return os.path.isfile(os.path.join(static_dir(), "index.html"))


def exe_path():
    return sys.executable


def version_info():
    """读 web/version.json（git 短 sha + 构建时间），缺失时返回 dev。"""
    for base in (static_dir(), os.path.join(source_root(), "web"), bundle_dir()):
        p = os.path.join(base, "version.json")
        if os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    d = json.load(f)
                if isinstance(d, dict):
                    d.setdefault("version", "dev")
                    return d
            except FileNotFoundError:
                pass      # 开发态没有 dist/version.json 是正常的
            except Exception as e:
                print(f"[前端版本] 读取 {p} 失败，按 dev 处理: {e}")
    return {"version": "dev", "sha": None, "build_time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}


def port_file():
    return os.path.join(app_paths.app_home(), "data", "cache", "server.port")


def job_command(name, args=None):
    """job 子进程命令：冻结态 = 同一个 exe --job；开发态 = python desktop.py --job。"""
    if is_frozen():
        cmd = [sys.executable, "--job", name]
    else:
        cmd = [sys.executable, os.path.join(source_root(), "desktop.py"), "--job", name]
    if args:
        cmd += ["--args", json.dumps(args, ensure_ascii=False)]
    return cmd


def job_env():
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    env["QUANT_HOME"] = app_paths.app_home()
    if not is_frozen():
        extra = [source_root(), os.path.join(source_root(), "main_body")]
        cur = env.get("PYTHONPATH")
        env["PYTHONPATH"] = os.pathsep.join(extra + ([cur] if cur else []))
    return env


def job_cwd():
    return app_paths.app_home()
