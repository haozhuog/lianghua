"""E-01 ~ E-06 回归测试：备份保护/路径/链接逃逸、打包隔离、Host+CSRF 防护、清缓存保 server.port。"""
import importlib.util
import io
import json
import os
import sys
import tarfile

import pytest

from core import backup as bk
from server import job
from server.api.backup import _safe_name
from server.app import write_port_file


def _load_build_module():
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "packaging", "build.py")
    spec = importlib.util.spec_from_file_location("quant_pkg_build", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


pkg_build = _load_build_module()


def test_e01_backup_protects_secrets_port_and_frozen_exe(home, monkeypatch):
    monkeypatch.setattr(bk, "self_rel", lambda: None)
    (home / "main_body").mkdir(exist_ok=True)
    (home / "main_body" / "code.py").write_text("v=1\n", encoding="utf-8")
    (home / "config" / "secret.json").write_text('{"PUSHPLUS_TOKEN":"old-tok"}', encoding="utf-8")
    (home / "config" / "app_config.json").write_text('{"port":8765}', encoding="utf-8")
    (home / "data" / "cache" / "server.port").write_text('{"port":8765}', encoding="utf-8")
    (home / "量化面板.exe").write_bytes(b"old-exe")

    # 1) 非冻结态创建快照后，把本地凭据/配置/端口/主程序改为新值
    snap = bk.make_backup("含配置旧版", log=lambda *_: None)
    (home / "main_body" / "code.py").write_text("v=2\n", encoding="utf-8")
    (home / "config" / "secret.json").write_text('{"PUSHPLUS_TOKEN":"live-tok"}', encoding="utf-8")
    (home / "config" / "app_config.json").write_text('{"port":9001}', encoding="utf-8")
    (home / "data" / "cache" / "server.port").write_text('{"port":9001}', encoding="utf-8")
    (home / "量化面板.exe").write_bytes(b"running-exe")

    # make_backup 应已跳过 server.port，且冻结态也应跳过 量化面板.exe
    with tarfile.open(snap, "r:gz") as tf:
        names = set(tf.getnames())
    assert "data/cache/server.port" not in names

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(home / "量化面板.exe"))
    snap_frozen = bk.make_backup("冻结态", log=lambda *_: None)
    with tarfile.open(snap_frozen, "r:gz") as tf:
        assert "量化面板.exe" not in set(tf.getnames())

    # 2) 全量回档旧快照（里面有 old-tok / old-exe）不应覆盖受保护文件
    n = bk.restore_snapshot(str(snap), code_only=False, log=lambda *_: None)
    assert n == 1
    assert (home / "main_body" / "code.py").read_text(encoding="utf-8") == "v=1\n"
    assert json.loads((home / "config" / "secret.json").read_text(encoding="utf-8"))["PUSHPLUS_TOKEN"] == "live-tok"
    assert json.loads((home / "config" / "app_config.json").read_text(encoding="utf-8"))["port"] == 9001
    assert json.loads((home / "data" / "cache" / "server.port").read_text(encoding="utf-8"))["port"] == 9001
    assert (home / "量化面板.exe").read_bytes() == b"running-exe"

    # 3) Windows 反斜杠格式传 protect 也能正确匹配
    (home / "main_body" / "code.py").write_text("v=3\n", encoding="utf-8")
    n2 = bk.restore_snapshot(str(snap), code_only=False, log=lambda *_: None,
                             protect={r"main_body\code.py"})
    assert n2 == 0
    assert (home / "main_body" / "code.py").read_text(encoding="utf-8") == "v=3\n"


def test_e02_backup_safe_name_and_job_reject_traversal(home):
    from fastapi import HTTPException
    bdir = home / "归档" / "backup"
    (home / "evil.tar.gz").write_bytes(b"evil")
    (bdir / "20261201_120000_ok.tar.gz").write_bytes(b"ok")

    assert bk.NAME_RE.match("20261201_120000_a\\b.tar.gz") is None
    assert bk.NAME_RE.match("20261201_120000_a/b.tar.gz") is None
    for bad in ("20261201_120000_..\\..\\evil.tar.gz", "20261201_120000_a/b.tar.gz", "../evil.tar.gz"):
        with pytest.raises(HTTPException) as exc:
            _safe_name(bad)
        assert exc.value.status_code == 400

    assert _safe_name("20261201_120000_ok.tar.gz").name == "20261201_120000_ok.tar.gz"

    ctx = job.JobContext()
    with pytest.raises(ValueError, match="非法"):
        job.job_backup_restore(ctx, {"path": str(home / "evil.tar.gz"), "code_only": True})


