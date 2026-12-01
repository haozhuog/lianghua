#!/usr/bin/env python3
"""项目全景清单：目录体积、文件类型、代码规模、完整文件树"""
import os, sys, time
from pathlib import Path
from collections import Counter, defaultdict

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = Path(__file__).resolve().parent.parent
EXCLUDE_DIRS = {"venv", ".git", "__pycache__", "归档", ".backup", ".vscode",
                "node_modules", ".idea", ".pytest_cache"}
EXCLUDE_SUFFIX = {".pyc", ".pyo"}


def human(n):
    x = float(n)
    for u in ["B", "K", "M", "G"]:
        if x < 1024:
            return f"{x:.0f}{u}"
        x /= 1024
    return f"{x:.0f}T"


def scan(root):
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS]
        for fn in filenames:
            p = Path(dirpath) / fn
            if p.suffix.lower() in EXCLUDE_SUFFIX:
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            files.append({
                "path": p,
                "rel": str(p.relative_to(root)),
                "size": st.st_size,
                "mtime": st.st_mtime,
                "suffix": p.suffix.lower() or "(无扩展名)",
            })
    return files


def py_stats(p):
    """返回 (行数, 函数数, 类数)"""
    try:
        text = p.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return 0, 0, 0
    lines = text.count("\n") + 1
    funcs = sum(1 for ln in text.splitlines()
                if ln.lstrip().startswith("def "))
    classes = sum(1 for ln in text.splitlines()
                  if ln.lstrip().startswith("class "))
    return lines, funcs, classes


def main():
    print("=" * 70)
    print("项目全景清单")
    print(f"根目录: {ROOT}")
    print(f"生成于: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 70)

    if not ROOT.is_dir():
        print(f"❌ 目录不存在: {ROOT}")
        return 1

    files = scan(ROOT)
    if not files:
        print("没有找到文件")
        return 1

    total_size = sum(f["size"] for f in files)

    # ---------- 1. 顶层目录体积 ----------
    print("\n【1】顶层目录体积（已排除 VSCode启动/runtime）")
    print(f"{'目录':<24}{'大小':>10}{'文件数':>10}")
    print("-" * 46)
    buckets = defaultdict(lambda: {"size": 0, "n": 0})
    for f in files:
        top = f["rel"].split(os.sep)[0] if os.sep in f["rel"] else "(根目录文件)"
        buckets[top]["size"] += f["size"]
        buckets[top]["n"] += 1
    for name, d in sorted(buckets.items(), key=lambda kv: -kv[1]["size"]):
        print(f"{name:<24}{human(d['size']):>10}{d['n']:>10}")
    print("-" * 46)
    print(f"{'合计':<24}{human(total_size):>10}{len(files):>10}")

    # 便携运行环境单独提一句（2026-11-30 起没有 venv，改为 VSCode启动/runtime）
    runtime = ROOT.parent / "VSCode启动" / "runtime"
    if runtime.is_dir():
        rs = sum(p.stat().st_size for p in runtime.rglob("*") if p.is_file())
        rn = sum(1 for p in runtime.rglob("*") if p.is_file())
        print(f"（另有便携运行环境 VSCode启动/runtime: {human(rs)}, {rn} 个文件，在 主体/ 之外）")

    # ---------- 2. 文件类型 ----------
    print("\n【2】文件类型分布")
    print(f"{'扩展名':<16}{'数量':>8}{'占用':>12}")
    print("-" * 38)
    by_suffix = defaultdict(lambda: {"n": 0, "size": 0})
    for f in files:
        by_suffix[f["suffix"]]["n"] += 1
        by_suffix[f["suffix"]]["size"] += f["size"]
    for s, d in sorted(by_suffix.items(), key=lambda kv: -kv[1]["n"])[:15]:
        print(f"{s:<16}{d['n']:>8}{human(d['size']):>12}")

    # ---------- 3. 代码文件 ----------
    pys = [f for f in files if f["suffix"] == ".py"]
    print(f"\n【3】Python 代码规模（{len(pys)} 个文件）")
    print(f"{'行数':>7}{'函数':>6}{'类':>5}  {'文件'}  ")
    print("-" * 70)
    rows = []
    tot_lines = 0
    for f in pys:
        ln, nf, nc = py_stats(f["path"])
        tot_lines += ln
        rows.append((ln, nf, nc, f["rel"]))
    for ln, nf, nc, rel in sorted(rows, reverse=True):
        print(f"{ln:>7}{nf:>6}{nc:>5}  {rel}")
    print("-" * 70)
    print(f"{tot_lines:>7} 行 合计")

    # ---------- 4. 数据目录 ----------
    data = ROOT / "data"
    if data.is_dir():
        print("\n【4】data/ 目录详情")
        for sub in sorted(data.iterdir()):
            if not sub.is_dir():
                continue
            fs = list(sub.rglob("*"))
            fs = [p for p in fs if p.is_file()]
            size = sum(p.stat().st_size for p in fs)
            print(f"  {sub.name:<20} {len(fs):>6} 个文件   {human(size):>8}")
            # 每个子目录里扩展名分布
            sc = Counter(p.suffix.lower() for p in fs)
            if sc:
                print(f"     └─ {dict(sc.most_common(5))}")

    # ---------- 5. 最近修改 ----------
    print("\n【5】最近修改的 15 个文件")
    print("-" * 70)
    for f in sorted(files, key=lambda x: -x["mtime"])[:15]:
        ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(f["mtime"]))
        print(f"  {ts}  {human(f['size']):>7}  {f['rel']}")

    # ---------- 6. 完整文件树 ----------
    print("\n【6】完整文件树（排除 venv / __pycache__）")
    print("-" * 70)
    MAX_PER_DIR = 8

    def walk(d, prefix="", depth=0):
        if depth > 4:
            return
        try:
            entries = sorted(d.iterdir(), key=lambda p: (p.is_file(), p.name))
        except PermissionError:
            return
        entries = [e for e in entries if e.name not in EXCLUDE_DIRS]
        dirs = [e for e in entries if e.is_dir()]
        fs = [e for e in entries if e.is_file()
              and e.suffix.lower() not in EXCLUDE_SUFFIX]
        for sub in dirs:
            print(f"{prefix}├── {sub.name}/")
            walk(sub, prefix + "│   ", depth + 1)
        shown = fs[:MAX_PER_DIR]
        for f in shown:
            try:
                sz = human(f.stat().st_size)
            except OSError:
                sz = "?"
            print(f"{prefix}├── {f.name}  ({sz})")
        if len(fs) > MAX_PER_DIR:
            print(f"{prefix}└── ... 还有 {len(fs) - MAX_PER_DIR} 个文件")

    walk(ROOT)
    print("=" * 70)
    return 0


if __name__ == "__main__":
    sys.exit(main())
