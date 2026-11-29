"""Build and gate a portfolio plan from the local scanner and its cached bars."""

from collections import Counter
from dataclasses import asdict, replace
from math import isfinite

import numpy as np
from pydantic import ValidationError

from quant_ai.anomaly.base import bar_context
from quant_ai.backtest import HISTORICAL, NO_CLAIM, SYNTHETIC
from quant_ai.backtest.costs import CostModel
from quant_ai.backtest.engine import RAW, SPLIT_ADJUSTED, MarketSeries
from quant_ai.config import LeverageConfig
from quant_ai.data.calendar import completed_bars
from quant_ai.data.models import DataClass, Timeframe
from quant_ai.portfolio.allocator import Candidate, allocate, portfolio_statistics, rank_opportunities
from quant_ai.portfolio.stress import stress_plan
from quant_ai.risk import EvidenceStatus, OrderProposal, PortfolioState, PositionExposure, Style
from quant_ai.risk.correlation import completed_returns, correlate
from quant_ai.risk.engine import cash_required, order_cost, participation_cost
from quant_ai.risk.market import spread_statistics
from quant_ai.risk.models import style_for
from quant_ai.risk.sizing import shrink_edge, size_opportunity
from quant_ai.scanner.config import ScannerConfig
from quant_ai.scanner.scan import load_context, run_scan


