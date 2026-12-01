"""pytest 公共夹具：把 主体/ 与 主体/main_body/ 加入 sys.path，在导入业务模块前隔离到临时 QUANT_HOME。"""
import atexit
import os
import pathlib
import shutil
import sys
import tempfile

_SESSION_HOME = None
if not os.environ.get("QUANT_HOME"):
    _SESSION_HOME = tempfile.mkdtemp(prefix="quant_pytest_session_")
    for _sub in (("data", "ETF"), ("data", "cache"), ("data", "holdings"),
                 ("config",), ("归档", "backup")):
        os.makedirs(os.path.join(_SESSION_HOME, *_sub), exist_ok=True)
    os.environ["QUANT_HOME"] = _SESSION_HOME
    atexit.register(lambda d=_SESSION_HOME: shutil.rmtree(d, ignore_errors=True))

ROOT = pathlib.Path(__file__).resolve().parents[1]
for p in (str(ROOT / "main_body"), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from config import settings as cfg  # noqa: E402
from server.app import create_app  # noqa: E402


@pytest.fixture
def home(tmp_path, monkeypatch):
    """临时应用根目录（QUANT_HOME），并让 settings 的目录常量指向它。"""
    h = tmp_path / "home"
    for sub in (("data", "ETF"), ("data", "cache"), ("data", "holdings"),
                ("config",), ("归档", "backup")):
        (h.joinpath(*sub)).mkdir(parents=True)
    monkeypatch.setenv("QUANT_HOME", str(h))
    monkeypatch.setattr(cfg, "BASE_DIR", str(h))
    monkeypatch.setattr(cfg, "DATA_DIR", str(h / "data"))
    monkeypatch.setattr(cfg, "ETF_DATA_DIR", str(h / "data" / "ETF"))
    monkeypatch.setattr(cfg, "CACHE_DIR", str(h / "data" / "cache"))
    monkeypatch.setattr(cfg, "CONFIG_DIR", str(h / "config"))
    monkeypatch.setattr(cfg, "BACKUP_DIR", str(h / "归档" / "backup"))
    return h


@pytest.fixture
def client(home):
    app = create_app(allow_testclient=True)
    app.state.port = None  # 测试不监听端口，不写 server.port
    with TestClient(app) as c:
        # E-55：写接口需要 CSRF token；真实前端从 /api/csrf 取，测试这里直接注入头
        c.headers.update({"X-CSRF-Token": app.state.csrf_token})
        yield c


@pytest.fixture
def raw_client(home):
    """不带 CSRF token 的客户端（用于验证防护本身）"""
    app = create_app(allow_testclient=True)
    app.state.port = None
    with TestClient(app) as c:
        yield c


CSV_HEAD = "日期,开盘,最高,最低,收盘,成交量,原始收盘,清洗,复权,来源\n"


def make_csv(path, rows, adjusted="hfq"):
    """生成一个最小的 ETF CSV 夹具；rows = [(date, open, high, low, close, vol), ...]"""
    lines = [CSV_HEAD]
    for d, o, h, l, c, v in rows:
        lines.append(f"{d},{o},{h},{l},{c},{v},{c},1,{adjusted},test\n")
    path.write_text("".join(lines), encoding="utf-8")
    return path
