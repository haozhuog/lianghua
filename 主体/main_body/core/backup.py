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
import tarfile
import tempfile
import time
from pathlib import Path

from config import settings as cfg

SKIP_DIRS = {"venv", "归档", ".backup", "backup", "安装包", "备份",
             "__pycache__", ".git", ".mypy_cache", ".idea",
             # 桌面版 / 前端构建产物
             "_internal", "runtime", "node_modules", "dist", "build", ".pytest_cache"}
NAME_RE = re.compile(r"^(\d{8})_(\d{6})(?:_(.*))?\.tar\.gz$")
KEEP_LATEST = 5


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
    try:
        return json.loads(index_file().read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_index(idx):
    try:
        backup_dir().mkdir(parents=True, exist_ok=True)
        index_file().write_text(json.dumps(idx, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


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
    total = 0
    for _r, _d, _f in os.walk(root):
        _d[:] = [x for x in _d if x not in SKIP_DIRS]
        total += sum(1 for x in _f if not x.endswith(".pyc") and ".bak_" not in x)
    n = 0
    log(f"开始打包 共 {total} 个文件 -> {tmp.name}\n")
    try:
        with tarfile.open(tmp, "w:gz") as tar:
            for r, dirs, files in os.walk(root):
                dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
                for fn in sorted(files):
                    if fn.endswith(".pyc") or ".bak_" in fn:
                        continue
                    p = Path(r) / fn
                    try:
                        tar.add(p, arcname=str(p.relative_to(root)))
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
    protect：额外的相对路径集合，这些文件回档时不覆盖。"""
    log("回档前先备份当前状态...\n")
    make_backup("回档前自动", log)
    root = app_root()
    protect = {str(p) for p in (protect or ()) if p}
    me = self_rel()
    if me is not None:
        protect.add(str(me))
    n = skipped = 0
    with tempfile.TemporaryDirectory() as tmpd:
        with tarfile.open(path, "r:gz") as tar:
            try:
                tar.extractall(tmpd, filter="data")
            except TypeError:  # Python < 3.12 无 filter 参数
                for m in tar.getmembers():
                    if m.name.startswith("/") or ".." in Path(m.name).parts:
                        raise RuntimeError(f"快照含不安全路径: {m.name}")
                tar.extractall(tmpd)
        tmpd = Path(tmpd)
        for f in sorted(tmpd.rglob("*")):
            if not f.is_file():
                continue
            rel = f.relative_to(tmpd)
            if str(rel) in protect:
                continue
            if code_only and rel.parts and rel.parts[0] == "data":
                skipped += 1
                continue
            dest = root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dest)
            n += 1
    log(f"已还原 {n} 个文件" + (f"，跳过 data/ 下 {skipped} 个" if skipped else "") + "\n")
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
