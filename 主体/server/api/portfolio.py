import json
import time

from fastapi import APIRouter, Body, HTTPException, Request

from .. import services
from .common import ok, start_task

router = APIRouter(prefix="/api", tags=["portfolio"])


# ---------- 策略 ----------

@router.get("/strategy/last-run")
def strategy_last_run(kline: bool = False):
    d = services.last_run(with_kline=kline)
    if d is None:
        raise HTTPException(404, "还没有运行过策略（没有 last_push.json）")
    return d


@router.get("/strategy/history")
def strategy_history(days: int = 30, strategy: str = "策略2"):
    return services.history_signals(days=days, strategy=strategy)


@router.post("/strategy/push")
def strategy_push(request: Request):
    return start_task(request, "push_last", label="手动推送").snapshot()


# ---------- 持仓 ----------

def _holdings_payload(with_check: bool):
    from core import holdings as hd

    out = {"holdings": hd.load_holdings(), "closed": hd.load_closed()}
    if with_check:
        from core import data_processor as dp
        out["checks"] = hd.check_all(dp.load_all_clean())
    return out


@router.get("/holdings")
def get_holdings(check: bool = True):
    return _holdings_payload(check)


@router.post("/holdings/buy")
def holdings_buy(body: dict = Body(...)):
    from core import holdings as hd

    try:
        code = str(body.get("code", "")).strip()
        price = float(body.get("price"))
        shares = float(body.get("shares"))
        if not code or price <= 0 or shares <= 0:
            raise ValueError("code / price / shares 必填且大于 0")
        ok_, msg = hd.buy(code, price, shares, day=body.get("day") or None,
                          note=str(body.get("note") or ""), name=str(body.get("name") or ""),
                          plan=body.get("plan"))
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    if not ok_:
        raise HTTPException(400, msg)
    return ok(msg=msg, holdings=hd.load_holdings())


@router.post("/holdings/sell")
def holdings_sell(body: dict = Body(...)):
    from core import holdings as hd

    try:
        code = str(body.get("code", "")).strip()
        price = body.get("price")
        price = float(price) if price not in (None, "") else None
        ok_, msg = hd.sell(code, price=price, day=body.get("day") or None,
                           note=str(body.get("note") or ""))
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    if not ok_:
        raise HTTPException(400, msg)
    return ok(msg=msg, holdings=hd.load_holdings(), closed=hd.load_closed())


@router.post("/holdings/check")
def holdings_check(request: Request):
    return start_task(request, "holdings_check", label="持仓检查").snapshot()


# ---------- 前向 ----------

@router.get("/forward/stats")
def forward_stats():
    from core import forward_log as fl

    st = fl.stats()
    st["records"] = fl.load().get("signals", {})
    return st


@router.get("/forward/records")
def forward_records():
    from core import forward_log as fl

    return fl.load()


@router.post("/forward/fill")
def forward_fill(request: Request):
    return start_task(request, "forward_fill", label="回填前向收益").snapshot()


# ---------- 盯盘 ----------

@router.get("/watch")
def watch(codes: str = "", levels: str = ""):
    from core import watcher

    code_list = [c.strip() for c in codes.split(",") if c.strip()]
    if not code_list:
        raise HTTPException(400, "缺少 codes")
    try:
        lv = json.loads(levels) if levels else {}
    except Exception:
        raise HTTPException(400, "levels 不是合法 JSON")
    out = []
    for code in code_list[:30]:
        conf = lv.get(code) or {}
        try:
            df = watcher.refresh(code)
            a = watcher.analyze(code, df, stop=conf.get("stop"), target=conf.get("target"),
                                name=conf.get("name", "")) if df is not None else None
        except Exception as e:
            out.append({"code": code, "error": str(e)})
            continue
        if a is None:
            out.append({"code": code, "error": "无分时数据"})
            continue
        a["bars"] = _bars(df, conf.get("days", 1))
        out.append(a)
    return {"items": out, "time": time.time()}


def _bars(df, days=1):
    """分时序列：按天切，取最近 days 天"""
    if df is None or df.empty:
        return []
    try:
        d = df.copy()
        days_list = sorted({str(x)[:10] for x in d["时间"]})
        keep = set(days_list[-int(days or 1):])
        d = d[[str(x)[:10] in keep for x in d["时间"]]]
        return [{"t": str(r["时间"])[11:16], "o": round(float(r["开"]), 4),
                 "h": round(float(r["高"]), 4), "l": round(float(r["低"]), 4),
                 "c": round(float(r["收"]), 4), "v": float(r["量"]),
                 "amount": float(r["额"])} for _, r in d.iterrows()]
    except Exception:
        return []
