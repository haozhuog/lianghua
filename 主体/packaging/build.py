# -*- coding: utf-8 -*-
"""
打包脚本：前端产物 → PyInstaller(onedir) → 复制 data/ 与配置模板 → 自检 → zip

必须在 Windows 上执行（PyInstaller 不能跨平台）：
    runtime\\python\\python.exe packaging\\build.py              # 使用已有 web/dist
    runtime\\python\\python.exe packaging\\build.py --fresh      # 先 npm run build（需要 Node）
    runtime\\python\\python.exe packaging\\build.py --check      # 只检查前置条件，不打包

前置：runtime\\python\\python.exe -m pip install -r requirements.txt
输出：dist/量化面板/            便携文件夹（整个文件夹可任意移动）
      dist/量化面板-v<版本>-win64.zip
"""
import argparse
import fnmatch
import json
import os
import platform
import shutil
import subprocess
import sys
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APP_NAME = "量化面板"
DIST = os.path.join(ROOT, "dist")
BUILD = os.path.join(ROOT, "build")
SPEC = os.path.join(HERE, "quant.spec")
WEB_DIST = os.path.join(ROOT, "web", "dist")

# 复制 data/ 时跳过的内容：可再生的缓存、日志、端口文件、个人持仓与前向台账
SKIP_DIRS = {"qfq", "minute", "holdings", "ledger", "__pycache__"}
SKIP_FILES = {
    "server.port", ".job.lock", ".write_test", "crash.log", "job_console.log",
    "forward_records.json", "last_push.json", "watch_state.json", "ui_state.json",
}
SKIP_GLOBS = ("*.log", "*.tmp", "*.part", "history_*.json", "etf_list_*.json")

REQUIRED_IMPORTS = ["PyInstaller", "fastapi", "uvicorn", "webview", "akshare", "pandas"]


def _log(msg):
    print(msg, flush=True)


def read_version():
    for p in (os.path.join(WEB_DIST, "version.json"), os.path.join(ROOT, "web", "public", "version.json")):
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f)
    return {"version": "0.0.0", "sha": "", "build_time": ""}


def check_prereqs(need_windows=True):
    """返回 (ok, 信息列表)"""
    problems = []
    if need_windows and platform.system() != "Windows":
        problems.append("PyInstaller 不能跨平台：请在 Windows 上用 runtime\\python\\python.exe 执行本脚本")
    for mod in REQUIRED_IMPORTS:
        try:
            __import__(mod)
        except Exception as e:
            problems.append(f"缺少依赖 {mod}：{e}  →  python -m pip install -r requirements.txt")
    if not os.path.isfile(os.path.join(WEB_DIST, "index.html")):
        problems.append(f"缺少前端产物 {WEB_DIST}/index.html  →  cd web && npm run build（或加 --fresh）")
    if not os.path.isfile(SPEC):
        problems.append(f"缺少 {SPEC}")
    if os.path.isdir(ROOT) and not os.access(ROOT, os.W_OK):
        problems.append(f"项目目录不可写：{ROOT}")
    return (not problems), problems


def build_frontend():
    npm = shutil.which("npm") or shutil.which("npm.cmd") or "npm"
    if not shutil.which("npm") and not shutil.which("npm.cmd"):
        raise SystemExit("找不到 npm：请先 cd web && npm install && npm run build，再重新运行（不带 --fresh）")
    _log("[1/6] 构建前端 npm run build ...")
    subprocess.check_call([npm, "run", "build"], cwd=os.path.join(ROOT, "web"), shell=platform.system() == "Windows")


def run_pyinstaller():
    _log("[2/6] PyInstaller 打包（onedir，约 2~5 分钟）...")
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
           "--distpath", DIST, "--workpath", BUILD, SPEC]
    subprocess.check_call(cmd, cwd=ROOT)
    app_dir = os.path.join(DIST, APP_NAME)
    if not os.path.isdir(app_dir):
        raise SystemExit(f"PyInstaller 未生成 {app_dir}")
    return app_dir


def _skip(rel):
    parts = rel.replace("\\", "/").split("/")
    if any(p in SKIP_DIRS for p in parts[:-1]):
        return True
    name = parts[-1]
    if name in SKIP_FILES:
        return True
    return any(fnmatch.fnmatch(name, g) for g in SKIP_GLOBS)