def build_plan(
    store,
    watchlist,
    engine,
    capital,
    as_of,
    assumed_edges,
    *,
    scanner=None,
    costs=None,
    leverage=None,
    instrument="spot",
    edge_evidence=None,
    candidate_assumptions=None,
):
    if not isfinite(capital) or capital <= 0:
        raise ValueError("capital must be finite and positive")
    costs = costs or CostModel()
    leverage = leverage or LeverageConfig()
    scanner = scanner or ScannerConfig()
    config = engine.config
    items = {item.symbol: item for item in watchlist}
    scan = run_scan(store, watchlist, scanner, now=as_of, write_state=False)
    returns, markets = {}, {}
    synthetic = False
    for item in watchlist:
        daily = store.read(
            item.provider,
            item.symbol,
            Timeframe.D1,
            end=as_of,
            relabel=False,
            limit=max(config.correlation_window + 2, config.stress_source_bars),
        )
        visible = completed_bars(daily[daily.ts < as_of], item.asset_class, Timeframe.D1, as_of)
        synthetic |= visible.data_class.eq(DataClass.SIMULATED).any()
        if not daily.empty:
            markets[item.symbol, Timeframe.D1] = MarketSeries(
                item.symbol,
                item.asset_class,
                Timeframe.D1,
                daily,
                price_basis=SPLIT_ADJUSTED if item.asset_class.is_us_session else RAW,
            )
        returns[item.symbol] = completed_returns(daily, item.asset_class, Timeframe.D1, as_of, sessions=True)
    correlations = correlate(
        returns,
        as_of,
        window=config.correlation_window,
        threshold=config.correlation_threshold,
        shrinkage=config.correlation_shrinkage,
    )
    anomaly_signals = {}
    for opportunity in scan.opportunities:
        symbol = opportunity.symbol.split("~")[0]
        if opportunity.bias:
            anomaly_signals.setdefault((symbol, opportunity.timeframe), []).append(opportunity)

    candidates, invalid = [], []
    engine = engine.fork_experiment()
    state = PortfolioState(
        account_id="plan",
        session_id="preview",
        version=0,
        as_of=as_of,
        equity=capital,
        cash=capital,
        peak_equity=capital,
        starting_equity=capital,
        day_start_equity=capital,
    )
    for series in scan.series:
        symbol, tf = series.symbol, series.timeframe
        strategies = [s for s in series.signals if s.bias]
        anomalies = anomaly_signals.get((symbol, tf), ())
        if not strategies and not anomalies:
            continue
        item = items[symbol]
        context = load_context(store, item, tf, as_of, scanner)
        if context is None or context.df.empty:
            continue
        bars = context.df
        provenance = store.read(
            item.provider,
            symbol,
            tf,
            start=bars.ts.iloc[0],
            end=as_of,
            relabel=False,
            columns=["ts", "data_class"],
        )
        synthetic |= provenance.loc[provenance.ts.isin(bars.ts), "data_class"].eq(DataClass.SIMULATED).any()
        markets[symbol, tf] = MarketSeries(
            symbol,
            series.asset_class,
            tf,
            bars,
            price_basis=SPLIT_ADJUSTED if series.asset_class.is_us_session else RAW,
        )
        row_context = bar_context(bars, series.asset_class, tf)
        consecutive = row_context.contiguous
        spread = spread_statistics(bars, consecutive & ~row_context.session_first).iloc[-1]
        bar = bars.iloc[-1]
        atr = series.features.get("atr")
        variance = bars.close.pct_change(fill_method=None).where(consecutive).tail(60).var()
        raw = float(bar.close)
        risk_volatility = max(float(np.sqrt(variance)), (atr or 0) / raw)
        base_cost = costs.for_asset(series.asset_class)
        requested = instrument

        observations = [
            (
                s.strategy,
                s.symbol,
                style_for(s.strategy, tf),
                s.bias,
                s.bar_ts,
                s.stop_price,
                s.take_profit,
                len(s.conflicts),
            )
            for s in strategies
        ]
        if atr:
            observations.extend(
                (
                    o.driver,
                    o.symbol,
                    Style.ANOMALY,
                    o.bias,
                    o.bar_ts,
                    raw - o.bias * 2 * atr,
                    raw + o.bias * 4 * atr,
                    len(o.conflicts),
                )
                for o in anomalies
            )
        for driver, source_symbol, style, side, at, stop, target, conflicts in observations:
            key = f"{driver}|{source_symbol}|{tf}|{at.isoformat()}"
            identity = driver, symbol, tf
            structured = (edge_evidence or {}).get(identity)
            assumed = (candidate_assumptions or {}).get(identity, assumed_edges.get(style, 0))
            fields = dict(
                symbol=symbol,
                asset_class=item.asset_class,
                timeframe=tf,
                strategy_id=driver,
                style=style,
                side=side,
                collateral_usd=capital,
                entry_ref=raw,
                stop=stop,
                target=target,
                data_as_of=at,
                spread_proxy_bps=spread.proxy if isfinite(spread.proxy) else None,
                spread_baseline_bps=spread.baseline if isfinite(spread.baseline) else None,
                spread_mad_bps=spread.mad if isfinite(spread.mad) else None,
                dollar_volume=float(bar.close * bar.volume),
                quality_gate=series.gate,
                sample_size=len(bars),
                conflicts=conflicts,
                higher_timeframe_trend=int(series.features.get("htf_trend") or 0),
                assumed_edge_bps=assumed if structured is None else 0,
                evidence_status=EvidenceStatus.VALIDATED if structured else EvidenceStatus.UNVALIDATED,
                edge_evidence=structured,
                evidence_trades=structured.n if structured else 0,
                idempotency_key=key,
                cluster=correlations.clusters[symbol],
                instrument=requested,
                leverage=1 if requested == "spot" else leverage.max_simulated_leverage,
            )
            try:
                order = OrderProposal.model_validate(fields)
                evidence = shrink_edge(
                    structured.n if structured else 0,
                    structured.net_per_trade if structured else 0,
                    structured.uncertainty**2 * structured.n if structured else 0,
                    order.evidence_status,
                    prior_strength=config.edge_prior_strength,
                )
                size = size_opportunity(
                    order,
                    evidence,
                    equity=capital,
                    atr=atr or 0,
                    volatility=risk_volatility,
                    cost=base_cost,
                    config=config,
                    leverage=leverage,
                )
            except (ValueError, ValidationError):
                decision = engine.preview(fields | {"collateral_usd": 0}, state, at=as_of)
                invalid.append(
                    {
                        "symbol": symbol,
                        "timeframe": tf,
                        "style": style,
                        "driver": driver,
                        "evidence": EvidenceStatus.UNVALIDATED,
                        "risk": decision.model_dump(),
                        "allocation_reason": "unavailable_inputs",
                        "weight": 0,
                    }
                )
                continue
            common_variance = returns[symbol].tail(config.correlation_window).var()
            if isfinite(common_variance):
                size = replace(size, variance=float(common_variance))
            candidates.append(
                Candidate(
                    order, size, participation_cost(order_cost(base_cost, order.instrument), order, config)
                )
            )

    ranked = rank_opportunities(candidates)
    initial = state
    blocked, caps = {}, {}
    for _ in range(2 * len(ranked) + 1):
        pool = []
        for c in ranked:
            key = c.order.idempotency_key
            if key in blocked:
                continue
            if key in caps:
                amount, multiple = caps[key]
                c = replace(c, size=replace(c.size, collateral_usd=amount, leverage=multiple))
            pool.append(c)
        allocation = allocate(pool, correlations, capital, config, leverage=leverage, at=as_of, costs=costs)
        state = initial
        decisions, actual, picked = {}, {}, []
        changed = False
        for c in pool:
            if c.order.idempotency_key in blocked:
                continue
            order, size = c.order, c.size
            key = order.idempotency_key
            proposed = allocation.collateral.get(key, 0)
            proposal = order.model_copy(
                update={
                    "collateral_usd": proposed,
                    "leverage": size.leverage or order.leverage,
                    "stop": size.stop if size.stop > 0 else order.stop,
                }
            )
            decision = engine.preview(proposal, state, at=as_of)
            decisions[key] = decision
            amount = decision.collateral_usd
            if proposed and not amount:
                blocked[key] = decision
                changed = True
            elif proposed and (amount < proposed - 1e-9 or decision.leverage != size.leverage):
                caps[key] = (amount, decision.leverage)
                changed = True
            if amount:
                actual[key] = amount
                picked.append(replace(c, size=replace(size, leverage=decision.leverage)))
                debit = cash_required(proposal, c.cost, amount, decision.leverage)
                position = PositionExposure(
                    symbol=order.symbol,
                    cluster=order.cluster,
                    side=order.side,
                    notional=amount * decision.leverage,
                    collateral=amount,
                    marked_value=amount,
                )
                # Charge simulated entry friction and encumber the exit commission.
                # Collateral weights remain relative to the original planning capital.
                expense = debit - amount
                state = state.model_copy(
                    update={
                        "cash": max(0, state.cash - debit),
                        "equity": state.equity - expense,
                        "unrealised_pnl_today": state.unrealised_pnl_today - expense,
                        "positions": (*state.positions, position),
                        "trades_today": state.trades_today + 1,
                        "total_trades": state.total_trades + 1,
                    }
                )
        if not changed:
            break
    rows = []
    for c in ranked:
        order, size = c.order, c.size
        key = order.idempotency_key
        amount = actual.get(key, 0)
        decision = blocked.get(key) or decisions[key]
        rows.append(
            {
                "symbol": order.symbol,
                "timeframe": order.timeframe,
                "style": order.style,
                "driver": order.strategy_id,
                "evidence": order.evidence_status,
                "assumed_edge_bps": order.assumed_edge_bps,
                "ranking_score": c.rank_score,
                "net_edge": size.expected_net,
                "return_stderr": order.edge_evidence.uncertainty if order.edge_evidence else None,
                "edge_evidence": order.edge_evidence.model_dump() if order.edge_evidence else None,
                "spread_proxy_bps": order.spread_proxy_bps,
                "dollar_volume": order.dollar_volume,
                "cluster": order.cluster,
                "size": asdict(size)
                | {
                    "uncertainty": size.uncertainty if isfinite(size.uncertainty) else None,
                },
                "risk": decision.model_dump(),
                "weight": amount / capital,
                "allocation_reason": allocation.reasons.get(key, "risk_screen"),
            }
        )
    vol, bets = portfolio_statistics(picked, correlations, capital, actual)
    return {
        "label": "HYPOTHETICAL",
        "data_label": SYNTHETIC if synthetic else HISTORICAL,
        "claim": NO_CLAIM,
        "as_of": as_of,
        "profile": config.profile,
        "assumptions": engine.assumptions(),
        "capital_usd": capital,
        "spread": "Corwin-Schultz OHLC proxy in bps",
        "correlation_clock": "daily returns assigned to next UTC midnight",
        "correlation_pair_overlap": {
            f"{a}|{b}": int(correlations.overlap[i, j])
            for i, a in enumerate(correlations.symbols)
            for j, b in enumerate(correlations.symbols[:i])
        },
        "fractional_assumed": config.fractional_assumed,
        "cash_weight": max(0.0, 1 - sum(actual.values()) / capital),
        "cash_usd_before_costs": capital - sum(actual.values()),
        "cash_usd_after_encumbrances": state.cash,
        "opportunities": rows + invalid,
        "missing_series": scan.missing,
        "series_quality": dict(Counter(reason for s in scan.series for reason in s.gate.reasons)),
        "scanner_rejections": dict(Counter(reason for o in scan.rejected for reason in o.reject_reasons)),
        "clusters": correlations.clusters,
        "correlation_missing_pairs": correlations.missing_pairs,
        "estimated_portfolio_volatility": vol,
        "effective_bets": bets,
        "portfolio_stress": stress_plan(picked, actual, markets, capital, config, as_of=as_of, costs=costs),
    }
