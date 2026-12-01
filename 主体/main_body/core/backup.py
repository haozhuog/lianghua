"""
快照备份核心（2026-12-01 从 操控面板/备份面板.py 抽出，供 Tk 面板与 Web 服务共用）

快照 = 整个应用根目录（cfg.BASE_DIR）打包为 tar.gz，放在 <app_home>/归档/backup/，
先写 .part 再改名，避免半成品被当成有效快照。
打包时跳过 venv/归档/运行时/构建产物等目录；冻结版还会跳过 _internal/。
"""
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path, PurePosixPath

from config import settings as cfg

from core.logging_setup import get_logger as _get_logger

_log = _get_logger(__name__)

SKIP_DIRS = {"venv", "归档", ".backup", "backup", "安装包", "备份",
             "__pycache__", ".git", ".mypy_cache", ".idea",
             # 桌面版 / 前端构建产物
             "_internal", "runtime", "node_modules", "dist", "build", ".pytest_cache"}
SKIP_FILES = {"server.port", ".job.lock", ".write_test", "crash.log", "job_console.log"}
DEFAULT_PROTECT = frozenset({
    "config/secret.json",
    "config/app_config.json",
    "data/cache/server.port",
    "main_body/config/secret.json",
    "量化面板.exe",
})
NAME_RE = re.compile(r"^(\d{8})_(\d{6})(?:_([^/\\\x00]+))?\.tar\.gz$")
KEEP_LATEST = 5


def _norm_rel(p):
    """把相对路径规范为 POSIX 风格（跨平台与 DEFAULT_PROTECT / protect 对齐）。"""
    s = str(p).replace("\\", "/").strip()
    while s.startswith("./"):
        s = s[2:]
    return PurePosixPath(s).as_posix() if s else ""


def _frozen_exe_rel():
    """冻结运行时主程序相对 app_root 的 POSIX 路径；非冻结态返回 None。"""
    if not getattr(sys, "frozen", False):
        return None
    try:
        return Path(sys.executable).resolve().relative_to(app_root().resolve()).as_posix()
    except ValueError:
        return None


def _should_skip_backup_file(rel_posix, filename, frozen_exe=None):
    if filename in SKIP_FILES or filename.endswith((".pyc", ".tmp", ".part")) or ".bak_" in filename:
        return True
    if frozen_exe and rel_posix == frozen_exe:
        return True
    if getattr(sys, "frozen", False) and rel_posix == "量化面板.exe":
        return True
    return False


def _safe_extract_tar_legacy(tar, tmpd):
    """Python < 3.12 无 filter='data' 时的严格安全解压：拦截链接逃逸与绝对/越界路径。"""
    tmp_root = Path(tmpd).resolve()
    safe_members = []
    for m in tar.getmembers():
        if m.issym() or m.islnk() or m.isdev() or m.ischr() or m.isblk() or m.isfifo():
            raise RuntimeError(f"快照含不安全成员类型: {m.name}")
        raw = m.name.replace("\\", "/")
        parts = PurePosixPath(raw).parts
        if not raw or raw.startswith("/") or (len(raw) >= 2 and raw[1] == ":") or ".." in parts:
            raise RuntimeError(f"快照含不安全路径: {m.name}")
        dest = (tmp_root / raw).resolve()
        if dest != tmp_root and tmp_root not in dest.parents:
            raise RuntimeError(f"快照路径越界: {m.name}")
        if not (m.isfile() or m.isdir()):
            raise RuntimeError(f"快照含未知成员类型: {m.name}")
        m.mode = m.mode & 0o777
        safe_members.append(m)
    tar.extractall(tmpd, members=safe_members)


def app_root():
    return Path(cfg.BASE_DIR)


def backup_dir():
    return Path(cfg.BACKUP_DIR)


def index_file():
    return backup_dir() / ".index.json"


def self_rel():
    """本文件相对应用根目录的路径（回档时不覆盖自己）；不在根目录下时返回 None。"""
    try:
        return Path(__file__).resolve().relative_to(app_root().resolve())
    except ValueError:
        return None


def fmt_size(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.2f} GB"


def _load_index():
    p = index_file()
    if not p.exists():
        return {}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception as e:
        _log.warning("_load_index 失败 %s: %s", p, e, exc_info=True)
        return {}


def _save_index(idx):
    try:
        from core.atomic_io import atomic_write_json
        atomic_write_json(str(index_file()), idx, indent=1)
    except Exception as e:
        _log.warning("_save_index 失败: %s", e, exc_info=True)