def test_e03_legacy_tar_extract_blocks_symlink_hardlink_and_traversal(tmp_path):
    def _make_tar_bytes(add_fn):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            add_fn(tf)
        buf.seek(0)
        return buf

    # 符号链接逃逸
    sym_tar = _make_tar_bytes(lambda tf: (
        lambda ti: (setattr(ti, "type", tarfile.SYMTYPE), setattr(ti, "linkname", "/etc/passwd"), tf.addfile(ti))
    )(tarfile.TarInfo("leak")))
    with tarfile.open(fileobj=sym_tar, mode="r:gz") as tf:
        with pytest.raises(RuntimeError, match="成员类型"):
            bk._safe_extract_tar_legacy(tf, tmp_path / "out1")

    # 硬链接逃逸
    lnk_tar = _make_tar_bytes(lambda tf: (
        lambda ti: (setattr(ti, "type", tarfile.LNKTYPE), setattr(ti, "linkname", "/etc/passwd"), tf.addfile(ti))
    )(tarfile.TarInfo("hard")))
    with tarfile.open(fileobj=lnk_tar, mode="r:gz") as tf:
        with pytest.raises(RuntimeError, match="成员类型"):
            bk._safe_extract_tar_legacy(tf, tmp_path / "out2")

    # 路径穿越（含反斜杠）
    trav_tar = _make_tar_bytes(lambda tf: (
        lambda ti: (setattr(ti, "size", 1), tf.addfile(ti, io.BytesIO(b"x")))
    )(tarfile.TarInfo("a\\..\\..\\evil.txt")))
    with tarfile.open(fileobj=trav_tar, mode="r:gz") as tf:
        with pytest.raises(RuntimeError, match="不安全路径"):
            bk._safe_extract_tar_legacy(tf, tmp_path / "out3")

    # 正常普通文件应顺利解压
    ok_tar = _make_tar_bytes(lambda tf: (
        lambda ti: (setattr(ti, "size", 2), tf.addfile(ti, io.BytesIO(b"ok")))
    )(tarfile.TarInfo("dir/file.txt")))
    out4 = tmp_path / "out4"
    out4.mkdir()
    with tarfile.open(fileobj=ok_tar, mode="r:gz") as tf:
        bk._safe_extract_tar_legacy(tf, out4)
    assert (out4 / "dir" / "file.txt").read_bytes() == b"ok"


