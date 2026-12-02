# -*- coding: utf-8 -*-
"""
PyInstaller 打包描述：onedir / 无控制台 / 名称「量化面板」

PyInstaller 不能跨平台，必须在 Windows 上执行：
    runtime\\python\\python.exe packaging\\build.py            （推荐，见 build.py）
或直接：
    python -m PyInstaller --noconfirm --clean --distpath dist --workpath build packaging\\quant.spec
"""
import os

from PyInstaller.utils.hooks import (
    collect_all,
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
)

SPECPATH = os.path.abspath(SPECPATH)  # noqa: F821  (PyInstaller 注入)
ROOT = os.path.dirname(SPECPATH)
WEB_DIST = os.path.join(ROOT, "web", "dist")
ICON = os.path.join(SPECPATH, "量化面板.ico")
VERSION_FILE = os.path.join(SPECPATH, "version_info.txt")

if not os.path.isfile(os.path.join(WEB_DIST, "index.html")):
    raise SystemExit(f"缺少前端构建产物 {WEB_DIST}/index.html，请先 cd web && npm run build")
if not os.path.isfile(ICON):
    raise SystemExit(f"缺少应用图标 {ICON}，请先运行 python packaging/make_icon.py")

# ---- 数据文件 -------------------------------------------------------------
datas = [
    (WEB_DIST, os.path.join("server", "static")),                  # 前端 → server/static
    (os.path.join(ROOT, "main_body", "main.py"), "main_body"),     # 抓数据脚本（运行时按路径加载）
]
binaries = []
hiddenimports = []

# ---- 纯 Python 包：整包收集（akshare 全量导入、uvicorn 按字符串选协议、pywebview 多后端）
# E-64：server 必须整包收集——desktop.py 只按字符串加载 server.app，
# 新增的 server/api/*.py 若没被主链 import 到，collect_submodules 之前会漏带 → 打包版 404
for pkg in ("akshare", "core", "config", "server", "uvicorn", "anyio", "webview", "curl_cffi",
            "websockets", "h11", "httptools", "watchfiles", "python_dotenv"):
    try:
        hiddenimports += collect_submodules(pkg)
    except Exception as e:  # 开发机上可能缺可选依赖
        print(f"[spec] collect_submodules({pkg}) 失败: {e}")
try:
    datas += collect_data_files("akshare")  # calendar.json / js 脚本等随包数据
except Exception as e:
    print(f"[spec] collect_data_files(akshare) 失败: {e}")

# ---- 含原生库 / 数据文件的包
for pkg in ("py_mini_racer", "akracer", "curl_cffi", "webview"):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as e:
        print(f"[spec] collect_all({pkg}) 失败: {e}")

for pkg in ("pythonnet", "clr_loader"):  # pywebview 的 Windows 后端（WinForms + WebView2）
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as e:
        if os.name == "nt":
            raise SystemExit(
                f"[spec] 缺少 {pkg}（pywebview 的 Windows 后端）：{e}\n"
                "请先 python -m pip install -r requirements.txt"
            ) from e
        print(f"[spec] collect_all({pkg}) 失败（非 Windows 可忽略）: {e}")
if os.name == "nt":
    # pythonnet 的顶层 clr 模块不在 pythonnet 包内，显式收进来。
    hiddenimports.append("clr")
try:
    binaries += collect_dynamic_libs("py_mini_racer")
except Exception:
    pass

# ---- 排除：用不到且体积大的库 ----------------------------------------------
excludes = [
    "tkinter", "_tkinter", "tk", "turtle", "turtledemo", "idlelib",
    "matplotlib", "mpl_toolkits",
    "pytest", "_pytest", "lib2to3",
    "IPython", "notebook", "jupyter", "sphinx", "docutils",
    "PyQt5", "PyQt6", "PySide2", "PySide6", "gi", "gtk",
    "trio",
]

a = Analysis(
    [os.path.join(ROOT, "desktop.py")],
    pathex=[ROOT, os.path.join(ROOT, "main_body")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="量化面板",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,          # 无黑窗；--job 子进程由 TaskManager 建管道，stdout 仍可用
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=ICON,
    version=VERSION_FILE if os.path.isfile(VERSION_FILE) else None,
)
coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="量化面板",
)