def list_snapshots():
    """返回快照列表（path 为字符串，便于 JSON 序列化）。空备注沉底，同组内最新在上。"""
    idx = _load_index()
    out = []
    bdir = backup_dir()
    if not bdir.is_dir():
        return out
    for p in bdir.glob("*.tar.gz"):
        m = NAME_RE.match(p.name)
        if not m:
            continue
        d, t, note = m.groups()
        try:
            dt = datetime.datetime.strptime(d + t, "%Y%m%d%H%M%S")
        except ValueError:
            continue
        try:
            size = p.stat().st_size
        except OSError:
            size = 0
        out.append({
            "path": str(p), "name": p.name, "dt": dt,
            "date": dt.strftime("%Y-%m-%d"), "time": dt.strftime("%H:%M:%S"),
            "note": note or "", "size": size,
            "files": idx.get(p.name, {}).get("files"),
        })
    out.sort(key=lambda s: s["dt"], reverse=True)
    out.sort(key=lambda s: (s["note"] == "", s["note"]))   # 空备注沉到最后
    return out


def make_backup(note="", log=print):
    """打包整个应用目录（不含 venv/归档/__pycache__/_internal 等），先写 .part 再改名。返回 Path。"""
    root = app_root()
    bdir = backup_dir()
    bdir.mkdir(parents=True, exist_ok=True)
    note = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", note or "").strip("_")[:30]
    while True:
        ts = time.strftime("%Y%m%d_%H%M%S")
        out = bdir / (f"{ts}_{note}.tar.gz" if note else f"{ts}.tar.gz")
        if not out.exists():
            break
        time.sleep(1)
    tmp = out.with_name(out.name + ".part")
    frozen_exe = _frozen_exe_rel()
    total = 0
    for r, _d, _f in os.walk(root):
        _d[:] = [x for x in _d if x not in SKIP_DIRS]
        r_path = Path(r)
        for fn in _f:
            rel_posix = r_path.relative_to(root).joinpath(fn).as_posix()
            if not _should_skip_backup_file(rel_posix, fn, frozen_exe):
                total += 1
    n = 0
    log(f"开始打包 共 {total} 个文件 -> {tmp.name}\n")
    try:
        with tarfile.open(tmp, "w:gz") as tar:
            for r, dirs, files in os.walk(root):
                dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
                r_path = Path(r)
                for fn in sorted(files):
                    p = r_path / fn
                    rel_posix = p.relative_to(root).as_posix()
                    if _should_skip_backup_file(rel_posix, fn, frozen_exe):
                        continue
                    try:
                        tar.add(p, arcname=rel_posix)
                    except (FileNotFoundError, PermissionError) as e:
                        log(f"\n  跳过 {p.name}: {e}")
                        continue
                    n += 1
                    if n % 20 == 0 or n == total:
                        pct = 100 * n / total if total else 100
                        log(f"\r  已打包 {n}/{total} ({pct:.0f}%)")
        log("\n")
        tmp.rename(out)
    except (Exception, KeyboardInterrupt):
        tmp.unlink(missing_ok=True)
        log(f"\n打包中断，已清理临时文件 {tmp.name}\n")
        raise
    idx = _load_index()
    idx[out.name] = {"files": n}
    _save_index(idx)
    log(f"已备份 {n} 个文件 -> {out.name}  ({fmt_size(out.stat().st_size)})\n")
    return out


def view_snapshot(path, log=print):
    """把快照结构打印出来，返回 {name, files, groups:[{top, count, size}], code:[{name, size}]}。"""
    with tarfile.open(path, "r:gz") as tar:
        members = [m for m in tar.getmembers() if m.isfile()]
    groups = {}
    for m in members:
        top = m.name.split("/", 1)[0] if "/" in m.name else "(根目录)"
        g = groups.setdefault(top, [0, 0])
        g[0] += 1
        g[1] += m.size
    name = Path(path).name
    log(f"{name}\n共 {len(members)} 个文件\n")
    for top, (n, size) in sorted(groups.items()):
        log(f"  {top:<16} {n:>5} 个  {fmt_size(size)}\n")
    code = sorted((m for m in members
                   if m.name.endswith((".py", ".json")) and not m.name.startswith("data/")),
                  key=lambda x: x.name)
    if code:
        log("代码与配置：\n")
        for m in code:
            log(f"  {m.name}  {fmt_size(m.size)}\n")
    idx = _load_index()
    idx.setdefault(name, {})["files"] = len(members)
    _save_index(idx)
    return {
        "name": name, "files": len(members),
        "groups": [{"top": t, "count": n, "size": s} for t, (n, s) in sorted(groups.items())],
        "code": [{"name": m.name, "size": m.size} for m in code],
    }


