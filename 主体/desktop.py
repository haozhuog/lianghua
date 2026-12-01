"""
量化面板 —— Windows 桌面入口

  量化面板.exe                         启动本地服务 + 打开窗口（WebView2，失败回退浏览器）
  量化面板.exe --job NAME [--args J]   内部用：由 TaskManager 以子进程方式跑 job
  量化面板.exe --selftest [--net]      自检并退出（退出码 0/1）
  python desktop.py [--port N] [--no-window]
"""
import argparse
import json
import os
import socket
import sys
import threading
import time
import traceback
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
if not getattr(sys, "frozen", False):
    for p in (os.path.join(HERE, "main_body"), HERE):
        if p not in sys.path:
            sys.path.insert(0, p)


def _crash(exc_info, home):
    """崩溃 → data/cache/crash.log + Windows 弹框"""
    log_dir = os.path.join(home, "data", "cache")
    try:
        os.makedirs(log_dir, exist_ok=True)
        with open(os.path.join(log_dir, "crash.log"), "a", encoding="utf-8") as f:
            f.write(f"\n==== {time.strftime('%Y-%m-%d %H:%M:%S')} ====\n")
            f.write("".join(traceback.format_exception(*exc_info)))
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            import ctypes
            text = ("量化面板 启动失败：\n\n" + "".join(
                traceback.format_exception_only(exc_info[0], exc_info[1])) +
                "\n\n详细信息已写入 data/cache/crash.log")
            ctypes.windll.user32.MessageBoxW(0, text, "量化面板", 0x10)
        except Exception:
            pass


def _free_port(preferred):
    for port in (preferred, 0):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", port))
            return s.getsockname()[1]
        except OSError:
            continue
        finally:
            s.close()
    return 0


def _probe(port, path="/api/health", timeout=1.0):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8"))
        return d if isinstance(d, dict) and d.get("ok") is True else None
    except Exception:
        return None


def _open_window(url):
    try:
        import webview  # pywebview

        webview.create_window("量化面板", url, width=1280, height=820,
                              min_size=(1000, 640), text_select=True)
        webview.start()
        return True
    except Exception as e:
        print(f"[webview] 不可用，回退浏览器: {e}")
        import webbrowser

        webbrowser.open(url)
        return False


def run_desktop(port=None, no_window=False):
    from config import app_paths, settings as cfg
    from server.app import create_app, read_port_file, write_port_file

    home = app_paths.app_home()

    # 单实例：已有服务在跑 → 直接开窗指向它
    old = read_port_file()
    if old and _probe(old):
        url = f"http://127.0.0.1:{old}/"
        print(f"已有实例在运行: {url}")
        if no_window:
            return 0
        _open_window(url)
        return 0

    import uvicorn

    app = create_app()
    preferred = int(port or cfg.DEFAULT_PORT or 8765)
    use = _free_port(preferred)
    if use == 0:
        raise RuntimeError("找不到可用端口")
    app.state.port = use
    config = uvicorn.Config(app, host="127.0.0.1", port=use, log_level="warning",
                            access_log=False)
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, name="uvicorn", daemon=True)
    t.start()
    deadline = time.time() + 10
    while not server.started and t.is_alive() and time.time() < deadline:
        time.sleep(0.05)
    if not server.started:
        server.should_exit = True
        t.join(timeout=2)
        raise RuntimeError(f"服务启动失败（端口 {use}）")
    write_port_file(use)
    url = f"http://127.0.0.1:{use}/"
    print(f"量化面板 已启动: {url}  (home={home})")

    try:
        if no_window:
            try:
                while t.is_alive():
                    time.sleep(0.5)
            except KeyboardInterrupt:
                pass
            return 0

        opened = _open_window(url)
        if not opened:
            try:
                while t.is_alive():
                    time.sleep(0.5)
            except KeyboardInterrupt:
                pass
        return 0
    finally:
        server.should_exit = True
        t.join(timeout=3)


def main(argv=None):
    ap = argparse.ArgumentParser(description="量化面板 桌面版")
    ap.add_argument("--job", help="内部用：运行指定 job")
    ap.add_argument("--args", help="job 参数（JSON）")
    ap.add_argument("--selftest", action="store_true", help="自检后退出")
    ap.add_argument("--net", action="store_true", help="自检时附带网络检查")
    ap.add_argument("--port", type=int, help="指定端口（默认取设置）")
    ap.add_argument("--no-window", action="store_true", help="不开窗口，仅起服务")
    a = ap.parse_args(argv)

    if a.job:
        from server import job

        return job.main(["--job", a.job] + (["--args", a.args] if a.args else []))
    if a.selftest:
        from server import services

        r = services.selftest(net=a.net)
        for c in r["checks"]:
            print(("  ✅ " if c["ok"] else "  ❌ ") + c["name"] +
                  (f"  ({c['detail']})" if c["detail"] else ""))
        print("自检通过" if r["ok"] else "自检失败")
        return 0 if r["ok"] else 1
    try:
        return run_desktop(port=a.port, no_window=a.no_window)
    except Exception:
        from config import app_paths

        _crash(sys.exc_info(), app_paths.app_home())
        return 1


if __name__ == "__main__":
    if getattr(sys, "frozen", False):
        import multiprocessing

        multiprocessing.freeze_support()
    sys.exit(main())
