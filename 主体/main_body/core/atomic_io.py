"""
原子写盘（E-40）

统一用「同目录 + pid/tid 唯一临时名 + os.replace」：
- 固定 `path + ".tmp"` 在多线程/多进程同时写同一文件时会互相踩掉（一个进程刚写完，
  另一个进程正在往同名临时文件里写，replace 后内容就串了）。
- 临时名带 pid 和线程 id，天然唯一；replace 在 POSIX/Windows 上都是原子替换。

用法：
    from core.atomic_io import atomic_write_text, atomic_write_json, atomic_tmp_name
    atomic_write_text(path, "内容")
    atomic_write_json(path, {"a": 1})
"""
import json
import os
import threading

_TMP_SUFFIX = ".tmp"


def atomic_tmp_name(path):
    """同目录下唯一的临时文件名（path 可以是相对路径）"""
    return "%s.%d.%d%s" % (path, os.getpid(), threading.get_ident(), _TMP_SUFFIX)


def atomic_write_text(path, text, encoding="utf-8", errors=None, mode=None):
    """写文本并原子替换；目录不存在时自动创建。返回写入的字符数。"""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = atomic_tmp_name(path)
    try:
        if mode is not None:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
            try:
                os.chmod(tmp, mode)
            except OSError:
                pass
            f = os.fdopen(fd, "w", encoding=encoding, errors=errors)
        else:
            f = open(tmp, "w", encoding=encoding, errors=errors)
        with f:
            n = f.write(text)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(tmp, path)
        return n
    except Exception:
        _silent_remove(tmp)
        raise


def atomic_write_bytes(path, data, mode=None):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = atomic_tmp_name(path)
    try:
        if mode is not None:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
            try:
                os.chmod(tmp, mode)
            except OSError:
                pass
            f = os.fdopen(fd, "wb")
        else:
            f = open(tmp, "wb")
        with f:
            n = f.write(data)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(tmp, path)
        return n
    except Exception:
        _silent_remove(tmp)
        raise


def atomic_write_json(path, obj, indent=1, ensure_ascii=False, mode=None, **kw):
    """JSON 原子写；datetimes/Decimal 等交给调用方 default 处理"""
    text = json.dumps(obj, ensure_ascii=ensure_ascii, indent=indent, **kw)
    return atomic_write_text(path, text, mode=mode)


def atomic_csv(df, path, **kw):
    """DataFrame → CSV 原子写（默认 utf-8-sig，与项目现有 CSV 一致）"""
    kw.setdefault("index", False)
    encoding = kw.pop("encoding", "utf-8-sig")
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = atomic_tmp_name(path)
    try:
        if kw.get("compression"):
            df.to_csv(tmp, encoding=encoding, **kw)
        else:
            with open(tmp, "w", encoding=encoding, newline="") as f:
                df.to_csv(f, **kw)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass
        os.replace(tmp, path)
        return path
    except Exception:
        _silent_remove(tmp)
        raise


def _silent_remove(path):
    try:
        os.remove(path)
    except OSError:
        pass
