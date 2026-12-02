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


def _bind_port(preferred):
    """绑定并**保持**监听套接字（E-59）

    旧实现 _free_port 先 bind 取号再 close，随后 uvicorn 重新 bind —— 两个进程并发启动
    会抢到同一个端口（典型 TOCTOU）。现在直接把已绑定的 socket 交给 uvicorn，
    端口在「选号」与「真正监听」之间不会被别人拿走。
    """
    last = None
    for port in (preferred, 0):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name != "nt":
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", port))
            s.listen(128)
            s.setblocking(False)
            return s
        except (OSError, OverflowError, TypeError, ValueError) as e:
            last = e
            try:
                s.close()
            except OSError:
                pass
    raise RuntimeError(f"找不到可用端口: {last}")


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
    from server.app import create_app, read_port_file, remove_port_file, write_port_file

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
    sock = _bind_port(preferred)
    use = sock.getsockname()[1]
    app.state.port = use
    config = uvicorn.Config(app, host="127.0.0.1", port=use, log_level="warning",
                            access_log=False, use_colors=False)
    server = uvicorn.Server(config)
    # 把已 bind 的 socket 交给 uvicorn，杜绝「选号→再 bind」之间被抢
    t = threading.Thread(target=server.run, kwargs={"sockets": [sock]},
                         name="uvicorn", daemon=True)
    t.start()
    wrote_port = False
    try:
        deadline = time.time() + 10
        while not server.started and t.is_alive() and time.time() < deadline:
            time.sleep(0.05)
        if not server.started:
            raise RuntimeError(f"服务启动失败（端口 {use}）")
        write_port_file(use)
        wrote_port = True
        url = f"http://127.0.0.1:{use}/"
        print(f"量化面板 已启动: {url}  (home={home})")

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
        try:
            sock.close()
        except OSError:
            pass
        if wrote_port:
            remove_port_file()


def main(argv=None):
    ap = argparse.ArgumentParser(description="量化面板 桌面版")
    ap.add_argument("--job", help="内部用：运行指定 job")
    ap.add_argument("--args", help="job 参数（JSON）")
    ap.add_argument("--selftest", action="store_true", help="自检后退出")
    ap.add_argument("--selftest-json", help="自检结果写入 JSON 文件（供打包脚本读取）")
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
        if a.selftest_json:
            try:
                with open(a.selftest_json, "w", encoding="utf-8") as f:
                    json.dump(r, f, ensure_ascii=False, indent=2)
            except Exception as e:
                print(f"[selftest] 写入 {a.selftest_json} 失败: {e}")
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