def restore_snapshot(path, code_only, log=print, protect=None):
    """先自动备份当前状态，再解压到临时目录逐个覆盖；code_only 时跳过 data/。
    默认保护 DEFAULT_PROTECT（凭据/配置/端口锁/冻结主程序）与自身脚本；protect 可传额外受保护相对路径。"""
    log("回档前先备份当前状态...\n")
    make_backup("回档前自动", log)
    root = app_root()
    protect_set = set(DEFAULT_PROTECT)
    for p in (protect or ()):
        np = _norm_rel(p)
        if np:
            protect_set.add(np)
    me = self_rel()
    if me is not None:
        protect_set.add(me.as_posix())
    frozen_exe = _frozen_exe_rel()
    if frozen_exe is not None:
        protect_set.add(frozen_exe)
    n = skipped = protected_skipped = 0
    with tempfile.TemporaryDirectory() as tmpd:
        with tarfile.open(path, "r:gz") as tar:
            try:
                tar.extractall(tmpd, filter="data")
            except TypeError:  # Python < 3.12 无 filter 参数
                _safe_extract_tar_legacy(tar, tmpd)
        tmpd = Path(tmpd)
        for f in sorted(tmpd.rglob("*")):
            if not f.is_file():
                continue
            rel = f.relative_to(tmpd)
            rel_posix = rel.as_posix()
            if rel_posix in protect_set:
                protected_skipped += 1
                continue
            if code_only and rel.parts and rel.parts[0] == "data":
                skipped += 1
                continue
            dest = root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dest)
            n += 1
    extra = []
    if skipped:
        extra.append(f"跳过 data/ 下 {skipped} 个")
    if protected_skipped:
        extra.append(f"跳过受保护文件 {protected_skipped} 个")
    suffix = "，" + "，".join(extra) if extra else ""
    log(f"已还原 {n} 个文件{suffix}\n")
    log("回档前的状态已存为「回档前自动」快照，回错了可以再回档一次撤销。\n")
    return n


def delete_snapshots(paths):
    """只允许删 归档/backup/ 直接子级中的快照，返回删除数量。"""
    idx = _load_index()
    n = 0
    bdir = backup_dir().resolve()
    for p in paths:
        p = Path(p)
        if p.resolve().parent != bdir or not NAME_RE.match(p.name):
            continue
        try:
            p.unlink()
            n += 1
        except FileNotFoundError:
            pass
        idx.pop(p.name, None)
    _save_index(idx)
    return n


def prune_snapshots(keep=KEEP_LATEST, log=print):
    """只保留最新 keep 份快照，返回清理数量。"""
    keep = max(1, int(keep or KEEP_LATEST))
    snaps = sorted(list_snapshots(), key=lambda s: s["dt"], reverse=True)
    if len(snaps) <= keep:
        return 0
    try:
        n = delete_snapshots([s["path"] for s in snaps[keep:]])
    except Exception as e:
        log(f"清理旧快照失败: {e}\n")
        return 0
    if n:
        log(f"已清理 {n} 份旧快照（保留最近 {keep} 份）\n")
    return n


# ==================== Git（可选：PATH 或随包 runtime/git）====================

def find_git():
    """找 git：PATH → <app_home>/runtime/git/cmd/git.exe → <app_home>/../VSCode启动/runtime/git/cmd/git.exe。"""
    w = shutil.which("git")
    if w:
        return w
    home = app_root()
    for c in (home / "runtime" / "git" / "cmd" / "git.exe",
              home.parent / "VSCode启动" / "runtime" / "git" / "cmd" / "git.exe"):
        try:
            if c.is_file():
                return str(c)
        except OSError:
            continue
    return None


def run_git(*args, cwd=None):
    """执行 git 命令，返回 (returncode, stdout, stderr)；找不到 git 时 returncode=127。"""
    git = find_git()
    if not git:
        return 127, "", "未找到 git：可安装到 PATH，或放到 <程序目录>/runtime/git/"
    try:
        r = subprocess.run([git] + list(args), cwd=str(cwd or app_root()),
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=30)
        return r.returncode, r.stdout, r.stderr
    except Exception as e:
        return 1, "", str(e)