def test_e04_build_copy_data_excludes_personal_ledgers_and_caches(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    data = root / "data"
    (data / "ETF").mkdir(parents=True)
    (data / "holdings").mkdir(parents=True)
    (data / "ledger").mkdir(parents=True)
    (data / "cache" / "qfq").mkdir(parents=True)
    (data / "cache" / "minute").mkdir(parents=True)
    (root / "config").mkdir(parents=True)

    (data / "ETF" / "510300_沪深300.csv").write_text("ok\n", encoding="utf-8")
    (data / "holdings" / "holdings.json").write_text('{"510300":{}}', encoding="utf-8")
    (data / "holdings" / "closed.json").write_text('{"x":{}}', encoding="utf-8")
    (data / "ledger" / "forward_records.json").write_text('{"signals":{}}', encoding="utf-8")
    (data / "cache" / "last_push.json").write_text('{"watch":[]}', encoding="utf-8")
    (data / "cache" / "forward_records.json").write_text('{}', encoding="utf-8")
    (data / "cache" / "watch_state.json").write_text('{}', encoding="utf-8")
    (data / "cache" / "ui_state.json").write_text('{}', encoding="utf-8")
    (data / "cache" / "history_策略2.json").write_text('{}', encoding="utf-8")
    (data / "cache" / "etf_list_300.json").write_text('[]', encoding="utf-8")
    (data / "cache" / "server.port").write_text('8765', encoding="utf-8")
    (data / "cache" / "qfq" / "510300.csv").write_text('x', encoding="utf-8")
    (root / "config" / "secret.example.json").write_text('{"PUSHPLUS_TOKEN":""}', encoding="utf-8")

    app_dir = tmp_path / "dist_app"
    app_dir.mkdir()
    monkeypatch.setattr(pkg_build, "ROOT", str(root))
    pkg_build.copy_data(str(app_dir))

    assert (app_dir / "data" / "ETF" / "510300_沪深300.csv").is_file()
    assert (app_dir / "config" / "secret.example.json").is_file()
    assert (app_dir / "data" / "holdings").is_dir()
    assert (app_dir / "data" / "ledger").is_dir()
    assert not (app_dir / "data" / "holdings" / "holdings.json").exists()
    assert not (app_dir / "data" / "holdings" / "closed.json").exists()
    assert not (app_dir / "data" / "ledger" / "forward_records.json").exists()
    for fname in ("last_push.json", "forward_records.json", "watch_state.json",
                  "ui_state.json", "history_策略2.json", "etf_list_300.json", "server.port"):
        assert not (app_dir / "data" / "cache" / fname).exists()


def test_e05_local_host_and_csrf_protection(client):
    # 非本机 Host（DNS 重绑定）应被拦截
    assert client.get("/api/health", headers={"Host": "evil.example:8765"}).status_code == 403
    assert client.get("/api/health", headers={"Host": "127.0.0.1:8765"}).status_code == 200
    assert client.get("/api/health", headers={"Host": "localhost:8765"}).status_code == 200
    assert client.get("/api/health", headers={"Host": "[::1]:8765"}).status_code == 200

    # 跨站表单 / 跨站 Origin / Sec-Fetch-Site: cross-site / 无 JSON 头写请求均应拒绝
    r_form = client.post(
        "/api/data/clear-cache",
        data={"a": "1"},
        headers={"Host": "127.0.0.1:8765"},
    )
    assert r_form.status_code == 403

    r_origin = client.post(
        "/api/data/clear-cache",
        json={},
        headers={"Host": "127.0.0.1:8765", "Origin": "https://evil.com"},
    )
    assert r_origin.status_code == 403

    r_null_origin = client.post(
        "/api/data/clear-cache",
        json={},
        headers={"Host": "127.0.0.1:8765", "Origin": "null"},
    )
    assert r_null_origin.status_code == 403

    r_sec = client.post(
        "/api/data/clear-cache",
        json={},
        headers={"Host": "127.0.0.1:8765", "Sec-Fetch-Site": "cross-site"},
    )
    assert r_sec.status_code == 403

    r_plain = client.post(
        "/api/data/clear-cache",
        content=b"{}",
        headers={"Host": "127.0.0.1:8765", "Content-Type": "text/plain"},
    )
    assert r_plain.status_code == 403

    r_no_hdr = client.post(
        "/api/data/clear-cache",
        headers={"Host": "127.0.0.1:8765"},
    )
    assert r_no_hdr.status_code == 403

    # Vite 开发代理同本机 Origin + JSON 头 + 正确 token 才允许通过（E-55）
    r_ok = client.post(
        "/api/holdings/buy",
        json={"code": "512670", "price": 1.2, "shares": 100},
        headers={
            "Host": "127.0.0.1:8765",
            "Origin": "http://localhost:5173",
            "Sec-Fetch-Site": "same-site",
        },
    )
    assert r_ok.status_code == 200

    # 本机进程伪造同源请求但没有 token：以前会放行，现在必须 403（E-55）
    r_no_token = client.post(
        "/api/holdings/buy",
        json={"code": "512670", "price": 1.2, "shares": 100},
        headers={
            "Host": "127.0.0.1:8765",
            "Origin": "http://localhost:8765",
            "Sec-Fetch-Site": "same-origin",
            "X-CSRF-Token": "wrong-token",
        },
    )
    assert r_no_token.status_code == 403
    assert "CSRF" in r_no_token.json()["detail"]

    # token 由 /api/csrf 下发且与 app.state 一致
    issued = client.get("/api/csrf").json()["csrf"]
    assert issued and issued == client.app.state.csrf_token


def test_e06_clear_cache_preserves_server_port(home):
    p = write_port_file(8765)
    assert p and os.path.isfile(p)

    cache = home / "data" / "cache"
    (cache / "last_push.json").write_text("{}", encoding="utf-8")
    (cache / "forward_records.json").write_text("{}", encoding="utf-8")
    (cache / "qfq").mkdir(exist_ok=True)
    (cache / "qfq" / "510300.csv").write_text("x", encoding="utf-8")

    ctx = job.JobContext()
    job.job_clear_cache(ctx, {})
    assert ctx.results[-1]["ok"] is True
    assert (cache / "server.port").is_file()
    assert (cache / "forward_records.json").is_file()
    assert not (cache / "last_push.json").exists()
    assert not (cache / "qfq").exists()

    # 同步校验 操控面板/程序工具/清空缓存.py 的 _clear_cache
    import importlib.util
    tool_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "操控面板", "程序工具", "清空缓存.py")
    spec = importlib.util.spec_from_file_location("clear_cache_tool", tool_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    (cache / "tmp_junk.json").write_text("1", encoding="utf-8")
    mod._clear_cache(str(cache))
    assert (cache / "server.port").is_file()
    assert not (cache / "tmp_junk.json").exists()
