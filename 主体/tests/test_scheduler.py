import sys

import pytest

from server import scheduler


def test_normalize_time():
    assert scheduler.normalize_time("9:05") == "09:05"
    assert scheduler.normalize_time(" 15:40 ") == "15:40"
    for bad in ("", "25:00", "12:60", "abc", "12"):
        with pytest.raises(ValueError):
            scheduler.normalize_time(bad)


def test_build_create_args_without_execution(monkeypatch):
    monkeypatch.setattr(scheduler.cfg, "DAILY_TIME", "15:40")
    args = scheduler.build_create_args("16:30", exe=r"C:\量化面板\量化面板.exe")
    assert args[0] == "schtasks" and "/Create" in args and "/F" in args
    assert args[args.index("/TN") + 1] == scheduler.TASK_NAME == "QuantPanel-Daily"
    assert args[args.index("/ST") + 1] == "16:30"
    assert args[args.index("/D") + 1] == "MON,TUE,WED,THU,FRI"
    tr = args[args.index("/TR") + 1]
    assert tr.startswith('"') and tr.endswith('--job daily')
    d = scheduler.build_delete_args()
    assert d[0] == "schtasks" and "/Delete" in d and d[d.index("/TN") + 1] == scheduler.TASK_NAME


def test_daily_command_shapes(monkeypatch):
    monkeypatch.setattr(scheduler.paths, "is_frozen", lambda: True)
    assert scheduler.daily_command(r"C:\app\量化面板.exe") == '"C:\\app\\量化面板.exe" --job daily'
    monkeypatch.setattr(scheduler.paths, "is_frozen", lambda: False)
    dev = scheduler.daily_command(sys.executable)
    assert dev.startswith(f'"{sys.executable}"') and dev.endswith("desktop.py\" --job daily")


def test_parse_query_zh_and_en():
    zh = ("任务名: \\QuantPanel-Daily\r\n下次运行时间: 2026/12/1 15:40:00\r\n状态: 准备就绪\r\n"
          "要运行的任务: C:\\a\\量化面板.exe --job daily")
    f = scheduler.parse_query(zh)
    assert f["下次运行时间"].startswith("2026/12/1") and f["状态"] == "准备就绪"
    en = "TaskName: \\QuantPanel-Daily\nNext Run Time: 12/1/2026 3:40:00 PM\nStatus: Ready\n"
    f2 = scheduler.parse_query(en)
    assert f2["Next Run Time"].endswith("PM") and f2["Status"] == "Ready"


def test_query_on_unsupported_platform_returns_defaults(monkeypatch):
    # E-60：Linux/macOS 现在走 cron，只有未知平台才是不支持
    monkeypatch.setattr(scheduler.sys, "platform", "plan9")
    q = scheduler.query()
    assert q["supported"] is False and q["registered"] is False
    assert q["name"] == "QuantPanel-Daily" and "daily_time" in q
    assert q["backend"] is None


def test_cron_backend_line_and_hint(monkeypatch):
    # E-60：非 Windows 给出 crontab 一行 + 安装命令，/RL LIMITED 在 schtasks 参数里
    monkeypatch.setattr(scheduler.sys, "platform", "linux")
    assert scheduler.backend() == "cron" and scheduler.supported() is True
    line = scheduler.cron_line("15:45")
    assert line.startswith("45 15 * * 1-5 ") and "--job daily" in line
    hint = scheduler.install_hint("15:45")
    assert hint["backend"] == "cron" and hint["commands"]
    args = scheduler.build_create_args("15:45")
    assert "/RL" in args and args[args.index("/RL") + 1] == "LIMITED"


def test_scheduler_api_on_linux(client, monkeypatch):
    monkeypatch.setattr(scheduler, "supported", lambda: False)
    assert client.get("/api/scheduler").status_code == 200
    assert client.post("/api/scheduler", json={"time": "15:40"}).status_code == 400
    assert client.delete("/api/scheduler", headers={"Content-Type": "application/json"}).status_code == 400
