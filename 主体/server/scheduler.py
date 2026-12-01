"""
计划任务：注册 / 查询 / 删除 QuantPanel-Daily

- Windows：schtasks（/RL LIMITED，只在用户登录时运行 /IT，见 E-60）
- Linux/macOS：systemd --user timer 或 crontab（components 由 install_hint() 给出）

命令："<exe>" --job daily   （冻结态）；开发态为 "<python>" <主体>/desktop.py --job daily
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


def backend():
    """当前平台的调度后端：win32 → schtasks；darwin/linux → cron（systemd 需 root 或用户单元，默认 cron）"""
    if sys.platform == "win32":
        return "schtasks"
    if sys.platform in ("darwin", "linux"):
        return "cron"
    return None


def supported():
    return backend() is not None


def normalize_time(value):
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", str(value or ""))
    if not m:
        raise ValueError("时间格式应为 HH:MM")
    hh, mm = int(m.group(1)), int(m.group(2))
    if not (0 <= hh < 24 and 0 <= mm < 60):
        raise ValueError("时间超出范围")
    return f"{hh:02d}:{mm:02d}"


_CRON_TAG = "# lianghua-quant-daily"


def posix_daily_command(exe=None):
    import shlex
    exe = exe or paths.exe_path()
    if paths.is_frozen():
        return f"{shlex.quote(exe)} --job daily"
    script = os.path.join(paths.source_root(), "desktop.py")
    return f"{shlex.quote(exe)} {shlex.quote(script)} --job daily"


def daily_command(exe=None):
    exe = exe or paths.exe_path()
    if paths.is_frozen():
        return f'"{exe}" --job daily'
    return f'"{exe}" "{os.path.join(paths.source_root(), "desktop.py")}" --job daily'


def build_create_args(time_str=None, exe=None):
    """只拼参数不执行（便于测试）

    /RL LIMITED：最低权限运行（默认可能是「最高权限」，UAC 提示 + 令牌过大）
    /IT         ：只在用户登录时运行——与 /RL LIMITED 组合是「不给管理员权限、不后台偷跑」的常规做法，
                  但机器重启后若无人登录不会补跑（这一点在 install_hint() 里写明）
    """
    return ["schtasks", "/Create", "/F", "/TN", TASK_NAME, "/SC", "WEEKLY", "/D", WEEKDAYS,
            "/ST", normalize_time(time_str or cfg.DAILY_TIME),
            "/RL", "LIMITED", "/IT", "/TR", daily_command(exe)]


def cron_line(time_str=None, exe=None):
    """Linux/macOS：crontab 一行（周一到周五，本地时区）"""
    import shlex
    hh, mm = normalize_time(time_str or cfg.DAILY_TIME).split(":")
    log_path = shlex.quote(os.path.join(cfg.CACHE_DIR, "cron.log"))
    cmd = posix_daily_command(exe).replace("%", r"\%")
    log_escaped = log_path.replace("%", r"\%")
    return f"{int(mm)} {int(hh)} * * 1-5 {cmd} >> {log_escaped} 2>&1 {_CRON_TAG}"


def install_hint(time_str=None, exe=None):
    """跨平台安装指引（前端「设置 → 计划任务」在非 Windows 上显示这段）"""
    import shlex
    b = backend()
    if b == "cron":
        line = cron_line(time_str, exe)
        return {
            "backend": "cron",
            "line": line,
            "commands": [f"(crontab -l 2>/dev/null; printf '%s\\n' {shlex.quote(line)}) | crontab -",
                         "crontab -l   # 检查是否写入"],
            "note": "cron 不依赖用户登录（无需 /IT）；机器关机错过的任务不会补跑",
        }
    if b == "schtasks":
        return {
            "backend": "schtasks",
            "line": " ".join(build_create_args(time_str, exe)),
            "commands": [" ".join(build_create_args(time_str, exe))],
            "note": "/RL LIMITED + /IT：仅登录时运行，错过不补跑；需要后台补跑请改用「任务计划程序」的"
                    "「如果错过计划开始时间，尽快启动任务」选项",
        }
    return {"backend": None, "line": "", "commands": [], "note": "当前平台不支持计划任务"}


def _run_cron(args, input_text=None, timeout=30):
    try:
        r = subprocess.run(args, capture_output=True, timeout=timeout, input=input_text,
                           text=True, encoding="utf-8", errors="replace")
        return r.returncode, r.stdout or "", r.stderr or ""
    except Exception as e:
        return -1, "", str(e)


def _is_our_cron_line(ln):
    s = ln.strip()
    if not s or s.startswith("#"):
        return False
    return _CRON_TAG in s or ("--job daily" in s and "cron.log" in s)


def _read_crontab_safe():
    code, out, err = _run_cron(["crontab", "-l"])
    if code == 0:
        return True, out, ""
    msg = (err or out).strip()
    if "no crontab" in msg.lower():
        return True, "", ""
    return False, "", msg or f"crontab -l 退出码 {code}"


def register_cron(time_str=None, exe=None):
    """把 cron_line 幂等地写进当前用户的 crontab（替换已有同类条目，不重复追加）"""
    line = cron_line(time_str, exe)
    ok, current, err_msg = _read_crontab_safe()
    if not ok:
        return False, err_msg
    lines = [ln for ln in current.splitlines() if ln.strip()]
    existing = [ln for ln in lines if _is_our_cron_line(ln)]
    if existing == [line]:
        cfg.set_daily_time(normalize_time(time_str or cfg.DAILY_TIME))
        return True, "已存在，无需重复安装"
    kept = [ln for ln in lines if not _is_our_cron_line(ln)]
    kept.append(line)
    new = "\n".join(kept) + "\n"
    code, _out, err = _run_cron(["crontab", "-"], input_text=new)
    if code == 0:
        try:
            cfg.set_daily_time(normalize_time(time_str or cfg.DAILY_TIME))
        except Exception as e:
            # E-49：计划任务已装好但时间没写回配置，下次「查询」会显示旧时间
            print(f"[计划任务] 回写 DAILY_TIME 失败: {e}")
        return True, "已写入 crontab"
    return False, err.strip() or f"crontab 退出码 {code}"


def delete_cron(time_str=None, exe=None):
    ok, current, err_msg = _read_crontab_safe()
    if not ok:
        return False, err_msg
    lines = [ln for ln in current.splitlines() if ln.strip()]
    kept = [ln for ln in lines if not _is_our_cron_line(ln)]
    if len(kept) == len(lines):
        return True, "未找到对应条目"
    new = ("\n".join(kept) + "\n") if kept else ""
    code, _out, err = _run_cron(["crontab", "-"], input_text=new)
    return code == 0, ("已移除" if code == 0 else err.strip())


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
    b = backend()
    if b == "cron":
        return register_cron(time_str)
    if b != "schtasks":
        return False, "当前平台不支持计划任务"
    code, out, err = _run(build_create_args(time_str))
    msg = (out or err).strip()
    if code == 0:
        try:
            cfg.set_daily_time(normalize_time(time_str or cfg.DAILY_TIME))
        except Exception as e:
            # E-49：计划任务已装好但时间没写回配置，下次「查询」会显示旧时间
            print(f"[计划任务] 回写 DAILY_TIME 失败: {e}")
    return code == 0, msg or ("成功" if code == 0 else f"schtasks 退出码 {code}")


def delete():
    b = backend()
    if b == "cron":
        return delete_cron()
    if b != "schtasks":
        return False, "当前平台不支持计划任务"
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
    info = {"supported": supported(), "backend": backend(), "registered": False,
            "fields": {}, "stale": False, "exe": paths.exe_path(),
            "daily_time": cfg.DAILY_TIME, "name": TASK_NAME, "last_log": _last_log(),
            "hint": install_hint()}
    if backend() == "cron":
        code, out, _err = _run_cron(["crontab", "-l"])
        line = cron_line()
        lines = (out or "").splitlines() if code == 0 else []
        matched = [ln.strip() for ln in lines if _is_our_cron_line(ln)]
        info["registered"] = bool(matched)
        info["stale"] = bool(matched) and (matched[0] != line.strip())
        info["command"] = matched[0] if matched else line
        if info["registered"]:
            info["fields"] = {"start_time": cfg.DAILY_TIME, "schedule": "Weekly (Mon-Fri)",
                              "task_to_run": info["command"]}
        return info
    if backend() != "schtasks":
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
