from concurrent.futures import ThreadPoolExecutor
import json
import math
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

    hs = hd.load_holdings()
    out = {"holdings": hs, "closed": hd.load_closed()}
    if with_check:
        active = [c for c, h in hs.items() if h.get("status") == "holding"]
        if not active:
            out["checks"] = []
        else:
            from core import data_processor as dp
            data_dict = dp.load_codes_clean(active) if hasattr(dp, "load_codes_clean") else dp.load_all_clean()
            out["checks"] = hd.check_all(data_dict)
    return out


@router.get("/holdings")
def get_holdings(check: bool = True):
    return _holdings_payload(check)


@router.post("/holdings/buy")
def holdings_buy(body: dict = Body(...)):
    from core import holdings as hd

    if not isinstance(body, dict):
        raise HTTPException(400, "请求体必须是对象")
    try:
        code = str(body.get("code", "")).strip()
        if not code:
            raise ValueError("code 必填")
        raw_price = body.get("price")
        if isinstance(raw_price, bool) or raw_price in (None, ""):
            raise ValueError("price 必须大于 0")
        price = float(raw_price)
        if not math.isfinite(price) or price <= 0:
            raise ValueError("price 必须大于 0")

        raw_shares = body.get("shares")
        if isinstance(raw_shares, bool) or raw_shares in (None, ""):
            raise ValueError("shares 必须为正整数")
        shares_f = float(raw_shares)
        if not math.isfinite(shares_f) or shares_f <= 0 or not shares_f.is_integer():
            raise ValueError("shares 必须为正整数")
        shares = int(shares_f)

        day_raw = body.get("day")
        day = None
        if day_raw not in (None, ""):
            if not isinstance(day_raw, str):
                raise ValueError("day 必须是 YYYY-MM-DD 字符串")
            day = hd._parse_day(day_raw)

        plan = body.get("plan")
        if plan is not None and not isinstance(plan, dict):
            raise ValueError("plan 必须是对象")

        ok_, msg = hd.buy(code, price, shares, day=day,
                          note=str(body.get("note") or ""), name=str(body.get("name") or ""),
                          plan=plan)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    if not ok_:
        raise HTTPException(400, msg)
    return ok(msg=msg, holdings=hd.load_holdings())


@router.post("/holdings/sell")
def holdings_sell(body: dict = Body(...)):
    from core import holdings as hd

    if not isinstance(body, dict):
        raise HTTPException(400, "请求体必须是对象")
    try:
        code = str(body.get("code", "")).strip()
        if not code:
            raise ValueError("code 必填")
        raw_price = body.get("price")
        price = None
        if raw_price not in (None, ""):
            if isinstance(raw_price, bool):
                raise ValueError("price 必须大于 0")
            price = float(raw_price)
            if not math.isfinite(price) or price <= 0:
                raise ValueError("price 必须大于 0")

        day_raw = body.get("day")
        day = None
        if day_raw not in (None, ""):
            if not isinstance(day_raw, str):
                raise ValueError("day 必须是 YYYY-MM-DD 字符串")
            day = hd._parse_day(day_raw)

        ok_, msg = hd.sell(code, price=price, day=day,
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

    seen = set()
    code_list = []
    for raw in codes.split(","):
        c = raw.strip()
        if c and c not in seen:
            seen.add(c)
            code_list.append(c)
    if not code_list:
        raise HTTPException(400, "缺少 codes")
    try:
        lv = json.loads(levels) if levels else {}
    except Exception:
        raise HTTPException(400, "levels 不是合法 JSON")
    if not isinstance(lv, dict):
        raise HTTPException(400, "levels 必须是对象")

    targets = code_list[:30]

    def _fetch_one(code):
        conf = lv.get(code) or {}
        if not isinstance(conf, dict):
            conf = {}
        try:
            df = watcher.refresh(code, tries=2, timeout=10)
            a = watcher.analyze(code, df, stop=conf.get("stop"), target=conf.get("target"),
                                name=conf.get("name", "")) if df is not None else None
        except Exception as e:
            return {"code": code, "error": str(e)}
        if a is None:
            return {"code": code, "error": "无分时数据"}
        a["bars"] = _bars(df, conf.get("days", 1))
        return a

    if len(targets) == 1:
        out = [_fetch_one(targets[0])]
    else:
        with ThreadPoolExecutor(max_workers=min(6, len(targets))) as pool:
            out = list(pool.map(_fetch_one, targets))
    return {"items": out, "time": time.time()}


def _bars(df, days=1):
    """分时序列：按天切，取最近 days 天"""
    if df is None or df.empty:
        return []
    try:
        n_days = max(1, int(days or 1))
        d = df.copy()
        days_list = sorted({str(x)[:10] for x in d["时间"]})
        keep = set(days_list[-n_days:])
        d = d[[str(x)[:10] in keep for x in d["时间"]]]
        return [{"t": str(r["时间"])[11:16], "o": round(float(r["开"]), 4),
                 "h": round(float(r["高"]), 4), "l": round(float(r["低"]), 4),
                 "c": round(float(r["收"]), 4), "v": float(r["量"]),
                 "amount": float(r["额"])} for _, r in d.iterrows()]
    except Exception:
        return []
