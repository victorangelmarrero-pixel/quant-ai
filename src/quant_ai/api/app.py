"""FastAPI app: JSON over the existing engine outputs. Serves the built React terminal from frontend/dist."""

from __future__ import annotations

import json
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from quant_ai.api.breakout import router as breakout_router
from quant_ai.api.coin_charts import router as coin_charts_router
from quant_ai.api.flow import router as flow_router
from quant_ai.api.integrations import router as integrations_router
from quant_ai.api.lab import router as lab_router
from quant_ai.api.live import router as live_router
from quant_ai.api.orderflow import router as orderflow_router
from quant_ai.api.phase7 import router as phase7_router
from quant_ai.api.phase7_trades import router as phase7_trades_router
from quant_ai.api.text import explain, explain_all
from quant_ai.dashboard import calc, paper, sources
from quant_ai.dashboard.quotes import fetch_quotes
from quant_ai.data.models import load_watchlist

REPO = sources.REPO
DIST = REPO / "frontend" / "dist"
TF_SECONDS = {"1d": 86400, "1h": 3600, "5m": 300, "1m": 60}
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1", "testserver"}
PHONE_FILE = REPO / "data" / "vigia" / "celular.json"  # {"host": "..."}; without it no other device gets in

app = FastAPI(title="Quant AI local API", docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(phase7_router)
app.include_router(phase7_trades_router)
app.include_router(integrations_router)
app.include_router(coin_charts_router)
app.include_router(live_router)
app.include_router(lab_router)
app.include_router(flow_router)
app.include_router(breakout_router)
app.include_router(orderflow_router)


def phone_host() -> str | None:
    """Private name the phone uses, through the tunnel on this Mac. Missing or broken file means nobody."""
    try:
        host = json.loads(PHONE_FILE.read_text()).get("host")
    except (OSError, ValueError, AttributeError):
        return None
    return host.lower() if isinstance(host, str) and host else None


@app.middleware("http")
async def local_only(request: Request, call_next):
    """Defend a localhost service against DNS rebinding and cross-site writes."""
    host = (
        (request.headers.get("host") or "").rsplit(":", 1)[0]
        if not (request.headers.get("host") or "").startswith("[")
        else "[::1]"
    )
    reading = request.method in ("GET", "HEAD")
    if host not in LOCAL_HOSTS and host.lower() == phone_host():
        if not reading:
            return JSONResponse({"detail": "Desde el celular solo se puede mirar."}, status_code=403)
    elif host not in LOCAL_HOSTS:
        return JSONResponse({"detail": "local access only"}, status_code=403)
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-quant-local") != "1":
        return JSONResponse({"detail": "missing local header"}, status_code=403)
    return await call_next(request)


# ------------------------------------------------------------------ helpers
_cache: dict[str, tuple[float, object]] = {}


def cached(key: str, ttl: float, fn):
    now = time.monotonic()
    hit = _cache.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    val = fn()
    _cache[key] = (now, val)
    return val


def data_dir() -> Path:
    return sources.data_dir()


def snapshot() -> Path | None:
    s = sources.snapshots(data_dir())
    return s[0] if s else None


def universe() -> list[dict]:
    def build():
        items = []
        try:
            wl = load_watchlist(REPO / "config" / "universe.toml")
        except Exception:
            wl = []
        for w in wl:
            items.append(
                {
                    "symbol": w.symbol,
                    "asset_class": w.asset_class.value,
                    "provider": w.provider,
                    "tags": list(w.tags),
                    "timeframes": [t.value for t in w.timeframes],
                }
            )
        return items

    return cached("universe", 600, build)


def bars_for(symbol: str, tf: str, limit: int | None = None) -> tuple[pd.DataFrame, str]:
    """Yahoo bars from the frozen snapshot; Coinbase bars read-only from the live parquet store."""
    meta = next((u for u in universe() if u["symbol"] == symbol), None)
    provider = meta["provider"] if meta else ("coinbase" if "/" in symbol else "yahoo")
    from quant_ai.data.models import Timeframe
    from quant_ai.data.store import MarketStore

    if provider == "coinbase":
        store = MarketStore(data_dir(), read_only=True, initialize_catalog=False)
        src = "Coinbase public candles (live acquisition store, read-only)"
    else:
        snap = snapshot()
        if snap is None:
            return pd.DataFrame(), "no snapshot"
        store = MarketStore(snap, read_only=True, initialize_catalog=False)
        src = f"Yahoo snapshot {snap.name} (free, unofficial, split-adjusted, not dividend-adjusted)"
    try:
        df = store.read(provider, symbol, Timeframe(tf), relabel=False, limit=limit)
    except Exception:
        return pd.DataFrame(), src
    return df, src


def last_two_closes(symbol: str) -> tuple[float | None, float | None, str | None]:
    def build():
        df, _ = bars_for(symbol, "1d", 5)
        if len(df) < 1:
            return None, None, None
        c = df["close"].astype(float)
        return (
            float(c.iloc[-1]),
            float(c.iloc[-2]) if len(c) > 1 else None,
            pd.Timestamp(df["ts"].iloc[-1]).isoformat(),
        )

    return cached(f"lc:{symbol}", 300, build)


def freshness_of(last_ts: str | None, tf: str, *, market_open: bool = False) -> str:
    if not last_ts:
        return "unavailable"
    end = pd.Timestamp(last_ts).to_pydatetime() + timedelta(seconds=TF_SECONDS.get(tf, 86400))
    return calc.classify_freshness(end, datetime.now(UTC), TF_SECONDS.get(tf, 86400), market_open=market_open)


def spy_total_return(window_start: str, window_end: str, flows=()) -> dict | None:
    """SPY buy-and-hold with Yahoo dividends reinvested at the ex-date close (a total-return proxy)."""
    df, _ = bars_for("SPY", "1d")
    if df.empty or "dividend" not in df:
        return None
    d = pd.to_datetime(df["ts"], utc=True).dt.tz_convert("America/New_York").dt.date
    mask = (d >= date.fromisoformat(window_start[:10])) & (d <= date.fromisoformat(window_end[:10]))
    sub = df[mask]
    if len(sub) < 2:
        return None
    curve = calc.benchmark_curve(sub, 100.0, list(flows), reinvest_dividends=True)
    price = calc.benchmark_curve(sub, 100.0, list(flows), reinvest_dividends=False)
    return {
        "curve": {k.isoformat(): float(v) for k, v in curve.items()},
        "price_only_end": float(price.iloc[-1]),
        "total_return_end": float(curve.iloc[-1]),
        "dividends_paid": int((sub["dividend"].fillna(0) > 0).sum()),
        "method": "SPY, Yahoo-recorded dividends reinvested at the ex-date close; no taxes, split-adjusted prices",
    }


# ------------------------------------------------------------------ status
@app.get("/api/status")
def status():
    procs = [p for p in sources.processes() if p["name"] != "Dashboard"]
    snap = snapshot()
    return {
        "live_enabled": paper.LIVE_ENABLED,
        "modes": {"backtest": True, "paper": True, "live": False},
        "snapshot": snap.name if snap else None,
        "processes": procs,
        "kill_switch": sources.kill_switch_status(data_dir()),
        "now": datetime.now(UTC).isoformat(),
        "data_dir": str(data_dir()),
    }


# ------------------------------------------------------------------ market data
@app.get("/api/watchlist")
def watchlist():
    rows = []
    for u in universe():
        last, prev, ts = last_two_closes(u["symbol"])
        rows.append(
            {
                **u,
                "last": last,
                "prev": prev,
                "change": (last / prev - 1) if last and prev else None,
                "as_of": ts,
                "freshness": freshness_of(ts, "1d"),
            }
        )
    return {"items": rows}


@app.get("/api/bars")
def bars(symbol: str, tf: str = "1d", limit: int = 400):
    if tf not in TF_SECONDS:
        raise HTTPException(400, "unknown timeframe")
    limit = max(10, min(limit, 3000))
    df, src = bars_for(symbol, tf, None)
    if df.empty:
        return {"symbol": symbol, "tf": tf, "bars": [], "source": src, "freshness": "unavailable"}
    df = df.tail(limit)
    ts = pd.to_datetime(df["ts"], utc=True)
    out = [
        {"t": int(t.timestamp()), "o": float(o), "h": float(h), "l": float(lo), "c": float(c), "v": float(v)}
        for t, o, h, lo, c, v in zip(
            ts, df["open"], df["high"], df["low"], df["close"], df["volume"], strict=False
        )
    ]
    return {
        "symbol": symbol,
        "tf": tf,
        "bars": out,
        "source": src,
        "as_of": ts.iloc[-1].isoformat(),
        "freshness": freshness_of(ts.iloc[-1].isoformat(), tf),
    }


@app.get("/api/quotes")
def quotes(symbols: str):
    syms = tuple(sorted({s.strip() for s in symbols.split(",") if s.strip()}))[:20]
    q = cached("q:" + ",".join(syms), 60, lambda: fetch_quotes(syms))
    return {
        "quotes": q,
        "delayed": True,
        "source": "Yahoo free quotes (unofficial, ~15 min delayed)",
        "refresh_seconds": 60,
    }


# ------------------------------------------------------------------ paper account
def mark_account(acct: dict) -> tuple[dict, dict]:
    syms = tuple(sorted(acct["positions"]))
    px, state, note = {}, "delayed", "no open positions"
    if syms:
        q = cached("q:" + ",".join(syms), 60, lambda: fetch_quotes(syms))
        px = {s: v["price"] for s, v in q.items()}
        state, note = (
            ("delayed", "Yahoo free quotes, ~15 min delayed, refreshed every 60 s")
            if px
            else ("unavailable", "no live quotes")
        )
        for s in syms:
            if s not in px:
                last, _, ts = last_two_closes(s)
                if last:
                    px[s] = last
                    state, note = "stale", f"fell back to stored close for {s}"
    return paper.mark(acct, px), {"state": state, "note": note, "prices": px}


def _activity(a: dict) -> dict:
    if a.get("event") == "order_rejected" and ": " in a.get("detail", ""):
        sym, codes = a["detail"].split(": ", 1)
        return {
            **a,
            "detail": f"{sym} order refused: " + " ".join(r["text"] for r in explain_all(codes)),
            "codes": codes,
        }
    return a


def summarize(acct: dict) -> dict:
    m, pf = mark_account(acct)
    today = datetime.now().date()
    hist = pd.DataFrame(acct["equity_history"])
    day_pnl = None
    if len(hist):
        hist["d"] = pd.to_datetime(hist["ts"]).dt.tz_convert(None).dt.date
        prior = hist[hist["d"] < today]
        if len(prior):
            base = float(prior["equity"].iloc[-1])
            flows_today = sum(
                c["amount"] for c in acct["contributions"] if pd.to_datetime(c["ts"]).date() == today
            )
            day_pnl = m["equity"] - base - flows_today
    positions = []
    for s, p in acct["positions"].items():
        last = p.get("last_price", p["avg_price"])
        positions.append(
            {
                **p,
                "symbol": s,
                "last_price": last,
                "market_value": p["qty"] * last,
                "pnl_pct": (last / p["avg_price"] - 1) if p["avg_price"] else None,
            }
        )
    return {
        "account_id": acct["account_id"],
        "label": acct["label"],
        "created_at": acct["created_at"],
        "initial": acct["initial_usd"],
        "mark": {
            **m,
            "day_pnl": day_pnl,
            "exposure_pct": (m["exposure"] / m["equity"]) if m["equity"] else None,
        },
        "data": pf,
        "positions": positions,
        "orders": [{**o, "reasons": explain_all(o.get("reasons"))} for o in acct["orders"][-60:][::-1]],
        "closed_trades": acct["closed_trades"][::-1],
        "activity": [_activity(a) for a in acct["activity"][-60:][::-1]],
        "contributions": acct["contributions"],
        "equity_history": acct["equity_history"],
        "cost_bps_per_side": acct["cost_bps_per_side"],
    }


@app.get("/api/paper")
def paper_state():
    acct = paper.load(data_dir())
    if acct is None:
        return {"exists": False}
    return {"exists": True, **summarize(acct)}


class CreateBody(BaseModel):
    initial: float = Field(100.0, gt=0, le=1_000_000)


class OrderBody(BaseModel):
    symbol: str = Field(min_length=1, max_length=20)
    side: str
    notional_usd: float
    price: float
    stop: float | None = None
    target: float | None = None
    leverage: int = 1
    rationale: str = "manual order entered in the terminal"


class CloseBody(BaseModel):
    symbol: str
    price: float | None = None


class DepositBody(BaseModel):
    amount: float = Field(gt=0, le=1_000_000)
    note: str = "manual contribution"


def _acct() -> dict:
    a = paper.load(data_dir())
    if a is None:
        raise HTTPException(404, "no paper account")
    return a


@app.post("/api/paper/create")
def paper_create(body: CreateBody):
    if paper.load(data_dir()) is not None:
        raise HTTPException(409, "paper account already exists")
    paper.save(data_dir(), paper.new_account(body.initial))
    return paper_state()


@app.post("/api/paper/order")
def paper_order(body: OrderBody):
    acct = _acct()
    ks = sources.kill_switch_status(data_dir())["state"]
    _, pf = mark_account(acct)
    last, _, ts = last_two_closes(body.symbol)
    fresh = freshness_of(ts, "1d")
    q = cached(f"q:{body.symbol}", 60, lambda: fetch_quotes((body.symbol,))).get(body.symbol)
    if q:
        fresh = "delayed"
    o = paper.Order(
        body.symbol,
        body.side,
        body.notional_usd,
        body.price,
        ts or "",
        stop=body.stop,
        target=body.target,
        leverage=body.leverage,
        rationale=body.rationale,
    )
    try:
        paper.submit(acct, o, freshness=fresh, kill_switch="clear" if ks in ("clear", "unavailable") else ks)
        paper.save(data_dir(), acct)
        return {"ok": True, **summarize(acct)}
    except paper.PaperError as e:
        paper.save(data_dir(), acct)
        return JSONResponse(
            {"ok": False, "reasons": explain_all(str(e)), "state": summarize(acct)}, status_code=422
        )


@app.post("/api/paper/close")
def paper_close(body: CloseBody):
    acct = _acct()
    if body.symbol not in acct["positions"]:
        raise HTTPException(404, "no such position")
    _, pf = mark_account(acct)
    px = body.price or pf["prices"].get(body.symbol) or acct["positions"][body.symbol]["avg_price"]
    try:
        paper.close(acct, body.symbol, px, "manual_close")
    except paper.PaperError as e:
        raise HTTPException(422, str(e)) from e
    paper.save(data_dir(), acct)
    return {"ok": True, **summarize(acct)}


@app.post("/api/paper/deposit")
def paper_deposit(body: DepositBody):
    acct = _acct()
    try:
        paper.deposit(acct, body.amount, body.note)
    except paper.PaperError as e:
        raise HTTPException(422, str(e)) from e
    paper.record_equity(acct, {})
    paper.save(data_dir(), acct)
    return {"ok": True, **summarize(acct)}


@app.post("/api/paper/mark")
def paper_mark():
    acct = _acct()
    _, pf = mark_account(acct)
    paper.record_equity(acct, pf["prices"])
    paper.save(data_dir(), acct)
    return {"ok": True}


# ------------------------------------------------------------------ research
def run_by(kind: str):
    runs = sources.list_runs(data_dir())
    full = sources.latest_run(kind, runs=runs)
    pick = full or sources.latest_run(kind, include_quick=True, runs=runs)
    if not pick:
        return None, None
    return pick, sources.load_run(pick)


def run_info(run: dict | None) -> dict | None:
    if not run:
        return None
    return {
        "name": run["name"],
        "quick": bool(run.get("quick")),
        "updated": datetime.fromtimestamp(run["mtime"], UTC).isoformat(),
    }


def _series(d: dict | None) -> list[list]:
    return [[k, float(v)] for k, v in sorted((d or {}).items())]


@app.get("/api/research/account")
def research_account(window: str = "final_test"):
    # The run file is large (seconds of parsing and gigabytes of memory) and changes only when a study is rerun.
    newest = max((r["mtime"] for r in sources.list_runs(data_dir())), default=0)
    return cached(f"account:{data_dir()}:{window}:{newest}", 86_400, lambda: _research_account(window))


def _research_account(window: str):
    run, res = run_by("account")
    if not res:
        return {"available": False}
    bench = res["benchmarks"].get(window, {})
    spy = bench.get("SPY_buy_and_hold", {})
    spy_dates = sorted(spy.get("daily_equity", {}))
    tr = spy_total_return(spy_dates[0], spy_dates[-1]) if spy_dates else None
    profiles = {}
    for p, ws in res["profiles"].items():
        profiles[p] = {}
        for arm, r in ws[window].items():
            profiles[p][arm] = {
                "ending_equity": r.get("ending_equity_usd"),
                "net_return": r.get("net_return"),
                "max_drawdown": r.get("max_drawdown"),
                "longest_drawdown_sessions": r.get("longest_drawdown_sessions"),
                "trades": r.get("trades"),
                "fills": r.get("fills"),
                "cash_only": r.get("cash_only"),
                "halted": r.get("halted"),
                "daily": r.get("daily"),
                "weekly": r.get("weekly"),
                "monthly": r.get("monthly"),
                "loss_first_passage": r.get("loss_first_passage"),
                "curve": _series(r.get("daily_equity")),
                "rejections": [
                    {"code": k, "count": v, **{"text": explain(k)}}
                    for k, v in sorted((r.get("rejections") or {}).items(), key=lambda kv: -kv[1])
                ],
                "label": r.get("label"),
                "kind": "validated_gated" if arm == "risk_gated" else "hypothetical_forced",
            }
    benchmarks = {}
    for b, r in bench.items():
        if isinstance(r, dict) and "daily_equity" in r:
            benchmarks[b] = {
                "ending_equity": r.get("ending_equity_usd"),
                "max_drawdown": r.get("max_drawdown"),
                "daily": r.get("daily"),
                "weekly": r.get("weekly"),
                "monthly": r.get("monthly"),
                "curve": _series(r["daily_equity"]),
            }
    return {
        "available": True,
        "run": run_info(run),
        "window": window,
        "claim": res.get("claim"),
        "trial_counts": {
            "grid": res.get("grid_trial_count"),
            "strategy": res.get("strategy_trial_count"),
            "profile": res.get("profile_trial_count"),
            "family": res.get("family_size"),
        },
        "profiles": profiles,
        "benchmarks": benchmarks,
        "spy_total_return": tr,
        "spy_price_label": "SPY price return (dividends NOT reinvested)",
        "unavailable_scenarios": res.get("unavailable_scenarios", []),
    }


@app.get("/api/research/grid")
def research_grid():
    run, res = run_by("account")
    if not res:
        return {"available": False}
    cells = []
    for cohort, g in res["grid"].items():
        for t in g.get("trials", []):
            cfg, tr = t["configuration"], (t.get("train") or {})
            cells.append(
                {
                    "cohort": cohort,
                    **cfg,
                    "net_return": tr.get("net_return"),
                    "max_drawdown": tr.get("max_drawdown"),
                    "trades": tr.get("trade_count"),
                    "feasibility": tr.get("feasibility"),
                    "liquidations": tr.get("liquidation_count"),
                    "ruin": tr.get("resampled_ruin_fraction"),
                    "cvar": tr.get("period_cvar_05"),
                    "insufficient": tr.get("insufficient_sample"),
                    "beats_cash": tr.get("beats_cash"),
                }
            )
    holdout = []
    for cohort, g in res["grid"].items():
        for h in g.get("holdout", []):
            m = h.get("metrics", {})
            holdout.append(
                {
                    "cohort": cohort,
                    **h["configuration"],
                    "net_return": m.get("net_return"),
                    "max_drawdown": m.get("max_drawdown"),
                    "trades": m.get("trade_count"),
                    "liquidations": m.get("liquidation_count"),
                    "ruin": m.get("resampled_ruin_fraction"),
                    "cvar": m.get("period_cvar_05"),
                    "beats_cash": m.get("beats_cash"),
                    "start": h.get("start"),
                    "end": h.get("end"),
                }
            )
    return {
        "available": True,
        "run": run_info(run),
        "cells": cells,
        "holdout": holdout,
        "phase": "Cells are TRAINING-window results used for selection; holdout rows are the frozen choices on untouched data.",
    }


@app.get("/api/research/strategies")
def research_strategies():
    run, res = run_by("evaluation")
    pending = [
        r["name"]
        for r in sources.list_runs(data_dir())
        if r["kind"] == "evaluation" and r["status"] == "running or incomplete"
    ]
    if not res:
        return {"available": False, "running": pending}
    rows = []
    for i, s in enumerate(res["strategies"]):
        ft = s.get("final_test", {}).get("metrics", {})
        wf = s.get("walk_forward", {}).get("folds", [])
        bm = (res.get("benchmarks") or {}).get(f"{s['style']}/{s.get('cohort')}", {})
        spy_r = (bm.get("spy") or {}).get("net_return")
        ew_r = (bm.get("equal_weight_basket") or {}).get("net_return")
        rows.append(
            {
                "id": i,
                "style": s["style"],
                "cohort": s.get("cohort"),
                "timeframe": s["timeframe"],
                "strategy": s["strategy"],
                "symbols": s.get("symbols", []),
                "metrics": {
                    k: ft.get(k)
                    for k in (
                        "net_return",
                        "max_drawdown",
                        "sharpe",
                        "sortino",
                        "win_rate",
                        "profit_factor",
                        "trade_count",
                        "expectancy_usd",
                        "costs_usd",
                        "average_win_usd",
                        "average_loss_usd",
                        "capital_utilization",
                        "net_profit_usd",
                    )
                },
                "insufficient": bool(ft.get("insufficient_sample")),
                "spy_return": spy_r,
                "ew_return": ew_r,
                "excess_vs_spy": (ft.get("net_return") - spy_r)
                if isinstance(spy_r, (int, float)) and isinstance(ft.get("net_return"), (int, float))
                else None,
                "window": [s.get("final_test", {}).get("start"), s.get("final_test", {}).get("end")],
                "verdict": s.get("final_test", {}).get("claim", {}).get("verdict"),
                "failed_gates": s.get("final_test", {}).get("claim", {}).get("failed_gates", []),
                "folds": len(wf),
                "sensitivity": [
                    {
                        "cost_scale": x["cost_scale"],
                        "extra_delay_bars": x["extra_delay_bars"],
                        "net_return": x["metrics"].get("net_return"),
                    }
                    for x in s.get("sensitivity", [])
                ],
            }
        )
    return {
        "available": True,
        "run": run_info(run),
        "claim": res.get("claim"),
        "trial_count": res.get("trial_count"),
        "strategies": rows,
        "anomalies": {
            "claim": res.get("anomalies", {}).get("claim"),
            "family_size": res.get("anomalies", {}).get("family_size"),
        },
        "running": pending,
    }


@app.get("/api/decisions")
def decisions(limit: int = 100):
    df = sources.risk_decisions(min(limit, 500), data_dir())
    if df.empty:
        return {"items": [], "summary": []}
    items = []
    for _, r in df.iterrows():
        items.append(
            {
                "time": pd.Timestamp(r["time"]).isoformat(),
                "symbol": r["symbol"],
                "side": r["side"],
                "status": r["status"],
                "collateral_usd": r["collateral_usd"],
                "leverage": r["leverage"],
                "reasons": explain_all(r["reasons"]),
                "label": r["label"],
            }
        )
    counts: dict[str, int] = {}
    for it in items:
        for rs in it["reasons"] or [{"code": "none", "text": "Approved without reductions"}]:
            counts[rs["code"]] = counts.get(rs["code"], 0) + 1
    return {
        "items": items,
        "summary": [
            {"code": k, "text": explain(k), "count": v}
            for k, v in sorted(counts.items(), key=lambda kv: -kv[1])
        ],
    }


@app.get("/api/risk")
def risk():
    try:
        from quant_ai.config import PortfolioConfig

        cfg = PortfolioConfig()
        profiles = {n: getattr(cfg, n).model_dump() for n in ("conservative", "balanced", "aggressive")}
    except Exception:
        profiles = {}
    return {
        "kill_switch": sources.kill_switch_status(data_dir()),
        "profiles": profiles,
        "live_enabled": paper.LIVE_ENABLED,
        "negative_balance_rule": "Live trading must never expose you to debt beyond deposited capital. Instruments without verified negative-balance protection stay ineligible.",
    }


@app.get("/api/system")
def system():
    man = sources.read_manifest(data_dir())
    prog = sources.acquisition_progress(man)
    size = sources.dir_size_bytes(data_dir() / "ohlcv") + sources.dir_size_bytes(data_dir() / "snapshots")
    runs = sources.list_runs(data_dir())
    errs = [
        {"series": k, "detail": (v.get("errors") or [{}])[-1].get("detail")}
        for k, v in (man or {}).get("series", {}).items()
        if v.get("errors")
    ]
    snap = snapshot()
    val = sources.load_json(snap / "validation.json") if snap else None
    return {
        "processes": [p for p in sources.processes() if p["name"] != "Dashboard"],
        "acquisition": prog.to_dict("records"),
        "storage": {"bytes": size, "budget_bytes": 2_000_000_000, "hard_stop_bytes": 1_600_000_000},
        "runs": [
            {
                "name": r["name"],
                "kind": r["kind"],
                "status": r["status"],
                "quick": r.get("quick"),
                "claim": r.get("claim"),
                "updated": datetime.fromtimestamp(r["mtime"], UTC).isoformat() if r["mtime"] else None,
            }
            for r in runs
        ],
        "errors": errs,
        "log_tail": sources.tail(data_dir() / "logs" / "tier1.log", 8),
        "snapshot": snap.name if snap else None,
        "coverage": [{"timeframe": k, **v} for k, v in ((val or {}).get("timeframes") or {}).items()],
        "readiness": {
            "paper_account": paper.load(data_dir()) is not None,
            "kill_switch_readable": sources.kill_switch_status(data_dir())["state"] != "unavailable",
            "snapshot": snap is not None,
            "account_study_full": sources.latest_run("account", runs=runs) is not None,
            "evaluation_full": sources.latest_run("evaluation", runs=runs) is not None,
            "validated_edge": False,
            "live_enabled": paper.LIVE_ENABLED,
        },
    }


# ------------------------------------------------------------------ static frontend
if DIST.is_dir():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        f = DIST / path
        if path and f.is_file() and DIST in f.resolve().parents:
            return FileResponse(f)
        return FileResponse(DIST / "index.html")