def copy_data(app_dir):
    _log("[3/6] 复制 data/（不含 qfq/分钟缓存、日志）与 config/secret.example.json ...")
    src_data = os.path.join(ROOT, "data")
    dst_data = os.path.join(app_dir, "data")
    n = 0
    for base, dirs, files in os.walk(src_data):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            full = os.path.join(base, f)
            rel = os.path.relpath(full, src_data)
            if _skip(rel):
                continue
            dst = os.path.join(dst_data, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(full, dst)
            n += 1
    for d in ("holdings", "ledger", "cache"):
        os.makedirs(os.path.join(dst_data, d), exist_ok=True)
    os.makedirs(os.path.join(app_dir, "归档", "backup"), exist_ok=True)
    os.makedirs(os.path.join(app_dir, "config"), exist_ok=True)
    example = os.path.join(ROOT, "config", "secret.example.json")
    if os.path.isfile(example):
        shutil.copy2(example, os.path.join(app_dir, "config", "secret.example.json"))
    _log(f"      复制 {n} 个数据文件")


def write_readme(app_dir, version):
    _log("[4/6] 写入 README.txt")
    tpl = os.path.join(HERE, "README.txt")
    text = ""
    if os.path.isfile(tpl):
        with open(tpl, encoding="utf-8") as f:
            text = f.read()
    text += (
        "\n\n---- 本次构建 ----\n"
        f"版本：{version.get('version')}  {version.get('sha') or ''}\n"
        f"构建时间：{version.get('build_time') or time.strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"Python：{platform.python_version()}  系统：{platform.platform()}\n"
    )
    with open(os.path.join(app_dir, "README.txt"), "w", encoding="utf-8") as f:
        f.write(text)


def run_selftest(app_dir):
    exe = os.path.join(app_dir, APP_NAME + (".exe" if platform.system() == "Windows" else ""))
    _log(f"[5/6] 自检 {exe} --selftest ...")
    try:
        r = subprocess.run([exe, "--selftest"], capture_output=True, timeout=600)
    except Exception as e:
        return False, f"无法运行自检：{e}"
    out = (r.stdout or b"").decode("utf-8", "replace") + (r.stderr or b"").decode("utf-8", "replace")
    print(out.rstrip())
    return r.returncode == 0, out


def make_zip(app_dir, version):
    _log("[6/6] 生成 zip ...")
    name = f"{APP_NAME}-v{version.get('version', '0')}-win64.zip"
    path = os.path.join(DIST, name)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for base, dirs, files in os.walk(app_dir):
            for f in files:
                full = os.path.join(base, f)
                z.write(full, os.path.join(APP_NAME, os.path.relpath(full, app_dir)))
    _log(f"      {path}  ({os.path.getsize(path) / 1048576:.1f} MB)")
    return path


def dir_size(path):
    total = 0
    for base, dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(base, f))
            except OSError:
                pass
    return total


def main(argv=None):
    ap = argparse.ArgumentParser(description="打包 量化面板 便携版")
    ap.add_argument("--fresh", action="store_true", help="先执行 npm run build")
    ap.add_argument("--check", action="store_true", help="只检查前置条件（任何平台）")
    ap.add_argument("--skip-selftest", action="store_true")
    ap.add_argument("--no-zip", action="store_true")
    ap.add_argument("--allow-non-windows", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)

    ok, problems = check_prereqs(need_windows=not a.allow_non_windows)
    for p in problems:
        _log("❌ " + p)
    if problems:
        _log("前置检查未通过。")
        return 1
    if a.check:
        _log("✅ 前置检查通过：" + ", ".join(REQUIRED_IMPORTS))
        return 0
    if not a.allow_non_windows and platform.system() != "Windows":
        return 1

    t0 = time.time()
    version = read_version()
    if a.fresh:
        build_frontend()
    else:
        _log("[1/6] 使用已有前端产物 " + WEB_DIST)
    app_dir = run_pyinstaller()
    copy_data(app_dir)
    write_readme(app_dir, version)
    if not a.skip_selftest:
        ok, out = run_selftest(app_dir)
        if not ok:
            _log("❌ 自检失败（见上方输出）。可用 --skip-selftest 跳过后手动排查。")
            return 2
    if not a.no_zip:
        make_zip(app_dir, version)
    _log(f"✅ 完成：{app_dir}  ({dir_size(app_dir) / 1048576:.1f} MB, {time.time() - t0:.0f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
