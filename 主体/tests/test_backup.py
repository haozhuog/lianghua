import os
import tarfile

from config import settings as cfg
from core import backup as bk
from tests.conftest import make_csv  # noqa: F401
from tests.test_tasks import wait_terminal


def _seed(home):
    (home / "main_body").mkdir()
    (home / "main_body" / "a.py").write_text("print(1)\n", encoding="utf-8")
    (home / "data" / "ETF").mkdir(parents=True, exist_ok=True)
    (home / "data" / "ETF" / "x.csv").write_text("1,2,3\n", encoding="utf-8")
    (home / "runtime").mkdir()
    (home / "runtime" / "big.bin").write_bytes(b"0" * 1024)


def test_backup_list_create_view_restore_delete(home, monkeypatch):
    monkeypatch.setattr(bk, "self_rel", lambda: None)
    _seed(home)
    assert bk.list_snapshots() == []

    logs = []
    p = bk.make_backup("单测", log=logs.append)
    assert p.is_file() and p.parent == home / "归档" / "backup"
    assert bk.NAME_RE.match(p.name) and "单测" in p.name
    snaps = bk.list_snapshots()
    assert len(snaps) == 1 and snaps[0]["files"] == 2 and snaps[0]["note"] == "单测"
    assert isinstance(snaps[0]["path"], str)

    with tarfile.open(p) as tf:
        names = tf.getnames()
    assert not any("runtime" in n for n in names) and not any("归档" in n for n in names)
    assert any(c["name"].endswith("a.py") for c in bk.view_snapshot(str(p), log=lambda *_: None)["code"])

    (home / "main_body" / "a.py").write_text("print(2)\n", encoding="utf-8")
    os.remove(home / "data" / "ETF" / "x.csv")
    assert bk.restore_snapshot(str(p), code_only=False, log=lambda *_: None) == 2
    assert (home / "main_body" / "a.py").read_text(encoding="utf-8") == "print(1)\n"
    assert (home / "data" / "ETF" / "x.csv").exists()
    assert len(bk.list_snapshots()) == 2  # 回档前自动快照

    (home / "data" / "ETF" / "x.csv").write_text("changed\n", encoding="utf-8")
    bk.restore_snapshot(str(p), code_only=True, log=lambda *_: None)
    assert (home / "data" / "ETF" / "x.csv").read_text(encoding="utf-8") == "changed\n"
    assert len(bk.list_snapshots()) == 3

    assert bk.delete_snapshots([home / "main_body" / "a.py"]) == 0
    assert bk.delete_snapshots([bk.list_snapshots()[0]["path"]]) == 1
    assert len(bk.list_snapshots()) == 2


def test_backup_api_crud(client, home, monkeypatch):
    monkeypatch.setattr(bk, "self_rel", lambda: None)
    _seed(home)
    r = client.post("/api/backup", json={"note": "api"})
    assert r.status_code == 200, r.text
    wait_terminal(client.app.state.tasks.get(r.json()["id"]))
    snaps = client.get("/api/backup").json()["snapshots"]
    assert len(snaps) == 1
    name = snaps[0]["name"]
    assert client.get(f"/api/backup/{name}").status_code == 200
    assert client.get("/api/backup/..%2Fetc").status_code in (400, 404)
    assert client.post(f"/api/backup/{name}/restore", json={}).status_code == 400
    r = client.post(f"/api/backup/{name}/restore", json={"confirm": True, "code_only": True})
    assert r.status_code == 200, r.text
    wait_terminal(client.app.state.tasks.get(r.json()["id"]))
    assert client.delete(f"/api/backup/{name}", headers={"Content-Type": "application/json"}).status_code == 200
    assert client.delete(f"/api/backup/{name}", headers={"Content-Type": "application/json"}).status_code == 404


def test_prune_snapshots_keeps_latest(home):
    bdir = home / "归档" / "backup"
    bdir.mkdir(parents=True, exist_ok=True)
    for day in range(1, 7):
        (bdir / f"202601{day:02d}_120000.tar.gz").write_bytes(b"x")
    assert bk.prune_snapshots(log=lambda *_a: None) == 1
    names = {p.name for p in bdir.glob("*.tar.gz")}
    assert len(names) == 5
    assert "20260101_120000.tar.gz" not in names


def test_backup_job_prunes_old_snapshots(client, home, monkeypatch):
    monkeypatch.setattr(bk, "self_rel", lambda: None)
    _seed(home)
    bdir = home / "归档" / "backup"
    bdir.mkdir(parents=True, exist_ok=True)
    for day in range(1, 7):
        (bdir / f"202601{day:02d}_120000.tar.gz").write_bytes(b"x")

    r = client.post("/api/backup", json={"note": "自动保留"})
    assert r.status_code == 200, r.text
    task = wait_terminal(client.app.state.tasks.get(r.json()["id"]))
    assert task.state == "done"

    snaps = bk.list_snapshots()
    assert len(snaps) == 5
    names = {s["name"] for s in snaps}
    assert "20260101_120000.tar.gz" not in names
    assert "20260102_120000.tar.gz" not in names
    assert any("自动保留" in name for name in names)


def test_git_status_shape(client):
    d = client.get("/api/git/status").json()
    assert set(d) >= {"available", "path", "branch", "log", "status"}
