import json
import os

from config import settings as cfg
from server import services
from tests.conftest import make_csv


def _seed_etf(home):
    d = home / "data" / "ETF"
    make_csv(d / "512670_国防ETF.csv", [
        ("2026-11-20", 1.0, 1.1, 0.9, 1.05, 1000),
        ("2026-11-21", 1.05, 1.2, 1.0, 1.15, 1200),
        ("2026-11-24", 1.15, 1.3, 1.1, 1.25, 900),
    ])
    make_csv(d / "159652_有色ETF.csv", [
        ("2026-11-24", 2.0, 2.1, 1.9, 2.05, 500),
    ])


def test_data_status_scans_fixture_csv(client, home):
    _seed_etf(home)
    services._META.clear()
    r = client.get("/api/data/status")
    assert r.status_code == 200
    d = r.json()
    assert d["count"] == 2
    assert d["latest_date"] == "2026-11-24" and d["oldest_date"] == "2026-11-20"
    codes = {i["code"]: i for i in d["items"]}
    assert codes["512670"]["rows"] == 3 and codes["512670"]["adjusted"] == "hfq"
    assert codes["159652"]["name"] == "有色ETF"
    assert d["etf_dir"] == cfg.ETF_DATA_DIR


def test_kline_endpoint(client, home):
    _seed_etf(home)
    r = client.get("/api/kline?code=512670&days=10")
    assert r.status_code == 200
    k = r.json()
    assert k["code"] == "512670" and len(k["dates"]) == 3
    assert len(k["ma5"]) == 3 and k["close"][-1] == 1.25
    assert client.get("/api/kline?code=000000").status_code == 404


def test_strategy_last_run_from_fixture(client, home):
    last = home / "data" / "cache" / "last_push.json"
    payload = {
        "time": "2026-11-25 20:24:21", "strategy": "策略2 均线反转",
        "senti": 20, "score": 30,
        "watch": [{"code": "512670", "name": "国防ETF", "price": 1.25, "stop_loss": 1.1,
                   "target_price": 1.4, "odds": 1.8, "buy_score": 3,
                   "kline_data": [{"d": "2026-11-24", "o": 1, "h": 1, "l": 1, "c": 1.25}]}],
        "rec": [],
    }
    last.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    r = client.get("/api/strategy/last-run")
    assert r.status_code == 200
    d = r.json()
    assert d["senti"] == 20 and d["score"] == 30
    assert d["watch"][0]["code"] == "512670"
    assert "kline_data" not in d["watch"][0]
    r2 = client.get("/api/strategy/last-run?kline=1")
    assert r2.json()["watch"][0]["kline_data"][0]["c"] == 1.25
    assert services.plan_for("512670")["stop_loss"] == 1.1
    last.unlink()
    assert client.get("/api/strategy/last-run").status_code == 404


def test_holdings_buy_sell_roundtrip(client, home):
    r = client.post("/api/holdings/buy", json={"code": "512670", "price": 1.2, "shares": 2000,
                                                "day": "2026-11-25", "name": "国防ETF"})
    assert r.status_code == 200, r.text
    r = client.get("/api/holdings")
    assert r.status_code == 200
    assert "512670" in r.json()["holdings"]
    r = client.post("/api/holdings/sell", json={"code": "512670", "price": 1.3, "day": "2026-11-26"})
    assert r.status_code == 200, r.text
    d = client.get("/api/holdings").json()
    assert "512670" not in d["holdings"]
    assert any(k.startswith("512670@") for k in d["closed"])


def test_settings_api_roundtrip(client, home, monkeypatch):
    monkeypatch.setattr(cfg, "CAPITAL", cfg.CAPITAL)
    monkeypatch.setattr(cfg, "DAILY_TIME", cfg.DAILY_TIME)
    before = client.get("/api/settings").json()
    r = client.put("/api/settings", json={"capital": 4321, "theme": "light", "port": 9000,
                                           "daily_time": "16:05", "pushplus_token": "tok-1234567890"})
    assert r.status_code == 200, r.text
    after = r.json()
    assert after["capital"] == 4321 and after["theme"] == "light" and after["port"] == 9000
    assert after["daily_time"] == "16:05"
    assert after["pushplus_configured"] and after["pushplus_masked"].startswith("tok-")
    assert os.path.isfile(os.path.join(str(home), "config", "secret.json"))
    assert os.path.isfile(os.path.join(str(home), "config", "app_config.json"))
    assert client.put("/api/settings", json={"capital": 1}).status_code == 400
    assert client.put("/api/settings", json={"daily_time": "25:00"}).status_code == 400
    assert client.put("/api/settings", json={"port": 80}).status_code == 400
    r = client.put("/api/settings", json={"pushplus_token": ""})
    assert r.status_code == 200 and not r.json()["pushplus_configured"]
    assert before["capital"] == 4321 or before["capital"] == 3000


def test_health_and_selftest(client):
    h = client.get("/api/health").json()
    assert h["ok"] is True and h["version"]
    st = client.get("/api/selftest").json()
    names = [c["name"] for c in st["checks"]]
    assert any(n.startswith("目录可写") for n in names) and "核心模块导入" in names
