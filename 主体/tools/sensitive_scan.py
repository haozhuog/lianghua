"""E-54：敏感串扫描（CI 与本地手查共用）

用法：python tools/sensitive_scan.py [--rev HEAD] [--staged] [--working] [--all]
  默认扫 --rev HEAD 的全仓树（从 git 仓库根目录扫描，不因在子目录执行漏文件）。
"""
import argparse
import os
import re
import subprocess
import sys

PATTERNS = [
    ("ssh 私钥路径", re.compile(r"ssh\s+-i\s+[~\w./-]*\.ssh")),
    ("内网 IP", re.compile(r"(?<![\d.^v~=<>])(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}(?![\d.])")),
    ("明文口令赋值", re.compile(r"(?:password|passwd|token|secret|api_key)\s*=\s*[\"'][^\"']{8,}[\"']", re.I)),
    ("私钥块", re.compile(r"-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----")),
    ("部署记录拓扑", re.compile(r"py_envs_" + r"备份_\d{8}")),
]
SKIP_SUFFIX = (".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff", ".woff2", ".ttf", ".zip", ".gz", ".exe")


def _repo_root():
    return subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()


def _scan_text(name, text, hits):
    if os.path.basename(name) == "部署记录" + ".md":
        hits.append((name, 1, "部署记录拓扑"))
    for label, rx in PATTERNS:
        for m in rx.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            hits.append((name, line, label))


def scan_tree(rev):
    root = _repo_root()
    entries = subprocess.run(
        ["git", "-c", "core.quotePath=false", "ls-tree", "-r", "--full-tree", "-z", rev],
        cwd=root, capture_output=True, check=True,
    ).stdout.split(b"\x00")
    hits = []
    for raw_entry in entries:
        if not raw_entry:
            continue
        entry = raw_entry.decode("utf-8", "surrogateescape")
        meta, _, name = entry.partition("\t")
        if not name or " blob " not in meta:
            continue
        if name.lower().endswith(SKIP_SUFFIX):
            continue
        blob = subprocess.run(
            ["git", "-c", "core.quotePath=false", "show", f"{rev}:{name}"],
            cwd=root, capture_output=True, check=True,
        ).stdout
        _scan_text(name, blob.decode("utf-8", "ignore"), hits)
    return hits


def scan_working(staged_only=False):
    root = _repo_root()
    args = (["git", "-c", "core.quotePath=false", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"]
            if staged_only else
            ["git", "-c", "core.quotePath=false", "ls-files", "-co", "--exclude-standard", "-z"])
    names = subprocess.run(args, cwd=root, capture_output=True, check=True).stdout.split(b"\x00")
    hits = []
    for raw_name in names:
        if not raw_name:
            continue
        name = raw_name.decode("utf-8", "surrogateescape")
        if not name or name.lower().endswith(SKIP_SUFFIX):
            continue
        if staged_only:
            blob = subprocess.run(
                ["git", "-c", "core.quotePath=false", "show", f":{name}"],
                cwd=root, capture_output=True, check=True,
            ).stdout
        else:
            p = os.path.join(root, name)
            if not os.path.isfile(p):
                continue
            with open(p, "rb") as f:
                blob = f.read()
        _scan_text(name, blob.decode("utf-8", "ignore"), hits)
    return hits


def scan_history():
    root = _repo_root()
    objs = subprocess.run(["git", "rev-list", "--objects", "--all"],
                          cwd=root, capture_output=True, text=True, check=True).stdout.splitlines()
    shas = {line.split()[0] for line in objs if line.strip()}
    hits = []
    for sha in shas:
        data = subprocess.run(["git", "cat-file", "-p", sha], cwd=root, capture_output=True).stdout
        text = data.decode("utf-8", "ignore")
        for label, rx in PATTERNS:
            if rx.search(text):
                hits.append((sha[:12], 0, label))
    return hits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rev", default="HEAD")
    ap.add_argument("--staged", action="store_true", help="扫描暂存区文件")
    ap.add_argument("--working", action="store_true", help="扫描工作区已跟踪及未忽略文件")
    ap.add_argument("--all", action="store_true", help="扫全部历史 blob（慢）")
    a = ap.parse_args()
    if a.all:
        hits = scan_history()
    elif a.staged:
        hits = scan_working(staged_only=True)
    elif a.working:
        hits = scan_working(staged_only=False)
    else:
        hits = scan_tree(a.rev)
    if not hits:
        print("敏感串扫描：未命中")
        return 0
    print(f"敏感串扫描：命中 {len(hits)} 处")
    for name, line, label in hits:
        print(f"  {name}:{line}  [{label}]")
    return 1


if __name__ == "__main__":
    sys.exit(main())
