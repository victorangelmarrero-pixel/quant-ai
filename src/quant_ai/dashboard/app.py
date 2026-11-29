"""Quant AI dashboard. Launch: scripts/run_dashboard.sh  (streamlit run src/quant_ai/dashboard/app.py)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from quant_ai.dashboard import calc, paper, sources, theme
from quant_ai.dashboard.quotes import fetch_quotes

st.set_page_config(page_title="Quant AI", page_icon="◢", layout="wide", initial_sidebar_state="expanded")
st.markdown(theme.CSS, unsafe_allow_html=True)

DATA = sources.data_dir()
PAGES = [
    "Overview",
    "Paper Trading",
    "Strategy Lab",
    "Opportunities",
    "Trade History",
    "Capital",
    "Risk Center",
    "System Health",
]
DEMO_NOTE = "Demonstration data - not a real account."


# ---------------------------------------------------------------- helpers
@st.cache_data(ttl=20, show_spinner=False)
def cached_runs() -> list[dict]:
    return sources.list_runs()


@st.cache_data(ttl=300, show_spinner=False)
def cached_run(path: str, mtime: float) -> dict | None:
    return sources.load_run({"path": path})


@st.cache_data(ttl=600, show_spinner=False)
def cached_bars(snapshot: str, symbol: str, tf: str) -> pd.DataFrame:
    try:
        return sources.load_bars(Path(snapshot), symbol, tf)
    except Exception:
        return pd.DataFrame()


@st.cache_data(ttl=60, show_spinner=False)
def cached_quotes(symbols: tuple[str, ...]) -> dict:
    return fetch_quotes(symbols)


def card(title: str, value: str, sub: str = "", cls: str = "", tip: str | None = None):
    st.markdown(
        f'<div class="qa-card" title="{tip or ""}"><h4>{title}</h4><div class="qa-big {cls}">{value}</div>'
        f'<div class="qa-sub">{sub}</div></div>',
        unsafe_allow_html=True,
    )


def pill(label: str, color: str) -> str:
    return f'<span class="qa-pill" style="color:{color}">{label}</span>'


def freshness_pill(state: str) -> str:
    color, label = theme.STATUS[state]
    return pill(label, color)


def banner(mode: str):
    color, text = theme.MODE_BANNERS[mode]
    st.markdown(
        f'<div class="qa-banner" style="color:{color};border-color:{color};background:{color}14">{text}</div>',
        unsafe_allow_html=True,
    )


def info_box(msg: str, kind: str = "info"):
    getattr(st, kind)(msg)


def series_of(d: dict | None) -> pd.Series:
    if not d:
        return pd.Series(dtype=float)
    s = pd.Series(d, dtype=float)
    s.index = pd.to_datetime(s.index).date
    return s.sort_index()


def snapshot_dir():
    snaps = sources.snapshots()
    return snaps[0] if snaps else None


def equity_fig(curves: dict[str, pd.Series], title: str, height: int = 380):
    fig = go.Figure()
    for i, (name, s) in enumerate(curves.items()):
        if s is None or s.empty:
            continue
        fig.add_trace(
            go.Scatter(
                x=list(s.index),
                y=s.values,
                name=name,
                mode="lines",
                line={"width": 2.2, "color": theme.SERIES[i % len(theme.SERIES)]},
                hovertemplate="%{x}<br>$%{y:,.2f}<extra>" + name + "</extra>",
            )
        )
    return theme.plotly_layout(fig, height, title)


def dist_table(label: str, d: dict) -> dict:
    if not d or not d.get("count"):
        return {"Period": label, "N": 0}
    return {
        "Period": label,
        "N": d["count"],
        "Median": theme.pct(d.get("median"), 2),
        "5th pct (bad case)": theme.pct(d.get("p5"), 2),
        "95th pct": theme.pct(d.get("p95"), 2),
        "Worst": theme.pct(d.get("worst"), 2),
        "Best": theme.pct(d.get("best"), 2),
        "Chance of a losing period": theme.pct(d.get("probability_losing"), 0, False),
    }


# ---------------------------------------------------------------- sidebar
def sidebar() -> tuple[str, str]:
    with st.sidebar:
        st.markdown(
            '<div class="qa-brand">◢ Quant<span>AI</span></div><div class="qa-sub">Local research &amp; paper-trading terminal</div>',
            unsafe_allow_html=True,
        )
        st.write("")
        mode = st.radio(
            "Mode",
            ["Backtest", "Paper", "Live"],
            horizontal=True,
            help="Backtest = historical simulation. Paper = simulated account. Live = real money (disabled).",
            key="mode",
        )
        page = st.radio("Navigate", PAGES, label_visibility="collapsed", key="page")
        st.divider()
        procs = sources.processes()
        busy = [p["name"] for p in procs if p["name"] != "Dashboard"]
        st.caption(("● " + ", ".join(busy)) if busy else "○ No background jobs running")
        st.caption(f"Data dir: `{DATA}`")
        st.caption("Zero AI/API cost · read-only research outputs")
    return mode, page


# ---------------------------------------------------------------- data selection (backtest)
def account_run():
    runs = cached_runs()
    full = sources.latest_run("account", runs=runs)
    quick = sources.latest_run("account", include_quick=True, runs=runs)
    pick = full or quick
    if not pick:
        return None, None
    return pick, cached_run(pick["path"], pick["mtime"])


def eval_run():
    runs = cached_runs()
    pick = sources.latest_run("evaluation", runs=runs) or sources.latest_run(
        "evaluation", include_quick=True, runs=runs
    )
    if not pick:
        return None, None
    return pick, cached_run(pick["path"], pick["mtime"])


def run_badge(run: dict | None):
    if run is None:
        return
    kind = "QUICK/diagnostic run (small sample)" if run.get("quick") else "Full run"
    st.caption(
        f"Source: `{run['name']}` · {kind} · updated {datetime.fromtimestamp(run['mtime']):%Y-%m-%d %H:%M}"
    )


# ---------------------------------------------------------------- Overview
def page_overview(mode: str):
    st.title("Overview")
    if mode == "Live":
        return live_locked()
    if mode == "Paper":
        return overview_paper()
    return overview_backtest()


def overview_backtest():
    run, res = account_run()
    if not res:
        info_box(
            "No $100-account research run has completed yet. Start one with `python -m quant_ai.research account ...` (see System Health).",
            "warning",
        )
        return
    run_badge(run)
    c1, c2, c3 = st.columns([1, 1, 2])
    window = c1.selectbox(
        "Evaluation window",
        ["final_test", "walk_forward_oos"],
        format_func=lambda w: {
            "final_test": "Final test (untouched)",
            "walk_forward_oos": "Walk-forward out-of-sample",
        }[w],
        help="The final test was never used to pick any setting.",
    )
    profile = c2.selectbox(
        "Risk profile",
        list(res["profiles"]),
        index=min(1, len(res["profiles"]) - 1),
        help="Conservative / balanced / aggressive risk limits (frozen).",
    )
    arms = res["profiles"][profile][window]
    arm = c3.radio(
        "Behaviour",
        list(arms),
        format_func=lambda a: {
            "risk_gated": "Quant AI (risk-gated, may hold cash)",
            "forced_participation_floor": "Hypothetical: forced to trade (floor)",
            "forced_participation_ceiling": "Hypothetical: forced to trade (ceiling)",
        }.get(a, a),
        horizontal=True,
    )
    r = arms[arm]
    eq = series_of(r.get("daily_equity"))
    bm = res["benchmarks"][window]
    spy = series_of(bm.get("SPY_buy_and_hold", {}).get("daily_equity"))
    cash = pd.Series(100.0, index=eq.index) if len(eq) else pd.Series(dtype=float)
    start = float(eq.iloc[0]) if len(eq) else 100.0
    end = float(eq.iloc[-1]) if len(eq) else 100.0
    spy_end = float(spy.iloc[-1]) if len(spy) else None

    k = st.columns(4)
    with k[0]:
        card(
            "Account equity", theme.money(end), f"started {theme.money(start)}", tip=theme.GLOSSARY["equity"]
        )
    with k[1]:
        card(
            "Net profit / loss",
            theme.money(end - start, True),
            theme.pct(end / start - 1) + " after costs",
            theme.tone(end - start),
            theme.GLOSSARY["net_pnl"],
        )
    with k[2]:
        if spy_end is not None:
            diff = end - spy_end
            card(
                "vs S&P 500 (SPY)",
                theme.money(diff, True),
                f"SPY ended {theme.money(spy_end)}",
                theme.tone(diff),
                theme.GLOSSARY["benchmark"],
            )
        else:
            card("vs S&P 500", "n/a", "benchmark unavailable in this run")
    with k[3]:
        card(
            "Worst drop (max drawdown)",
            theme.pct(r.get("max_drawdown"), 1, False),
            f"longest {r.get('longest_drawdown_sessions', 0)} sessions",
            "qa-warn",
            theme.GLOSSARY["max_drawdown"],
        )

    st.write("")
    st.plotly_chart(
        equity_fig(
            {"Quant AI": eq, "S&P 500 (SPY, dividends reinvested)": spy, "Cash": cash},
            "Growth of $100 (historical, not a forecast)",
        ),
        width="stretch",
    )

    left, right = st.columns(2)
    with left:
        st.subheader("What is Quant AI doing?")
        if r.get("cash_only"):
            st.markdown(
                f"{pill('HOLDING CASH', theme.INFO)}  The risk-gated account placed **no trades** in this window.",
                unsafe_allow_html=True,
            )
            rej = r.get("rejections") or {}
            if rej:
                st.caption("Why it stayed in cash (recorded engine rejections):")
                st.dataframe(
                    pd.DataFrame({"Reason": list(rej), "Count": list(rej.values())}),
                    hide_index=True,
                    width="stretch",
                )
        else:
            st.markdown(
                f"**{r.get('trades', 0)}** trades · **{r.get('fills', 0)}** fills · **{r.get('open_positions', 0)}** open at the end."
            )
        st.caption(
            f"Claim status: **{res.get('claim')}**. Quant AI only trades when validated evidence says costs won't eat the edge."
        )
    with right:
        st.subheader("How returns are distributed")
        rows = [
            dist_table("Daily", r.get("daily", {})),
            dist_table("Weekly", r.get("weekly", {})),
            dist_table("Monthly", r.get("monthly", {})),
        ]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        st.caption(
            "Historical resampled periods; short windows mean wide uncertainty. Never a promise of future returns."
        )
    st.info(f"{theme.GLOSSARY['benchmark']} Label: {r.get('label', 'HISTORICAL')}.")


def overview_paper():
    acct = paper.load(DATA)
    if acct is None:
        paper_create_prompt()
        return
    snap = snapshot_dir()
    prices = latest_prices(acct)
    m = paper.mark(acct, prices["px"])
    c = st.columns(5)
    with c[0]:
        card("Account equity", theme.money(m["equity"]), "simulated", tip=theme.GLOSSARY["equity"])
    with c[1]:
        card(
            "Net trading P&L",
            theme.money(m["net_trading_pnl"], True),
            "excludes deposits",
            theme.tone(m["net_trading_pnl"]),
            theme.GLOSSARY["net_pnl"],
        )
    with c[2]:
        card(
            "Cash / buying power", theme.money(m["cash"]), "leverage off", tip=theme.GLOSSARY["buying_power"]
        )
    with c[3]:
        card(
            "Allocated",
            theme.money(m["committed"]),
            f"exposure {theme.money(m['exposure'])}",
            tip=theme.GLOSSARY["exposure"],
        )
    at_risk = sum(
        p["qty"] * max(0.0, p["last_price"] - p["stop"]) for p in acct["positions"].values() if p.get("stop")
    )
    with c[4]:
        card(
            "Money at risk (to stops)",
            theme.money(at_risk),
            "positions without a stop count as full value"
            if any(not p.get("stop") for p in acct["positions"].values())
            else "distance to stop-loss",
            "qa-warn",
        )
    st.markdown(f"Prices: {freshness_pill(prices['state'])} {prices['note']}", unsafe_allow_html=True)
    hist = pd.DataFrame(acct["equity_history"])
    if len(hist) > 1:
        hist["ts"] = pd.to_datetime(hist["ts"])
        fig = go.Figure(
            go.Scatter(
                x=hist["ts"], y=hist["equity"], name="Equity", line={"color": theme.ACCENT, "width": 2.2}
            )
        )
        fig.add_trace(
            go.Scatter(
                x=hist["ts"],
                y=hist["deposited"],
                name="Deposited",
                line={"color": theme.MUTED, "dash": "dot"},
            )
        )
        st.plotly_chart(theme.plotly_layout(fig, 320, "Equity vs money deposited"), width="stretch")
    perf_block(acct, snap)
    st.subheader("Open positions")
    positions_table(acct)
    st.subheader("Latest recorded decision")
    dec = sources.risk_decisions(5)
    if dec.empty:
        st.caption(
            "No engine decisions are recorded yet. Quant AI explains only what the risk engine actually logged."
        )
    else:
        row = dec.iloc[0]
        st.write(
            f"**{row['symbol']}** → **{row['status']}** · {row['reasons'] or 'no reasons recorded'} · {row['time']:%Y-%m-%d %H:%M} UTC"
        )


def perf_block(acct: dict, snap):
    hist = pd.DataFrame(acct["equity_history"])
    if len(hist) < 2:
        st.caption("Performance tables fill in once the account has at least two daily marks.")
        return
    hist["d"] = pd.to_datetime(hist["ts"]).dt.date
    daily = hist.groupby("d").last()
    flows = pd.Series(
        {pd.to_datetime(c["ts"]).date(): c["amount"] for c in acct["contributions"]}, dtype=float
    )
    eq = daily["equity"]
    rows = []
    for lab, f in (("Daily", "D"), ("Weekly", "W"), ("Monthly", "M")):
        s = calc.period_returns(eq, f, flows if len(flows) else None)
        rows.append(
            {
                "Period": lab,
                "Latest": theme.pct(s.iloc[-1]) if len(s) else "n/a",
                "Best": theme.pct(s.max()) if len(s) else "n/a",
                "Worst": theme.pct(s.min()) if len(s) else "n/a",
            }
        )
    t = calc.twr(eq, flows if len(flows) else None)
    rows.append({"Period": "Cumulative (time-weighted)", "Latest": theme.pct(t), "Best": "", "Worst": ""})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def latest_prices(acct: dict) -> dict:
    """Prices for open positions: live (delayed) Yahoo quote if reachable, else snapshot close."""
    syms = tuple(sorted(acct["positions"]))
    px, state, note = {}, "unavailable", "no open positions to price"
    if not syms:
        return {"px": px, "state": "delayed", "note": "No open positions."}
    q = cached_quotes(syms) if st.session_state.get("live_quotes", True) else {}
    for s, v in q.items():
        px[s] = v["price"]
    if px:
        state, note = (
            "delayed",
            f"Yahoo free quotes (~15 min delayed), refreshed every 60 s, last at {datetime.now():%H:%M:%S}.",
        )
    snap = snapshot_dir()
    for s in syms:
        if s not in px and snap:
            b = cached_bars(str(snap), s, "1d")
            if len(b):
                px[s] = float(b["close"].iloc[-1])
                state, note = (
                    "stale",
                    f"Using the last stored daily close ({pd.Timestamp(b['ts'].iloc[-1]):%Y-%m-%d}); live quotes unavailable.",
                )
    return {"px": px, "state": state, "note": note}


def positions_table(acct: dict):
    if not acct["positions"]:
        st.caption("No open positions. Cash is a valid position.")
        return
    rows = []
    for s, p in acct["positions"].items():
        rows.append(
            {
                "Symbol": s,
                "Side": "▲ LONG" if p["side"] == "long" else "▼ SHORT",
                "Qty": round(p["qty"], 6),
                "Entry": round(p["avg_price"], 4),
                "Last": round(p.get("last_price", p["avg_price"]), 4),
                "Unrealized P&L": round(p.get("unrealized_usd", 0), 2),
                "Stop": p.get("stop"),
                "Target": p.get("target"),
                "Leverage": f"{p['leverage']}x",
                "Liquidation": p.get("liquidation_price") or "none (1x)",
                "Strategy": p["strategy"],
            }
        )
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def paper_create_prompt():
    st.info("No simulated account exists yet. Create one to practise exactly as you would with real money.")
    amt = st.number_input("Starting balance (simulated $)", 10.0, 100000.0, 100.0, 10.0)
    if st.button("Create $ paper account", type="primary"):
        paper.save(DATA, paper.new_account(amt))
        st.rerun()


def live_locked():
    st.markdown(
        '<div class="qa-lock"><h2>🔒 Live trading is disabled</h2><p>No broker is connected, no credentials are stored, and real-money execution requires your explicit authorisation in a later phase.<br>Paper Trading uses the same screens so switching later needs no redesign.</p></div>',
        unsafe_allow_html=True,
    )
    st.caption(
        "Requirements before this unlocks: verified broker eligibility, negative-balance protection, passing backtests, a paper-trading track record, and your written approval."
    )


# ---------------------------------------------------------------- Paper trading
def page_paper(mode: str):
    st.title("Paper Trading")
    if mode == "Live":
        return live_locked()
    banner("Paper")
    acct = paper.load(DATA)
    if acct is None:
        return paper_create_prompt()
    st.session_state.setdefault("live_quotes", True)
    st.toggle(
        "Fetch live (delayed) Yahoo quotes",
        key="live_quotes",
        help="Free, unofficial and ~15 minutes delayed. Turn off to use stored closes only.",
    )
    prices = latest_prices(acct)
    m = paper.mark(acct, prices["px"])
    st.markdown(f"Data: {freshness_pill(prices['state'])} {prices['note']}", unsafe_allow_html=True)
    k = st.columns(4)
    with k[0]:
        card("Equity", theme.money(m["equity"]), "", tip=theme.GLOSSARY["equity"])
    with k[1]:
        card(
            "Realized P&L",
            theme.money(m["realized"], True),
            "closed trades, after costs",
            theme.tone(m["realized"]),
        )
    with k[2]:
        card(
            "Unrealized P&L",
            theme.money(m["unrealized"], True),
            "open positions",
            theme.tone(m["unrealized"]),
        )
    with k[3]:
        card(
            "Buying power",
            theme.money(m["buying_power"]),
            "no leverage in paper v1",
            tip=theme.GLOSSARY["buying_power"],
        )
    st.write("")
    ticket, book = st.columns([1, 2])
    with ticket:
        st.subheader("Order ticket")
        snap = snapshot_dir()
        syms = sorted({p.parent.parent.name for p in []}) or [
            "SPY",
            "QQQ",
            "AAPL",
            "NVDA",
            "MSFT",
            "GLD",
            "TLT",
            "IWM",
        ]
        sym = st.selectbox("Symbol", syms)
        side = st.radio(
            "Side",
            ["long", "short"],
            horizontal=True,
            format_func=str.upper,
            help="Shorts are refused: availability for a small retail account is unverified.",
        )
        notional = st.number_input("Amount ($)", 0.0, 100000.0, 10.0, 1.0)
        last = prices["px"].get(sym)
        if last is None and snap:
            b = cached_bars(str(snap), sym, "1d")
            last = float(b["close"].iloc[-1]) if len(b) else None
        px = st.number_input(
            "Reference price",
            0.0,
            1e7,
            float(last or 0.0),
            0.01,
            help="Auto-filled from the latest available price; edit only for what-if tests.",
        )
        stop = st.number_input("Stop-loss (0 = none)", 0.0, 1e7, 0.0, 0.01)
        tgt = st.number_input("Take-profit (0 = none)", 0.0, 1e7, 0.0, 0.01)
        lev = st.select_slider(
            "Leverage",
            [1, 2, 3, 5, 10],
            1,
            help=theme.GLOSSARY["leverage"]
            + " Paper v1 accepts 1x only; leverage is studied in the research lab.",
        )
        ks = sources.kill_switch_status()
        st.caption(f"Kill switch: **{ks['state']}** · data freshness: **{prices['state']}**")
        if st.button("Submit simulated order", type="primary", width="stretch"):
            try:
                paper.submit(
                    acct,
                    paper.Order(
                        sym,
                        side,
                        notional,
                        px,
                        datetime.now().isoformat(),
                        stop=stop or None,
                        target=tgt or None,
                        leverage=lev,
                    ),
                    freshness=prices["state"],
                    kill_switch="clear" if ks["state"] in ("clear", "unavailable") else ks["state"],
                )
                paper.save(DATA, acct)
                st.success("Filled (simulated).")
                st.rerun()
            except paper.PaperError as e:
                paper.save(DATA, acct)
                st.error(f"Order refused: {e}")
    with book:
        st.subheader("Open positions")
        positions_table(acct)
        for s in list(acct["positions"]):
            if st.button(f"Close {s} at market", key=f"close_{s}"):
                paper.close(acct, s, prices["px"].get(s) or acct["positions"][s]["avg_price"], "manual_close")
                paper.save(DATA, acct)
                st.rerun()
        st.subheader("Recent orders")
        orders = pd.DataFrame(acct["orders"][-15:][::-1])
        st.dataframe(
            orders.drop(columns=[c for c in ("rationale",) if c in orders], errors="ignore")
            if len(orders)
            else orders,
            hide_index=True,
            width="stretch",
        )
        st.subheader("Live activity")
        for a in acct["activity"][-8:][::-1]:
            st.caption(f"`{a['ts'][:19]}` · {a['event']} · {a['detail']}")
    st.caption(
        f"Costs: assumed {acct['cost_bps_per_side']} bps per side (spread + slippage), not measured. Funding/financing: 0 (1x spot only). Simulated; no broker exists."
    )


# ---------------------------------------------------------------- Strategy lab
def flatten(obj, prefix="") -> list[dict]:
    """Find the first list-of-dicts inside a nested structure (for generic tables)."""
    if isinstance(obj, list) and obj and isinstance(obj[0], dict):
        return [{k: v for k, v in r.items() if not isinstance(v, (dict, list))} for r in obj]
    if isinstance(obj, dict):
        for v in obj.values():
            out = flatten(v)
            if out:
                return out
    return []


def page_lab(mode: str):
    st.title("Strategy Performance Lab")
    if mode == "Live":
        return live_locked()
    run, res = eval_run()
    arun, ares = account_run()
    if not res:
        info_box(
            "No strategy evaluation has completed yet. The full run writes `data/reports/yahoo-evaluation/results.json`; this page fills in automatically.",
            "warning",
        )
    else:
        run_badge(run)
        st.caption(
            f"Verdict: **{res.get('claim')}** · trials tested: {res.get('trial_count')} (all counted in the multiple-testing gates)."
        )
        rows = []
        for s in res["strategies"]:
            ft = s.get("final_test", {}).get("metrics", {})
            rows.append(
                {
                    "Style": s["style"],
                    "Cohort": s.get("cohort"),
                    "Timeframe": s["timeframe"],
                    "Strategy": s["strategy"],
                    "Symbols": len(s.get("symbols", [])),
                    "Net return": ft.get("net_return"),
                    "Max drawdown": ft.get("max_drawdown"),
                    "Sharpe": ft.get("sharpe"),
                    "Sortino": ft.get("sortino"),
                    "Win rate": ft.get("win_rate"),
                    "Profit factor": ft.get("profit_factor"),
                    "Trades": ft.get("trade_count"),
                    "Avg win $": ft.get("average_win_usd"),
                    "Avg loss $": ft.get("average_loss_usd"),
                    "Costs $": ft.get("costs_usd"),
                    "Capital utilisation": ft.get("capital_utilization"),
                    "Enough data?": "no" if ft.get("insufficient_sample") else "yes",
                    "Verdict": s.get("final_test", {}).get("claim", {}).get("verdict"),
                }
            )
        df = pd.DataFrame(rows)
        f = st.columns(4)
        sty = f[0].multiselect(
            "Trading horizon",
            sorted(df["Style"].unique()),
            default=sorted(df["Style"].unique()),
            help="Day = flat by the close; swing = days; longer-term = weeks.",
        )
        tfs = f[1].multiselect(
            "Timeframe", sorted(df["Timeframe"].unique()), default=sorted(df["Timeframe"].unique())
        )
        sts = f[2].multiselect(
            "Strategy", sorted(df["Strategy"].unique()), default=sorted(df["Strategy"].unique())
        )
        coh = f[3].multiselect(
            "Instrument type",
            sorted(df["Cohort"].dropna().unique()),
            default=sorted(df["Cohort"].dropna().unique()),
            help="'ordinary' = stocks/ETFs; leveraged/inverse ETFs are separate.",
        )
        view = df[
            df["Style"].isin(sty)
            & df["Timeframe"].isin(tfs)
            & df["Strategy"].isin(sts)
            & df["Cohort"].isin(coh)
        ]
        st.dataframe(
            view,
            hide_index=True,
            width="stretch",
            column_config={
                "Net return": st.column_config.NumberColumn(format="%.2f%%", help=theme.GLOSSARY["net_pnl"]),
                "Max drawdown": st.column_config.NumberColumn(
                    format="%.1f%%", help=theme.GLOSSARY["max_drawdown"]
                ),
                "Sharpe": st.column_config.NumberColumn(format="%.2f", help=theme.GLOSSARY["sharpe"]),
                "Sortino": st.column_config.NumberColumn(format="%.2f", help=theme.GLOSSARY["sortino"]),
                "Win rate": st.column_config.NumberColumn(format="%.0f%%", help=theme.GLOSSARY["win_rate"]),
                "Profit factor": st.column_config.NumberColumn(
                    format="%.2f", help=theme.GLOSSARY["profit_factor"]
                ),
            },
        )
        st.caption(
            "Percent columns above are stored as fractions in the research output; tables here show the raw stored values scaled for display only where marked. Strategies on the same symbols are highly correlated - rows are NOT independent evidence."
        )
        with st.expander(
            "Advanced: cost sensitivity (0.5x to 4x costs, +1 bar delay) and walk-forward folds"
        ):
            pick = st.selectbox(
                "Row",
                range(len(res["strategies"])),
                format_func=lambda i: (
                    f"{res['strategies'][i]['style']} · {res['strategies'][i]['timeframe']} · {res['strategies'][i]['strategy']}"
                ),
            )
            sens = res["strategies"][pick].get("sensitivity", [])
            if sens:
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "Cost x": x["cost_scale"],
                                "Extra delay bars": x["extra_delay_bars"],
                                "Net return": x["metrics"].get("net_return"),
                                "Trades": x["metrics"].get("trade_count"),
                            }
                            for x in sens
                        ]
                    ),
                    hide_index=True,
                )
            st.json(res["strategies"][pick].get("bootstrap", {}), expanded=False)
        anomalies = res.get("anomalies", {})
        with st.expander("Anomaly detection results"):
            st.write(
                f"Verdict: **{anomalies.get('claim')}** · hypotheses tested: {anomalies.get('family_size')} (matched-null, FDR-controlled, frozen holdout)."
            )
            st.json(anomalies, expanded=False)
    st.subheader("Overlay: $100 account profiles vs benchmarks")
    if not ares:
        info_box("No $100-account study yet; overlays appear when it completes.", "warning")
        return
    run_badge(arun)
    window = st.radio("Window", ["final_test", "walk_forward_oos"], horizontal=True)
    opts = {}
    for p, w in ares["profiles"].items():
        for a, r in w[window].items():
            opts[f"{p} · {a}"] = series_of(r.get("daily_equity"))
    for b, r in ares["benchmarks"][window].items():
        if isinstance(r, dict) and "daily_equity" in r:
            opts[f"benchmark · {b}"] = series_of(r["daily_equity"])
    chosen = st.multiselect(
        "Curves to overlay",
        list(opts),
        default=[k for k in opts if "balanced · risk_gated" in k or "SPY" in k][:3] or list(opts)[:3],
    )
    st.plotly_chart(
        equity_fig({k: opts[k] for k in chosen}, "Equity from $100 (historical)"), width="stretch"
    )
    comp = []
    for p, w in ares["profiles"].items():
        for a, r in w[window].items():
            comp.append(
                {
                    "Profile": p,
                    "Arm": a,
                    "Ending equity": r.get("ending_equity_usd"),
                    "Max drawdown": r.get("max_drawdown"),
                    "Trades": r.get("trades"),
                    "Fills": r.get("fills"),
                    "Halted": r.get("halted"),
                    "Cash only": r.get("cash_only"),
                }
            )
    st.dataframe(pd.DataFrame(comp), hide_index=True, width="stretch")
    st.caption(
        "Profiles share the same market data and are correlated; treat them as variants of one experiment, not independent proof."
    )
    with st.expander("Advanced: size × allocation × leverage grid (selected configurations)"):
        g = flatten(ares.get("grid", {}).get("ordinary", {}).get("selected"))
        trials = flatten(ares.get("grid", {}).get("ordinary", {}).get("trials"))
        st.write(
            f"Configurations tried: **{ares.get('grid_trial_count')}** · multiple-testing family size: **{ares.get('family_size')}**"
        )
        if g:
            st.dataframe(pd.DataFrame(g), hide_index=True)
        if trials:
            st.dataframe(pd.DataFrame(trials), hide_index=True, height=260)
        st.caption(
            "Leverage rows are HYPOTHETICAL scenarios unless the instrument is a real leveraged ETF; broker rules are unverified (Phase 7)."
        )


# ---------------------------------------------------------------- Opportunities
def describe(df: pd.DataFrame) -> dict | None:
    from quant_ai import indicators as ind

    if len(df) < 60:
        return None
    c = df["close"].astype(float)
    ret = c.pct_change()
    z = ind.robust_zscore(ret, 100)
    rel = ind.relative_volume(df["volume"].astype(float), 20)
    atr = ind.atr(df["high"].astype(float), df["low"].astype(float), c, 14)
    last = len(df) - 1
    return {
        "Last": float(c.iloc[last]),
        "1-bar move": float(ret.iloc[last]),
        "Move z-score": float(z.iloc[last]),
        "RSI(14)": float(ind.rsi(c, 14).iloc[last]),
        "Rel. volume": float(rel.iloc[last]),
        "ATR %": float(atr.iloc[last] / c.iloc[last]),
        "Trend (50>200)": "up"
        if c.rolling(50).mean().iloc[last] > c.rolling(200).mean().iloc[last]
        else "down",
    }


def page_opps(mode: str):
    st.title("Market Scanner & Opportunities")
    if mode == "Live":
        return live_locked()
    snap = snapshot_dir()
    if not snap:
        info_box(
            "No research snapshot found. Create one with `python -m quant_ai.research snapshot ...`.",
            "warning",
        )
        return
    _, res = eval_run()
    verdict = (res or {}).get("claim", "unknown")
    st.markdown(
        f"{pill('STAY IN CASH', theme.INFO)} Quant AI proposes no trade unless a validated, cost-surviving edge exists. Current research verdict: **{verdict}**.",
        unsafe_allow_html=True,
    )
    tf = st.radio("Timeframe", ["1d", "1h"], horizontal=True)
    universe = _snapshot_symbols(snap, tf)
    rows = []
    for s in universe:
        d = describe(cached_bars(str(snap), s, tf))
        if d:
            rows.append({"Symbol": s, **d})
    if not rows:
        info_box("Not enough stored history to describe markets.", "warning")
        return
    df = pd.DataFrame(rows)
    df["Condition"] = df.apply(
        lambda r: (
            "unusual move"
            if abs(r["Move z-score"]) >= 3
            else "heavy volume"
            if r["Rel. volume"] >= 3
            else "overbought"
            if r["RSI(14)"] >= 70
            else "oversold"
            if r["RSI(14)"] <= 30
            else "normal"
        ),
        axis=1,
    )
    st.caption(
        f"Descriptive market conditions from stored {tf} bars (as of the snapshot). These are observations, NOT trade signals: no strategy has passed validation."
    )
    f = st.columns(3)
    cond = f[0].multiselect(
        "Condition", sorted(df["Condition"].unique()), default=sorted(df["Condition"].unique())
    )
    show = df[df["Condition"].isin(cond)].sort_values("Move z-score", key=abs, ascending=False)
    st.dataframe(
        show,
        hide_index=True,
        width="stretch",
        column_config={
            "1-bar move": st.column_config.NumberColumn(format="%.2f%%"),
            "ATR %": st.column_config.NumberColumn(format="%.2f%%"),
            "Move z-score": st.column_config.NumberColumn(
                help="How unusual the latest move is versus its own recent history. |z| >= 3 is rare."
            ),
            "Rel. volume": st.column_config.NumberColumn(
                help="Volume vs its 20-bar average. 3 = three times normal."
            ),
        },
    )
    st.subheader("Why trades were accepted or rejected (recorded engine decisions)")
    dec = sources.risk_decisions(200)
    if dec.empty:
        st.caption("No recorded decisions yet.")
    else:
        agg = (
            dec.assign(reason=dec["reasons"].replace("", "none"))
            .groupby(["status", "reason"])
            .size()
            .reset_index(name="count")
            .sort_values("count", ascending=False)
        )
        st.dataframe(agg, hide_index=True, width="stretch")
    st.subheader("Asset detail")
    c = st.columns([1, 1, 1, 1])
    sym = c[0].selectbox("Asset", universe)
    tfd = c[1].selectbox("Chart timeframe", ["1d", "1h", "5m", "1m"])
    bars_n = c[2].slider("Bars shown", 60, 600, 180, 20)
    overlays = c[3].multiselect("Overlays", ["SMA 20", "SMA 50", "Bollinger"], default=["SMA 20"])
    asset_chart(snap, sym, tfd, bars_n, overlays)


@st.cache_data(ttl=600, show_spinner=False)
def _snapshot_symbols(snap, tf: str) -> list[str]:
    import pathlib

    from quant_ai.data.models import Timeframe  # noqa: F401

    out = []
    base = pathlib.Path(snap) / "ohlcv" / "id-7961686f6f"
    if base.is_dir():
        for d in sorted(base.iterdir()):
            try:
                out.append(bytes.fromhex(d.name.removeprefix("id-")).decode())
            except ValueError:
                continue
    return out or ["SPY", "QQQ", "AAPL", "NVDA", "MSFT"]


def asset_chart(snap, sym: str, tf: str, n: int, overlays: list[str]):
    df = cached_bars(str(snap), sym, tf)
    if df.empty:
        st.warning(f"No stored {tf} bars for {sym}.")
        return
    from quant_ai import indicators as ind

    d = df.tail(n).copy()
    full_c = df["close"].astype(float)
    now = datetime.now(tz=pd.Timestamp.now(tz="UTC").tzinfo)
    last_end = pd.Timestamp(d["ts"].iloc[-1]).to_pydatetime() + timedelta(
        seconds={"1d": 86400, "1h": 3600, "5m": 300, "1m": 60}[tf]
    )
    fresh = calc.classify_freshness(
        last_end, now, {"1d": 86400, "1h": 3600, "5m": 300, "1m": 60}[tf], market_open=False
    )
    st.markdown(
        f"{freshness_pill(fresh)} newest stored bar: {pd.Timestamp(d['ts'].iloc[-1]):%Y-%m-%d %H:%M} UTC · source: Yahoo snapshot (free, unofficial)",
        unsafe_allow_html=True,
    )
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.78, 0.22], vertical_spacing=0.02)
    fig.add_trace(
        go.Candlestick(
            x=d["ts"],
            open=d["open"],
            high=d["high"],
            low=d["low"],
            close=d["close"],
            name=sym,
            increasing_line_color=theme.PROFIT,
            decreasing_line_color=theme.LOSS,
        ),
        1,
        1,
    )
    if "SMA 20" in overlays:
        fig.add_trace(
            go.Scatter(
                x=d["ts"],
                y=ind.sma(full_c, 20).tail(n),
                name="SMA 20",
                line={"color": theme.WARN, "width": 1.3},
            ),
            1,
            1,
        )
    if "SMA 50" in overlays:
        fig.add_trace(
            go.Scatter(
                x=d["ts"],
                y=ind.sma(full_c, 50).tail(n),
                name="SMA 50",
                line={"color": theme.INFO, "width": 1.3},
            ),
            1,
            1,
        )
    if "Bollinger" in overlays:
        bb = ind.bollinger(full_c, 20, 2.0).tail(n)
        for col in bb.columns[:3]:
            fig.add_trace(
                go.Scatter(
                    x=d["ts"],
                    y=bb[col],
                    name=str(col),
                    line={"color": theme.MUTED, "width": 1, "dash": "dot"},
                ),
                1,
                1,
            )
    colors = [theme.PROFIT if c >= o else theme.LOSS for o, c in zip(d["open"], d["close"], strict=False)]
    fig.add_trace(go.Bar(x=d["ts"], y=d["volume"], marker_color=colors, name="Volume", opacity=0.5), 2, 1)
    fig.update_layout(xaxis_rangeslider_visible=False, showlegend=True)
    st.plotly_chart(theme.plotly_layout(fig, 520), width="stretch")
    st.caption(
        "Stored prices are split-adjusted, not dividend-adjusted. Missing hourly bars are listed in the data validation report."
    )


# ---------------------------------------------------------------- Trade history
def page_history(mode: str):
    st.title("Trade History & Decision Transparency")
    if mode == "Live":
        return live_locked()
    if mode == "Backtest":
        run, res = account_run()
        if res:
            run_badge(run)
            rows = [
                {
                    "Profile": p,
                    "Window": w,
                    "Arm": a,
                    "Trades": r.get("trades"),
                    "Fills": r.get("fills"),
                    "Rejections": sum((r.get("rejections") or {}).values()),
                }
                for p, ws in res["profiles"].items()
                for w, arms in ws.items()
                for a, r in arms.items()
            ]
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        st.info(
            "Per-trade records (entry reason, size, costs, exit reason) are not yet exported by the research runs - only counts. Individual backtest trades will appear here once the engine exports its ledger. Nothing is reconstructed or guessed."
        )
    acct = paper.load(DATA)
    st.subheader("Simulated trades")
    if acct is None or not acct["closed_trades"]:
        st.caption("No closed paper trades yet.")
    else:
        for t in acct["closed_trades"][::-1]:
            with st.expander(
                f"{t['symbol']} · {t['strategy']} · net {theme.money(t['net_pnl_usd'], True)} · {t['close_reason']}"
            ):
                a, b = st.columns(2)
                a.markdown(f"**Why opened:** {t['open_rationale']}")
                a.markdown(f"**Why closed:** {t['close_reason']}")
                a.markdown(
                    f"**Size/leverage:** {t['qty']:.6f} units at {t['leverage']}x (chosen manually; no automatic sizing recorded)"
                )
                b.markdown(f"**Entry / exit:** {t['entry_price']:.4f} → {t['exit_price']:.4f}")
                b.markdown(
                    f"**Costs:** entry ${t['expected_entry_cost_usd']:.4f} (assumed) · exit ${t['actual_exit_cost_usd']:.4f} · financing ${t['financing_usd']:.4f}"
                )
                b.markdown(
                    f"**Gross / net P&L:** {theme.money(t['gross_pnl_usd'], True)} / {theme.money(t['net_pnl_usd'], True)}"
                )
    st.subheader("Recorded risk-engine decisions")
    dec = sources.risk_decisions(100)
    if dec.empty:
        st.caption("None recorded.")
    else:
        st.dataframe(dec.drop(columns=["raw"]), hide_index=True, width="stretch")
        st.caption(
            "These come from the append-only risk journal. HYPOTHETICAL = produced by planning/research runs, not by live execution."
        )
    st.subheader("Activity timeline")
    if acct:
        for a in acct["activity"][::-1][:40]:
            st.caption(f"`{a['ts'][:19]}` · **{a['event']}** · {a['detail']}")


# ---------------------------------------------------------------- Capital
def page_capital(mode: str):
    st.title("Capital Management")
    if mode == "Live":
        return live_locked()
    acct = paper.load(DATA)
    if acct is None:
        st.info("Capital tools use the simulated paper account. Create it from Paper Trading.")
        return
    prices = latest_prices(acct)
    m = paper.mark(acct, prices["px"])
    k = st.columns(4)
    with k[0]:
        card(
            "Total deposited",
            theme.money(m["deposited"]),
            f"initial {theme.money(acct['initial_usd'])} + {len(acct['contributions'])} deposits",
        )
    with k[1]:
        card("Account equity", theme.money(m["equity"]), tip=theme.GLOSSARY["equity"])
    with k[2]:
        card(
            "Trading P&L (excl. deposits)",
            theme.money(m["net_trading_pnl"], True),
            "",
            theme.tone(m["net_trading_pnl"]),
            theme.GLOSSARY["net_pnl"],
        )
    hist = pd.DataFrame(acct["equity_history"])
    eqd = pd.Series(hist["equity"].values, index=pd.to_datetime(hist["ts"]).dt.date).groupby(level=0).last()
    flows = pd.Series(
        {pd.to_datetime(c["ts"]).date(): c["amount"] for c in acct["contributions"]}, dtype=float
    )
    t = calc.twr(eqd, flows if len(flows) else None) if len(eqd) > 1 else None
    mw = calc.mwr_from_ledger(
        acct["initial_usd"],
        pd.to_datetime(acct["created_at"]).date(),
        [(pd.to_datetime(c["ts"]).date(), c["amount"]) for c in acct["contributions"]],
        m["equity"],
        date.today(),
    )
    with k[3]:
        card(
            "Time-weighted / money-weighted",
            f"{theme.pct(t)} / {theme.pct(mw)}",
            "needs >= 30 days and a deposit for money-weighted"
            if mw is None
            else "annualised money-weighted",
            tip=theme.GLOSSARY["twr"] + " " + theme.GLOSSARY["mwr"],
        )
    st.subheader("Record a deposit")
    st.caption(
        "You plan roughly $100 every two weeks. This only RECORDS a deposit you made yourself in the simulation; the app never moves money."
    )
    last = (
        pd.to_datetime(acct["contributions"][-1]["ts"])
        if acct["contributions"]
        else pd.to_datetime(acct["created_at"])
    )
    st.caption(
        f"Next suggested contribution date: **{(last + timedelta(days=14)):%Y-%m-%d}** (reminder only)."
    )
    c1, c2 = st.columns([1, 2])
    amt = c1.number_input("Amount ($)", 0.0, 100000.0, 100.0, 10.0)
    if c2.button("Record deposit (simulated)"):
        try:
            paper.deposit(acct, amt)
            paper.record_equity(acct, prices["px"])
            paper.save(DATA, acct)
            st.rerun()
        except paper.PaperError as e:
            st.error(str(e))
    if acct["contributions"]:
        st.dataframe(pd.DataFrame(acct["contributions"]), hide_index=True, width="stretch")
    st.subheader("Hypothetical growth (not a forecast)")
    c = st.columns(3)
    rate = c[0].slider(
        "Assumed annual return",
        -0.5,
        1.0,
        0.0,
        0.01,
        format="%.0f%%" if False else "%.2f",
        help="Your assumption. Quant AI has no validated return to plug in.",
    )
    yrs = c[1].slider("Years", 0.5, 10.0, 3.0, 0.5)
    contrib = c[2].number_input("Contribution ($ every 14 days)", 0.0, 10000.0, 100.0, 10.0)
    proj = calc.hypothetical_projection(acct["initial_usd"], contrib, 14, rate, yrs)
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=proj["day"] / 365.25,
            y=proj["balance"],
            name="Balance (hypothetical)",
            line={"color": theme.ACCENT},
        )
    )
    fig.add_trace(
        go.Scatter(
            x=proj["day"] / 365.25,
            y=proj["deposited"],
            name="Deposited",
            line={"color": theme.MUTED, "dash": "dot"},
        )
    )
    st.plotly_chart(
        theme.plotly_layout(fig, 320, "HYPOTHETICAL: balance at the return you assumed"),
        width="stretch",
    )
    st.warning(
        "HYPOTHETICAL. The return rate is your input. Most of a small account's growth comes from deposits, not from trading."
    )
    st.subheader("Capital scaling")
    sc = calc.scaling_table([100, 250, 500, 1000, 5000], rate, 0.0, 0)
    sc["pnl_at_return"] = sc["pnl_at_return"].round(2)
    st.dataframe(
        sc[["balance", "pnl_at_return"]].rename(
            columns={"balance": "Balance $", "pnl_at_return": "P&L per year at assumed return $"}
        ),
        hide_index=True,
    )
    st.caption(
        "Percent returns do not scale perfectly: minimum order sizes bind at small balances, while liquidity and slippage matter more at large ones."
    )


# ---------------------------------------------------------------- Risk
def page_risk(mode: str):
    st.title("Risk Management Center")
    if mode == "Live":
        return live_locked()
    ks = sources.kill_switch_status()
    colour = (
        theme.LOSS if ks["state"] == "ENGAGED" else theme.PROFIT if ks["state"] == "clear" else theme.MUTED
    )
    st.markdown(f"Kill switch: {pill(ks['state'], colour)} {ks['detail']}", unsafe_allow_html=True)
    st.caption(
        "Reset only via the CLI with the confirmation token; this dashboard cannot reset or disable it."
    )
    try:
        from quant_ai.config import PROFILES

        prof = pd.DataFrame(
            [
                {"Profile": n, **{k: v for k, v in vars(p).items() if not k.startswith("_")}}
                if hasattr(p, "__dict__")
                else {"Profile": n, **p.model_dump()}
                for n, p in PROFILES.items()
            ]
        )
        with st.expander("Risk limits by profile (frozen)", expanded=True):
            st.dataframe(prof, hide_index=True, width="stretch")
    except Exception as e:
        st.caption(f"Profiles unavailable: {type(e).__name__}")
    acct = paper.load(DATA)
    st.subheader("Paper account exposure")
    if acct and acct["positions"]:
        m = paper.mark(acct, latest_prices(acct)["px"])
        rows = [
            {
                "Symbol": s,
                "Value $": p["qty"] * p.get("last_price", p["avg_price"]),
                "Share of equity": p["qty"] * p.get("last_price", p["avg_price"]) / m["equity"],
                "Leverage": p["leverage"],
                "Liquidation": "none (1x)",
            }
            for s, p in acct["positions"].items()
        ]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        top = max(r["Share of equity"] for r in rows)
        st.write(
            f"Concentration: largest position is **{theme.pct(top, 0, False)}** of equity. Cash share **{theme.pct(m['cash'] / m['equity'], 0, False)}**. Available margin: none (1x only)."
        )
    else:
        st.caption("No open paper positions: 100% cash, zero exposure, zero liquidation risk.")
    run, res = account_run()
    if res:
        st.subheader("Research risk statistics ($100 account study)")
        run_badge(run)
        rows = []
        for p, ws in res["profiles"].items():
            r = ws["final_test"]["risk_gated"]
            lf = r.get("loss_first_passage") or {}
            rows.append(
                {
                    "Profile": p,
                    "Max drawdown": r.get("max_drawdown"),
                    "Longest drawdown (sessions)": r.get("longest_drawdown_sessions"),
                    "Halted": r.get("halted"),
                    "Chance of ever losing 20% / 50% / 80% (1y,3y)": str({k: v for k, v in lf.items()})[:120],
                }
            )
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        st.caption(
            "Chances come from block-bootstrap resampling of one historical window: an estimate under stated assumptions, not a probability about the future."
        )
    st.subheader("Rejected trades")
    dec = sources.risk_decisions(200)
    rej = dec[dec["status"] == "rejected"] if not dec.empty else dec
    if rej.empty:
        st.caption("No rejections recorded.")
    else:
        st.dataframe(rej.drop(columns=["raw"]).head(50), hide_index=True, width="stretch")
    st.error(
        "Hard rule for live trading: you must never owe more than you deposited. Instruments without VERIFIED negative-balance protection stay ineligible for live execution, however good their backtests look."
    )


# ---------------------------------------------------------------- System health
@st.fragment(run_every="30s")
def system_body():
    procs = sources.processes()
    st.subheader("Background processes")
    if procs:
        st.dataframe(pd.DataFrame(procs), hide_index=True, width="stretch")
    else:
        st.caption("No research jobs are running.")
    man = sources.read_manifest()
    prog = sources.acquisition_progress(man)
    st.subheader("Data acquisition")
    if prog.empty:
        st.caption("No acquisition manifest found.")
    else:
        prog["total"] = prog["complete"] + prog["pending"] + prog["error"]
        prog["done %"] = (100 * prog["complete"] / prog["total"]).round(0)
        st.dataframe(
            prog,
            hide_index=True,
            width="stretch",
            column_config={
                "done %": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%d%%")
            },
        )
        size = sources.dir_size_bytes(DATA / "ohlcv") + sources.dir_size_bytes(DATA / "snapshots")
        st.progress(
            min(1.0, size / 2e9),
            text=f"Storage {size / 1e6:,.0f} MB of the 2,000 MB budget (hard stop at 1,600 MB)",
        )
        errs = [(k, v.get("errors")) for k, v in (man or {}).get("series", {}).items() if v.get("errors")]
        if errs:
            st.warning(f"{len(errs)} series have recorded errors (resume retries them).")
    st.caption("Log tail (acquisition):")
    st.code("\n".join(sources.tail(DATA / "logs" / "tier1.log", 6)) or "(no log yet)")


def page_system(mode: str):
    st.title("System Health")
    system_body()
    runs = cached_runs()
    st.subheader("Research runs")
    if runs:
        st.dataframe(
            pd.DataFrame(
                [
                    {k: r.get(k) for k in ("name", "kind", "status", "quick", "claim")}
                    | {
                        "updated": datetime.fromtimestamp(r["mtime"]).strftime("%Y-%m-%d %H:%M")
                        if r["mtime"]
                        else ""
                    }
                    for r in runs
                ]
            ),
            hide_index=True,
            width="stretch",
        )
    snap = snapshot_dir()
    st.subheader("Data coverage & freshness")
    if snap and (snap / "validation.json").is_file():
        v = sources.load_json(snap / "validation.json") or {}
        st.caption(f"Snapshot `{snap.name}` · earliest usable start per timeframe:")
        eus = v.get("earliest_usable_start") or v.get("summary", {}).get("earliest_usable_start")
        if eus:
            st.json(eus, expanded=False)
        else:
            st.caption("See validation.md in the snapshot folder.")
    else:
        st.caption("No validated snapshot found.")
    st.subheader("Paper-trading readiness")
    checks = {
        "Paper account exists": paper.load(DATA) is not None,
        "Kill switch readable": sources.kill_switch_status()["state"] != "unavailable",
        "Research snapshot available": snap is not None,
        "Full $100 account study completed": sources.latest_run("account", runs=runs) is not None,
        "Full strategy evaluation completed": sources.latest_run("evaluation", runs=runs) is not None,
        "Validated edge (claim gates passed)": False,
        "Live trading enabled": paper.LIVE_ENABLED,
    }
    for k, v in checks.items():
        st.markdown(
            ("✅ " if v else "⬜ ") + k + ("  (must stay off)" if k == "Live trading enabled" else "")
        )
    st.caption(
        "Paper trading works now for practice. Quant AI will not auto-trade until a strategy passes every validation gate."
    )


# ---------------------------------------------------------------- main
def main():
    mode, page = sidebar()
    if page != "Overview" and mode != "Live":
        banner(mode)
    elif page == "Overview" and mode != "Live":
        banner(mode)
    {
        "Overview": page_overview,
        "Paper Trading": page_paper,
        "Strategy Lab": page_lab,
        "Opportunities": page_opps,
        "Trade History": page_history,
        "Capital": page_capital,
        "Risk Center": page_risk,
        "System Health": page_system,
    }[page](mode)
    st.divider()
    st.caption(
        "Quant AI · research software, not investment advice · no result here is a promise of future returns."
    )


if __name__ == "__main__":
    main()
