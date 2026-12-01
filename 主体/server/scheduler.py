"""
Windows 计划任务（schtasks）：注册 / 查询 / 删除 QuantPanel-Daily

命令："<exe>" --job daily   （冻结态）；开发态为 "<python>" <主体>/desktop.py --job daily
只能在 Windows 上真正执行；其它平台 supported()=False，接口仍可拼装参数供测试。
"""
import locale
import ntpath
import os
import re
import subprocess
import sys

from config import settings as cfg
from . import paths

TASK_NAME = "QuantPanel-Daily"
WEEKDAYS = "MON,TUE,WED,THU,FRI"


def supported():
    return sys.platform == "win32"


def normalize_time(value):
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", str(value or ""))
    if not m:
        raise ValueError("时间格式应为 HH:MM")
    hh, mm = int(m.group(1)), int(m.group(2))
    if not (0 <= hh < 24 and 0 <= mm < 60):
        raise ValueError("时间超出范围")
    return f"{hh:02d}:{mm:02d}"


def daily_command(exe=None):
    exe = exe or paths.exe_path()
    if paths.is_frozen():
        return f'"{exe}" --job daily'
    return f'"{exe}" "{os.path.join(paths.source_root(), "desktop.py")}" --job daily'


def build_create_args(time_str=None, exe=None):
    """只拼参数不执行（便于测试）"""
    return ["schtasks", "/Create", "/F", "/TN", TASK_NAME, "/SC", "WEEKLY", "/D", WEEKDAYS,
            "/ST", normalize_time(time_str or cfg.DAILY_TIME), "/TR", daily_command(exe)]


def build_delete_args():
    return ["schtasks", "/Delete", "/F", "/TN", TASK_NAME]


def _decode(b):
    for enc in (locale.getpreferredencoding(False), "utf-8", "gbk"):
        try:
            return b.decode(enc)
        except Exception:
            continue
    return b.decode("utf-8", errors="replace")


def _run(args, timeout=30):
    try:
        r = subprocess.run(args, capture_output=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode, _decode(r.stdout), _decode(r.stderr)
    except Exception as e:
        return -1, "", str(e)


def register(time_str=None):
    if not supported():
        return False, "仅支持 Windows 计划任务"
    code, out, err = _run(build_create_args(time_str))
    msg = (out or err).strip()
    if code == 0:
        try:
            cfg.set_daily_time(normalize_time(time_str or cfg.DAILY_TIME))
        except Exception:
            pass
    return code == 0, msg or ("成功" if code == 0 else f"schtasks 退出码 {code}")


def delete():
    if not supported():
        return False, "仅支持 Windows 计划任务"
    code, out, err = _run(build_delete_args())
    return code == 0, (out or err).strip()


_FIELD_RE = re.compile(r"^(.+?):\s+(.*)$")


def parse_query(text):
    """解析 `schtasks /Query /TN ... /FO LIST /V` 输出为 dict（中英文系统都用「字段名: 值」）"""
    out = {}
    for line in (text or "").splitlines():
        m = _FIELD_RE.match(line.strip())
        if not m:
            continue
        k, v = m.group(1).strip(), m.group(2).strip()
        if k and k not in out:
            out[k] = v
    return out


# 中英文字段名映射（Win10/11 中文版 / 英文版）
FIELDS = {
    "status": ("状态", "Status"),
    "next_run": ("下次运行时间", "Next Run Time"),
    "last_run": ("上次运行时间", "Last Run Time"),
    "last_result": ("上次结果", "Last Result"),
    "task_to_run": ("要运行的任务", "Task To Run"),
    "schedule": ("计划类型", "Schedule Type"),
    "start_time": ("开始时间", "Start Time"),
    "days": ("天", "Days"),
}


def query():
    """返回 {registered, fields, stale, exe, daily_time, last_log, supported}"""
    info = {"supported": supported(), "registered": False, "fields": {}, "stale": False,
            "exe": paths.exe_path(), "daily_time": cfg.DAILY_TIME, "name": TASK_NAME,
            "last_log": _last_log()}
    if not supported():
        return info
    code, out, err = _run(["schtasks", "/Query", "/TN", TASK_NAME, "/FO", "LIST", "/V"])
    if code != 0:
        return info
    raw = parse_query(out)
    fields = {}
    for key, names in FIELDS.items():
        for n in names:
            if n in raw:
                fields[key] = raw[n]
                break
    info["registered"] = True
    info["fields"] = fields
    cmd = fields.get("task_to_run") or ""
    info["command"] = cmd
    info["stale"] = bool(cmd) and (
        os.path.basename(paths.exe_path()).lower() not in cmd.lower()
        or not _same_dir(cmd)
    )
    return info


def _split_cmd_tokens(cmd):
    """拆分命令行同时保留 Windows 反斜杠；兼容带引号与无引号路径。"""
    tokens = []
    for m in re.finditer(r'"([^"]+)"|(\S+)', cmd or ""):
        tokens.append(m.group(1) if m.group(1) is not None else m.group(2))
    return tokens


def _path_mod(p):
    return ntpath if (len(p) >= 2 and p[1] == ":" or "\\" in p) else os.path


def _norm_full(p):
    m = _path_mod(p)
    return m.normcase(m.normpath(m.abspath(p) if m is os.path else p))


def _norm_dir(p):
    m = _path_mod(p)
    return _norm_full(m.dirname(p))


def _same_dir(cmd):
    """计划任务命令里的可执行文件与入口脚本路径是否仍匹配当前位置。"""
    tokens = _split_cmd_tokens(cmd)
    if not tokens:
        return False
    try:
        if _norm_dir(tokens[0]) != _norm_dir(paths.exe_path()):
            return False
        if not paths.is_frozen():
            expected_script = _norm_full(_path_mod(paths.source_root()).join(
                paths.source_root(), "desktop.py"))
            script_tok = next((t for t in tokens[1:] if not t.startswith("-")), None)
            if not script_tok:
                return False
            if _norm_full(script_tok) != expected_script:
                return False
        return True
    except Exception:
        return False


def _last_log():
    logs = []
    try:
        for f in os.listdir(cfg.CACHE_DIR):
            if f.startswith("daily_run_") and f.endswith(".log"):
                logs.append(f)
    except OSError:
        return None
    if not logs:
        return None
    name = sorted(logs)[-1]
    path = os.path.join(cfg.CACHE_DIR, name)
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
        return {"name": name, "path": path, "tail": lines[-200:], "lines": len(lines)}
    except OSError:
        return None
