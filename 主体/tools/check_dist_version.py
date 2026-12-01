"""E-45：校验 web/dist/version.json 的 sha 没有落伍。

dist 是在提交「之前」构建的，所以 version.json 记录的是父提交；规则：
  1. sha 必须是 HEAD 的祖先（对象存在且能在历史里找到）；
  2. 与 HEAD 的距离不得超过 --max-lag 个提交（默认 1，即「本次构建」）；
  3. 若工作区有未提交的 web/src 改动，默认跳过；传入 --strict 时直接失败。

用法：python tools/check_dist_version.py [--max-lag 1] [--strict]
"""
import argparse
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSION_FILE = os.path.join(ROOT, "web", "dist", "version.json")


def _git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-lag", type=int, default=1)
    ap.add_argument("--strict", action="store_true", help="web/src 有未提交改动时也失败（供 CI 使用）")
    a = ap.parse_args()

    if not os.path.isfile(VERSION_FILE):
        print("dist/version.json 不存在：先跑 npm run build")
        return 1
    with open(VERSION_FILE, "r", encoding="utf-8") as f:
        sha = str(json.load(f).get("sha", "")).strip()
    if not sha:
        print("dist/version.json 缺少 sha 字段")
        return 1

    dirty = _git("status", "--porcelain", "--", "web/src").stdout.strip()
    if dirty:
        if a.strict:
            print("dist 版本校验失败（--strict）：web/src 有未提交改动，请先提交或重新构建")
            return 1
        print("dist 版本校验跳过：web/src 有未提交改动")
        return 0

    head_full = _git("rev-parse", "--verify", "HEAD").stdout.strip()
    head = _git("rev-parse", "--short", "HEAD").stdout.strip()
    sha_r = _git("rev-parse", "--verify", f"{sha}^{{commit}}")
    if sha_r.returncode != 0:
        shallow = _git("rev-parse", "--is-shallow-repository").stdout.strip()
        if shallow == "true":
            print(f"dist 版本校验失败：当前是浅克隆，缺少提交 {sha}（请在 checkout 中配置 fetch-depth: 0）")
        else:
            print(f"dist/version.json 的 sha {sha} 在仓库历史中不存在：dist 与源码不同步")
        return 1
    sha_full = sha_r.stdout.strip()
    if sha_full == head_full:
        print(f"dist 版本 = HEAD ({head})")
        return 0

    if _git("merge-base", "--is-ancestor", sha_full, "HEAD").returncode != 0:
        print(f"dist/version.json 的 sha {sha} 不是 HEAD({head}) 的祖先：dist 与源码不同步")
        return 1
    lag = int(_git("rev-list", "--count", f"{sha_full}..HEAD").stdout.strip() or 0)
    if lag > a.max_lag:
        print(f"dist 落后 {lag} 个提交（sha={sha}，HEAD={head}）：重新 npm run build 并提交 dist")
        return 1
    print(f"dist 版本 = {sha}（落后 HEAD {lag} 个提交，可接受）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
