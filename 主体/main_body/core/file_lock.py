"""跨进程文件互斥（读-改-写台账/历史时使用）

和 holdings.ledger_lock 同一套思路：进程内 RLock + 跨进程锁文件。
锁文件本身不会被替换，所以 os.replace 更新目标 JSON 后锁仍然有效。

用法：
    from core.file_lock import file_lock
    with file_lock(os.path.join(dir, ".foo.lock")):
        data = load()
        ...
        save(data)
"""
import contextlib
import os
import threading
import time

_LOCKS = {}
_LOCKS_GUARD = threading.Lock()


def _try_lock_fd(fd):
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except (OSError, PermissionError):
        return False


def _unlock_fd(fd):
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
    except (OSError, PermissionError):
        pass


@contextlib.contextmanager
def file_lock(path, timeout=10.0):
    """同一路径的互斥锁；超时抛 TimeoutError。支持同线程重入。"""
    path = os.path.abspath(path)
    with _LOCKS_GUARD:
        state = _LOCKS.setdefault(path, {"rlock": threading.RLock(), "depth": 0, "fd": None})
    rlock = state["rlock"]
    if not rlock.acquire(timeout=timeout):
        raise TimeoutError("文件锁被占用（等待 %.0fs 超时）: %s" % (timeout, path))
    try:
        if state["depth"] == 0:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
            try:
                deadline = time.monotonic() + timeout
                while not _try_lock_fd(fd):
                    if time.monotonic() >= deadline:
                        raise TimeoutError("文件锁被其他进程占用: %s" % path)
                    time.sleep(0.05)
                state["fd"] = fd
            except Exception:
                try:
                    os.close(fd)
                except OSError:
                    pass
                raise
        state["depth"] += 1
        try:
            yield
        finally:
            state["depth"] -= 1
            if state["depth"] == 0 and state["fd"] is not None:
                fd = state["fd"]
                state["fd"] = None
                _unlock_fd(fd)
                try:
                    os.close(fd)
                except OSError:
                    pass
    finally:
        rlock.release()
