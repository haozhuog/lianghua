# -*- coding: utf-8 -*-
"""
打包脚本：前端产物 → PyInstaller(onedir) → 复制 data/ 与配置模板 → 自检 → zip/安装包

必须在 Windows 上执行（PyInstaller 不能跨平台）：
    runtime\\python\\python.exe packaging\\build.py              # 使用已有 web/dist
    runtime\\python\\python.exe packaging\\build.py --fresh      # 先 npm run build（需要 Node）
    runtime\\python\\python.exe packaging\\build.py --installer  # 额外生成 Inno Setup 安装包
    runtime\\python\\python.exe packaging\\build.py --check      # 只检查前置条件，不打包

前置：Python 3.13 x64，`python -m pip install -r requirements.txt`
输出：dist/量化面板/                          便携文件夹（整个文件夹可任意移动）
      dist/量化面板-v<版本>-win64.zip          便携压缩包 + .sha256
      dist/量化面板-v<版本>-win64-setup.exe    Inno Setup 安装包（--installer） + .sha256
"""
import argparse
import fnmatch
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APP_NAME = "量化面板"
APP_EXE = APP_NAME + ".exe"
DIST = os.path.join(ROOT, "dist")
BUILD = os.path.join(ROOT, "build")
SPEC = os.path.join(HERE, "quant.spec")
ICON = os.path.join(HERE, "量化面板.ico")
INSTALLER = os.path.join(HERE, "installer.iss")
VERSION_INFO = os.path.join(HERE, "version_info.txt")
WEB_DIST = os.path.join(ROOT, "web", "dist")

# 复制 data/ 时跳过的内容：可再生的缓存、日志、端口文件、个人持仓与前向台账
SKIP_DIRS = {"qfq", "minute", "holdings", "ledger", "__pycache__"}
SKIP_FILES = {
    "server.port", ".job.lock", ".write_test", "crash.log", "job_console.log",
    "forward_records.json", "last_push.json", "watch_state.json", "ui_state.json",
}
SKIP_GLOBS = ("*.log", "*.tmp", "*.part", "history_*.json", "etf_list_*.json")

REQUIRED_IMPORTS = ["PyInstaller", "fastapi", "uvicorn", "webview", "akshare", "pandas"]
if platform.system() == "Windows":
    # pywebview 的 WinForms/WebView2 后端依赖 pythonnet；缺了会静默退回浏览器。
    REQUIRED_IMPORTS.append("clr")


def _configure_stdio():
    """Windows 管道/重定向时默认是 cp1252/cp936，中文日志会 UnicodeEncodeError。"""
    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


_configure_stdio()


def _log(msg):
    print(msg, flush=True)


def read_version():
    for p in (os.path.join(WEB_DIST, "version.json"), os.path.join(ROOT, "web", "public", "version.json")):
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f)
    return {"version": "0.0.0", "sha": "", "build_time": ""}


def _version_tuple(value):
    nums = re.findall(r"\d+", str(value or ""))[:4]
    nums += ["0"] * (4 - len(nums))
    return tuple(int(x) for x in nums)


