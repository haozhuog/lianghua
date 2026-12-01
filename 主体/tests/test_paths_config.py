import json
import os
import pathlib
import subprocess
import sys

from config import app_paths


def test_app_home_env_has_priority(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANT_HOME", str(tmp_path))
    assert os.path.normcase(app_paths.app_home()) == os.path.normcase(str(tmp_path))


def test_app_home_frozen_uses_exe_dir(tmp_path, monkeypatch):
    monkeypatch.delenv("QUANT_HOME", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "量化面板.exe"))
    assert os.path.normcase(app_paths.app_home()) == os.path.normcase(str(tmp_path))


def test_app_home_dev_is_source_root(monkeypatch):
    monkeypatch.delenv("QUANT_HOME", raising=False)
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    h = app_paths.app_home()
    assert os.path.basename(h) == "主体"
    assert os.path.isfile(os.path.join(h, "desktop.py"))


def test_app_config_roundtrip_and_bad_json(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANT_HOME", str(tmp_path))
    assert app_paths.load_app_config()["port"] == 8765
    full = app_paths.save_app_config({"capital": 4500, "theme": "light", "bogus": 1})
    assert full["capital"] == 4500 and "bogus" not in full
    assert app_paths.load_app_config()["theme"] == "light"
    with open(app_paths.config_file(), "w", encoding="utf-8") as f:
        f.write("{not json")
    assert app_paths.load_app_config()["capital"] is None


def test_invalid_port_falls_back_on_import(tmp_path, monkeypatch):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "app_config.json").write_text('{"port": "abc"}', encoding="utf-8")
    monkeypatch.setenv("QUANT_HOME", str(tmp_path))
    assert app_paths.load_app_config()["port"] == 8765

    main_body = pathlib.Path(__file__).resolve().parents[1] / "main_body"
    env = {**os.environ, "QUANT_HOME": str(tmp_path), "PYTHONPATH": str(main_body)}
    cp = subprocess.run(
        [sys.executable, "-c", "from config import settings as s; print(s.DEFAULT_PORT)"],
        cwd=str(main_body), env=env, capture_output=True, text=True, timeout=30)
    assert cp.returncode == 0, cp.stderr
    assert cp.stdout.strip() == "8765"


def test_secret_file_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANT_HOME", str(tmp_path))
    monkeypatch.delenv("QUANT_SECRET", raising=False)
    target = os.path.join(str(tmp_path), "config", "secret.json")
    assert os.path.normcase(app_paths.write_secret({"PUSHPLUS_TOKEN": "abc123"})) == os.path.normcase(target)
    assert os.path.normcase(app_paths.secret_file()) == os.path.normcase(target)
    with open(target, encoding="utf-8") as f:
        assert json.load(f)["PUSHPLUS_TOKEN"] == "abc123"
    assert app_paths.read_secret()["PUSHPLUS_TOKEN"] == "abc123"
    # 都不存在时：默认写入位置 <app_home>/config/secret.json；开发态才回退到旧位置
    os.remove(target)
    legacy = os.path.join(os.path.dirname(app_paths.__file__), "secret.json")
    expected = legacy if os.path.isfile(legacy) else target
    assert os.path.normcase(app_paths.secret_file()) == os.path.normcase(expected)
    monkeypatch.setenv("QUANT_SECRET", str(tmp_path / "env_secret.json"))
    (tmp_path / "env_secret.json").write_text("{}", encoding="utf-8")
    assert os.path.normcase(app_paths.secret_file()) == os.path.normcase(str(tmp_path / "env_secret.json"))


def test_settings_set_capital_persists(tmp_path, monkeypatch):
    from config import settings as cfg
    monkeypatch.setenv("QUANT_HOME", str(tmp_path))
    old = cfg.CAPITAL
    try:
        cfg.set_capital(5000)
        assert cfg.CAPITAL == 5000
        assert app_paths.load_app_config()["capital"] == 5000
    finally:
        cfg.CAPITAL = old