def write_version_info(version):
    """生成 PyInstaller 的 Windows 版本资源（文件属性里的版本/产品名）。"""
    v = str(version.get("version") or "0.0.0")
    vt = _version_tuple(v)
    text = f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={vt},
    prodvers={vt},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '080404B0',
        [StringStruct('CompanyName', '量化面板'),
         StringStruct('FileDescription', '量化面板 桌面版'),
         StringStruct('FileVersion', '{v}'),
         StringStruct('InternalName', '量化面板'),
         StringStruct('LegalCopyright', 'Copyright (c) 2026'),
         StringStruct('OriginalFilename', '量化面板.exe'),
         StringStruct('ProductName', '量化面板'),
         StringStruct('ProductVersion', '{v}')])
    ]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"""
    with open(VERSION_INFO, "w", encoding="utf-8") as f:
        f.write(text)
    _log(f"      版本资源 {VERSION_INFO} ({v})")


def find_iscc():
    env = os.environ.get("INNO_SETUP_ISCC", "").strip()
    if env:
        return env if os.path.isfile(env) else None
    found = shutil.which("ISCC.exe") or shutil.which("iscc")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        if not base:
            continue
        p = os.path.join(base, "Inno Setup 6", "ISCC.exe")
        if os.path.isfile(p):
            return p
    return None


def find_signtool():
    env = os.environ.get("SIGNTOOL", "").strip()
    if env:
        return env if os.path.isfile(env) else None
    found = shutil.which("signtool")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        if not base:
            continue
        kits = os.path.join(base, "Windows Kits", "10", "bin")
        if not os.path.isdir(kits):
            continue
        for ver in sorted(os.listdir(kits), reverse=True):
            p = os.path.join(kits, ver, "x64", "signtool.exe")
            if os.path.isfile(p):
                return p
    return None


def sign_configured():
    return bool(os.environ.get("WINDOWS_SIGN_CERT") or os.environ.get("WINDOWS_SIGN_THUMBPRINT"))


def check_prereqs(need_windows=True, need_installer=False, need_sign=False):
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
    if not os.path.isfile(os.path.join(WEB_DIST, "version.json")):
        problems.append(f"缺少前端版本文件 {WEB_DIST}/version.json  →  cd web && npm run build")
    if not os.path.isfile(SPEC):
        problems.append(f"缺少 {SPEC}")
    if not os.path.isfile(ICON):
        problems.append(f"缺少应用图标 {ICON}  →  python packaging/make_icon.py")
    if need_installer:
        if not os.path.isfile(INSTALLER):
            problems.append(f"缺少安装器脚本 {INSTALLER}")
        if not find_iscc():
            problems.append("找不到 Inno Setup 的 ISCC.exe：请安装 Inno Setup 6，或设置 INNO_SETUP_ISCC")
    if need_sign:
        if not sign_configured():
            problems.append("--sign 需要 WINDOWS_SIGN_CERT（PFX 路径）或 WINDOWS_SIGN_THUMBPRINT（证书指纹）")
        if not find_signtool():
            problems.append("找不到 signtool.exe：请安装 Windows SDK，或设置 SIGNTOOL")
    if os.path.isdir(ROOT) and not os.access(ROOT, os.W_OK):
        problems.append(f"项目目录不可写：{ROOT}")
    return (not problems), problems


def audit_data(require_etf=False):
    """统计 data/ETF 快照；空目录不再静默，发布包可显式要求至少 1 个 CSV。"""
    etf_dir = os.path.join(ROOT, "data", "ETF")
    files = []
    if os.path.isdir(etf_dir):
        files = [f for f in os.listdir(etf_dir) if f.lower().endswith(".csv")]
    _log(f"data/ETF CSV：{len(files)} 个")
    if not files:
        _log("⚠️ data/ETF 为空：将生成不含离线快照的包，首次抓取需要联网。")
        if require_etf:
            _log("❌ 已指定 --require-etf-data，但 data/ETF 没有 CSV。")
            return None
    return len(files)


def build_frontend():
    npm = shutil.which("npm") or shutil.which("npm.cmd")
    if not npm:
        raise SystemExit("找不到 npm：请先 cd web && npm install && npm run build，再重新运行（不带 --fresh）")
    _log("[1/7] 构建前端 npm run build ...")
    subprocess.check_call([npm, "run", "build"], cwd=os.path.join(ROOT, "web"),
                          shell=platform.system() == "Windows")


def run_pyinstaller(version):
    _log("[2/7] PyInstaller 打包（onedir，约 2~5 分钟）...")
    write_version_info(version)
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


def write_data_readme(app_dir, etf_count):
    etf_dir = os.path.join(app_dir, "data", "ETF")
    os.makedirs(etf_dir, exist_ok=True)
    text = (
        "本目录存放 ETF 日线 CSV。\n"
        f"本次随包快照：{etf_count} 个 CSV。\n"
        + ("首次使用请在「数据」页抓取（需要联网）。\n" if etf_count == 0 else "可直接使用随包快照。\n")
        + "抓取会覆盖同名 CSV，并清理不在当日前 N 名中的旧文件。\n"
    )
    with open(os.path.join(etf_dir, "README.txt"), "w", encoding="utf-8") as f:
        f.write(text)


def copy_data(app_dir):
    _log("[3/7] 复制 data/（不含 qfq/分钟缓存、日志）与 config/secret.example.json ...")
    src_data = os.path.join(ROOT, "data")
    dst_data = os.path.join(app_dir, "data")
    n = 0
    etf_count = 0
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
            if rel.replace("\\", "/").startswith("ETF/") and f.lower().endswith(".csv"):
                etf_count += 1
    for d in ("ETF", "holdings", "ledger", "cache"):
        os.makedirs(os.path.join(dst_data, d), exist_ok=True)
    os.makedirs(os.path.join(app_dir, "归档", "backup"), exist_ok=True)
    os.makedirs(os.path.join(app_dir, "config"), exist_ok=True)
    example = os.path.join(ROOT, "config", "secret.example.json")
    if os.path.isfile(example):
        shutil.copy2(example, os.path.join(app_dir, "config", "secret.example.json"))
    write_data_readme(app_dir, etf_count)
    _log(f"      复制 {n} 个数据文件（其中 ETF CSV {etf_count} 个）")
    return n, etf_count


def write_readme(app_dir, version, etf_count):
    _log("[4/7] 写入 README.txt")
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
        f"随包 ETF CSV：{etf_count} 个"
        + ("（未含离线快照，首次抓取需联网）" if etf_count == 0 else "")
        + "\n"
    )
    with open(os.path.join(app_dir, "README.txt"), "w", encoding="utf-8") as f:
        f.write(text)


def run_selftest(app_dir):
    exe = os.path.join(app_dir, APP_EXE if platform.system() == "Windows" else APP_NAME)
    report_path = os.path.join(app_dir, ".selftest.json")
    try:
        os.remove(report_path)
    except OSError:
        pass
    _log(f"[5/7] 自检 {exe} --selftest ...")
    try:
        r = subprocess.run([exe, "--selftest", "--selftest-json", report_path],
                           capture_output=True, timeout=600)
    except Exception as e:
        return False, f"无法运行自检：{e}"
    out = (r.stdout or b"").decode("utf-8", "replace") + (r.stderr or b"").decode("utf-8", "replace")
    if out.strip():
        print(out.rstrip())
    report = None
    try:
        with open(report_path, encoding="utf-8") as f:
            report = json.load(f)
    except Exception:
        pass
    try:
        os.remove(report_path)
    except OSError:
        pass
    if isinstance(report, dict):
        ok = bool(report.get("ok"))
        for c in report.get("checks", []):
            if not c.get("ok"):
                _log(f"❌ 自检项失败：{c.get('name')}  {c.get('detail', '')}")
        return ok, out
    _log("⚠️ 未读取到自检 JSON，退回退出码判断。")
    return r.returncode == 0, out


def clean_runtime_artifacts(app_dir):
    """自检会初始化日志/端口文件；这些运行痕迹不应进入发布包。"""
    cache = os.path.join(app_dir, "data", "cache")
    shutil.rmtree(os.path.join(cache, "log"), ignore_errors=True)
    for name in ("crash.log", ".write_test", "server.port"):
        try:
            os.remove(os.path.join(cache, name))
        except OSError:
            pass


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_checksum(path):
    digest = sha256_file(path)
    out = path + ".sha256"
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(f"{digest}  {os.path.basename(path)}\n")
    _log(f"      {out}  ({digest[:16]}…)")
    return out


def make_zip(app_dir, version):
    _log("[6/7] 生成 zip ...")
    name = f"{APP_NAME}-v{version.get('version', '0')}-win64.zip"
    path = os.path.join(DIST, name)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for base, dirs, files in os.walk(app_dir):
            for f in files:
                full = os.path.join(base, f)
                z.write(full, os.path.join(APP_NAME, os.path.relpath(full, app_dir)))
    _log(f"      {path}  ({os.path.getsize(path) / 1048576:.1f} MB)")
    write_checksum(path)
    return path


def build_installer(version):
    _log("[7/7] 生成 Inno Setup 安装包 ...")
    iscc = find_iscc()
    if not iscc:
        raise SystemExit("找不到 ISCC.exe：请安装 Inno Setup 6，或设置 INNO_SETUP_ISCC")
    v = str(version.get("version") or "0.0.0")
    v4 = ".".join(str(x) for x in _version_tuple(v))
    cmd = [iscc, f"/DMyAppVersion={v}", f"/DMyAppVersion4={v4}"]
    # 完整安装的 Inno Setup 带中文语言文件；Chocolatey 精简包可能没有，退回英文。
    lang = os.path.join(os.path.dirname(iscc), "Languages", "ChineseSimplified.isl")
    if os.path.isfile(lang):
        cmd.append(f"/DMyLangFile={lang}")
    cmd.append(INSTALLER)
    subprocess.check_call(cmd, cwd=HERE)
    path = os.path.join(DIST, f"{APP_NAME}-v{v}-win64-setup.exe")
    if not os.path.isfile(path):
        raise SystemExit(f"Inno Setup 未生成 {path}")
    _log(f"      {path}  ({os.path.getsize(path) / 1048576:.1f} MB)")
    write_checksum(path)
    return path


def sign_file(path):
    signtool = find_signtool()
    if not signtool:
        raise SystemExit("找不到 signtool.exe：请安装 Windows SDK，或设置 SIGNTOOL")
    ts = os.environ.get("WINDOWS_SIGN_TIMESTAMP", "http://timestamp.digicert.com")
    cmd = [signtool, "sign", "/fd", "SHA256", "/tr", ts, "/td", "SHA256"]
    cert = os.environ.get("WINDOWS_SIGN_CERT", "").strip()
    thumb = os.environ.get("WINDOWS_SIGN_THUMBPRINT", "").strip()
    if cert:
        cmd += ["/f", cert]
        password = os.environ.get("WINDOWS_SIGN_PASSWORD", "")
        if password:
            cmd += ["/p", password]
    elif thumb:
        cmd += ["/sha1", thumb]
    else:
        raise SystemExit("--sign 需要 WINDOWS_SIGN_CERT 或 WINDOWS_SIGN_THUMBPRINT")
    cmd.append(path)
    _log(f"      签名 {os.path.basename(path)} ...")
    subprocess.check_call(cmd)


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
    ap = argparse.ArgumentParser(description="打包 量化面板 便携版 / 安装包")
    ap.add_argument("--fresh", action="store_true", help="先执行 npm run build")
    ap.add_argument("--check", action="store_true", help="只检查前置条件（任何平台）")
    ap.add_argument("--skip-selftest", action="store_true")
    ap.add_argument("--no-zip", action="store_true")
    ap.add_argument("--installer", action="store_true", help="额外生成 Inno Setup 安装包（需 Inno Setup 6）")
    ap.add_argument("--require-etf-data", action="store_true", help="data/ETF 没有 CSV 时中止（发布快照用）")
    ap.add_argument("--sign", action="store_true", help="用 signtool 签名 exe/安装包")
    ap.add_argument("--allow-non-windows", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)

    need_windows = not a.allow_non_windows
    ok, problems = check_prereqs(need_windows=need_windows, need_installer=a.installer, need_sign=a.sign)
    for p in problems:
        _log("❌ " + p)
    if problems:
        _log("前置检查未通过。")
        return 1
    etf_count = audit_data(require_etf=a.require_etf_data)
    if etf_count is None:
        return 1
    if a.check:
        _log("✅ 前置检查通过：" + ", ".join(REQUIRED_IMPORTS))
        if a.installer:
            _log("✅ Inno Setup：" + str(find_iscc()))
        return 0
    if need_windows and platform.system() != "Windows":
        return 1

    t0 = time.time()
    version = read_version()
    if a.fresh:
        build_frontend()
    else:
        _log("[1/7] 使用已有前端产物 " + WEB_DIST)
    app_dir = run_pyinstaller(version)
    _n, etf_count = copy_data(app_dir)
    write_readme(app_dir, version, etf_count)
    if not a.skip_selftest:
        ok, out = run_selftest(app_dir)
        if not ok:
            _log("❌ 自检失败（见上方输出）。可用 --skip-selftest 跳过后手动排查。")
            return 2
    clean_runtime_artifacts(app_dir)
    if a.sign:
        sign_file(os.path.join(app_dir, APP_EXE))
    if not a.no_zip:
        make_zip(app_dir, version)
    if a.installer:
        setup = build_installer(version)
        if a.sign:
            sign_file(setup)
            write_checksum(setup)
    _log(f"✅ 完成：{app_dir}  ({dir_size(app_dir) / 1048576:.1f} MB, {time.time() - t0:.0f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
