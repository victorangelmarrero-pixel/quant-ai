"""Forward-only, veto-only AI experiment on three independent paper books."""

import argparse
import fcntl
import re
import signal
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from hashlib import sha256
from http.client import HTTPException
from math import fsum, isfinite
from pathlib import Path
from threading import Event
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from quant_ai import indicators
from quant_ai.intel import claude_api, debate, tasks
from quant_ai.intel.client import Unavailable, decode
from quant_ai.intel.provenance import Source
from quant_ai.intel.tasks import FEATURES, _public_text
from quant_ai.phase7 import engine, feed
from quant_ai.phase7.journal import PROJECT_DATA, Journal, digest, event
from quant_ai.phase7.profiles import CRYPTO_MULTI

ROOT = PROJECT_DATA / "paper/phase7-ai-shadow"
FEED = PROJECT_DATA / "paper/phase7-ai-shadow-feed"
PREREGISTRATION = PROJECT_DATA.parent / "docs/ai_shadow_preregistration.md"
PROFILE = replace(CRYPTO_MULTI, name="ai-shadow", duration=timedelta(days=180))
FAMILIES = ("trend_following", "mean_reversion", "momentum")
VARIANTS = tuple(f"{family}-1-fixed" for family in FAMILIES)
CAPITAL = 100
KINDS = {"start", "headlines", "decision", "evaluation"}
RSS = {
    "CoinDesk": "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "Cointelegraph": "https://cointelegraph.com/rss",
}
RSS_LIMIT = 1024 * 1024
RSS_TIMEOUT = 5
COINS = {
    "BTC": r"btc|bitcoin",
    "ETH": r"eth|ether|ethereum",
    "SOL": r"sol|solana",
    "XRP": r"xrp|ripple",
    "DOGE": r"doge|dogecoin",
    "ADA": r"ada|cardano",
    "LINK": r"chainlink|(?-i:LINK)",
    "LTC": r"ltc|litecoin",
}
NEWS_WINDOW = timedelta(hours=48)
DEADLINE = timedelta(hours=24)
MIN_AGE = timedelta(days=28)
MIN_VERDICTS = 30


def _now():
    return datetime.now(UTC)


def _read(path, default):
    try:
        return decode(path.read_bytes())
    except FileNotFoundError:
        return default


@contextmanager
def _lock(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _journal(root):
    return Journal(root, root / "journal", root / "anchors", kinds=KINDS)


def _append(journal, stream, records, record):
    journal.finish(stream, records, {"base": journal.head(records), "pending": True, "events": [record]})


def _variants():
    selected = {variant.name: variant for variant in engine.variants() if variant.name in VARIANTS}
    return tuple(selected[name] for name in VARIANTS)


def _schedule(start, preregistration):
    return {
        "start": start.isoformat(),
        "preregistration_sha256": sha256(preregistration.read_bytes()).hexdigest(),
        "config_digest": digest(
            {
                "module_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
                "engine": engine._configuration(start, _variants(), False, PROFILE),
                "warmup": max(engine.warmup_bars(), 60),
                "claude": {
                    "model": claude_api.MODEL,
                    "effort": claude_api.EFFORT,
                    "max_tokens": claude_api.MAX_TOKENS,
                    "input_price": claude_api.INPUT_PRICE,
                    "output_price": claude_api.OUTPUT_PRICE,
                    "monthly_cap_usd": claude_api.MONTHLY_CAP_USD,
                },
                "debate_cache_version": debate.CACHE_VERSION,
                "intel_sha256": {
                    module.__name__: sha256(Path(module.__file__).read_bytes()).hexdigest()
                    for module in (claude_api, debate, tasks)
                },
            }
        ),
    }


def start_experiment(value, *, root=ROOT, preregistration=PREREGISTRATION, clock=_now):
    start = engine.utc(value)
    if start != start.floor("h") or start <= clock():
        raise ValueError("start must be a future UTC hour")
    if unavailable := claude_api.readiness():
        raise ValueError(unavailable.reason)
    with _lock(root):
        path = root / "schedule.json"
        if path.exists():
            raise ValueError("experiment is already scheduled")
        schedule = _schedule(start, preregistration)
        journal = _journal(root)
        with journal.locked(write=True) as (stream, records):
            journal.check_anchors(records)
            record = event("start", schedule, schedule["start"])
            if not records:
                _append(journal, stream, records, record)
            elif len(records) != 1 or any(records[0][key] != value for key, value in record.items()):
                raise ValueError("journal already has a different experiment")
        journal.anchor(only_new=True)
        (root / "logs").mkdir(exist_ok=True)
        engine.write_json(path, schedule)
    return schedule


def _parse_rss(payload, source, fetched_at):
    if len(payload) > RSS_LIMIT:
        raise ValueError("RSS size limit exceeded")
    xml = payload.decode("utf-8-sig")
    if "\x00" in xml or re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", xml, re.IGNORECASE):
        raise ValueError("RSS DTD and entity declarations are forbidden")
    channel = ElementTree.fromstring(xml).find("channel")
    if channel is None:
        raise ValueError("missing RSS channel")
    headlines = []
    for item in channel.findall("item"):
        title = (item.findtext("title") or "").strip()
        if len(title) > 200:
            continue
        try:
            _public_text(title)
            published = _rss_date(item.findtext("pubDate"))
        except (TypeError, ValueError, OverflowError):
            continue
        if published is not None and published <= fetched_at:
            headlines.append(
                {
                    "title": title,
                    "pubDate": published.isoformat(),
                    "source": source,
                    "fetched_at": fetched_at.isoformat(),
                }
            )
    return headlines


def _rss_date(value):
    stamp = parsedate_to_datetime(value)
    return stamp.astimezone(UTC) if stamp.utcoffset() is not None else None


def _fetch_rss(source, url, clock):
    with urlopen(Request(url, headers={"User-Agent": "RSS Reader/1.0"}), timeout=RSS_TIMEOUT) as response:
        payload = response.read(RSS_LIMIT + 1)
    return _parse_rss(payload, source, clock())


def _headline_key(row):
    return row["source"], row["title"], row["pubDate"]


def _headlines(journal, stream, records, health, clock):
    headlines = [
        row for record in records if record["kind"] == "headlines" for row in record["payload"]["items"]
    ]
    seen = {_headline_key(row) for row in headlines}
    new = []
    for source, url in RSS.items():
        try:
            for row in _fetch_rss(source, url, clock):
                key = _headline_key(row)
                if key not in seen:
                    seen.add(key)
                    new.append(row)
        except (OSError, HTTPException, ValueError, ElementTree.ParseError) as exc:
            health["rss_errors"][source] = type(exc).__name__
    if new:
        _append(journal, stream, records, event("headlines", {"items": new}, len(records)))
    return headlines + new


def _evidence(bars, headlines, symbol, entry):
    sources = []

    def visible(coin):
        frame = bars[coin]
        frame = frame.loc[frame.ts + engine.HOUR <= entry]
        if not frame.empty:
            ts = frame.ts.iloc[-1]
            sources.append(Source(f"coinbase:{coin}:1h", ts, ts + engine.HOUR))
        return frame

    asset = visible(symbol)
    benchmark = asset if symbol == "BTC/USD" else visible("BTC/USD")
    close = asset.close
    features = {"spread_bps": 2 * PROFILE.asset_costs(symbol).half_spread_bps}
    if not asset.empty:
        features.update(
            return_pct=100 * indicators.roc(close, 24).iloc[-1],
            momentum_pct=100 * indicators.roc(close, 20).iloc[-1],
            volatility_pct=100 * indicators.rolling_volatility(close.pct_change(), 24).iloc[-1],
            volume_zscore=indicators.zscore(asset.volume, 50, exclude_current=True).iloc[-1],
            trend_strength=indicators.adx(asset.high, asset.low, close, 14).adx.iloc[-1],
            drawdown_pct=100 * (1 - close.iloc[-1] / asset.high.rolling(48).max().iloc[-1]),
        )
    if not benchmark.empty:
        features["benchmark_return_pct"] = 100 * indicators.roc(benchmark.close, 24).iloc[-1]
    features = {
        name: float(value) for name, value in features.items() if name in FEATURES and isfinite(value)
    }

    matching, general = [], []
    coin = symbol.split("/")[0]
    for row in sorted(headlines, key=lambda row: row["pubDate"], reverse=True):
        published = datetime.fromisoformat(row["pubDate"])
        fetched = datetime.fromisoformat(row["fetched_at"])
        if not entry - NEWS_WINDOW <= published <= fetched <= entry:
            continue
        mentions = {
            name
            for name, pattern in COINS.items()
            if re.search(rf"\b(?:{pattern})\b", row["title"], re.IGNORECASE)
        }
        if coin in mentions:
            matching.append(row)
        elif not mentions:
            general.append(row)
    selected, titles = [], set()
    for row in matching + general:
        if row["title"] in titles:
            continue
        selected.append(row)
        titles.add(row["title"])
        sources.append(
            Source(
                f"rss:{row['source']}:{digest(_headline_key(row))}",
                datetime.fromisoformat(row["pubDate"]),
                datetime.fromisoformat(row["fetched_at"]),
            )
        )
        if len(selected) == 8:
            break
    return features, selected, sources


def _debate(root, clock, shutdown):
    intel = root / "intel"
    runner = claude_api.ClaudeScheduler(intel, clock=clock, shutdown=shutdown)
    return debate.Debate(runner, root=intel, clock=clock)


def _entries(result, variant):
    family = variant.removesuffix("-1-fixed")
    opened, last_exit, rows = {}, {}, {}
    trades = {(trade.symbol, trade.entry_at, trade.exit_at): trade for trade in result.trades}
    for fill in result.fills:
        symbol, at = fill.symbol, fill.at
        if fill.side == "buy":
            if symbol in opened or (symbol in last_exit and at < last_exit[symbol]):
                raise ValueError(f"overlapping positions in {variant} for {symbol}")
            identifier = digest([family, symbol, at.isoformat()])
            if identifier in rows:
                raise ValueError(f"duplicate entry in {variant} for {symbol}")
            row = {
                "id": identifier,
                "variant": variant,
                "family": family,
                "symbol": symbol,
                "entry_at": at.isoformat(),
                "entry_price": float(fill.price),
                "price_basis": "ASSUMED",
                "entry_fingerprint": digest(
                    [fill.shares, fill.raw_price, fill.price, fill.fee, fill.reason, fill.phase]
                ),
                "exit_at": None,
                "exit_price": None,
                "gross": None,
                "costs": float(fill.costs),
                "net": None,
                "exit_reason": None,
                "status": "open",
            }
            rows[identifier] = row
            opened[symbol] = at, row
        else:
            if symbol not in opened or at < opened[symbol][0]:
                raise ValueError(f"exit without matching entry in {variant} for {symbol}")
            entry, row = opened.pop(symbol)
            trade = trades.pop((symbol, entry, at))
            row.update(
                exit_at=at.isoformat(),
                exit_price=float(fill.price),
                gross=float(trade.gross_pnl),
                costs=float(trade.costs),
                net=float(trade.net_pnl),
                exit_reason=trade.exit_reason,
                status="closed",
            )
            last_exit[symbol] = at
    if trades:
        raise ValueError(f"trade without matching fills in {variant}")
    return rows


def _entry_order(row):
    return row["entry_at"], row["variant"], row["symbol"]


def _verdict(result):
    if isinstance(result, Unavailable):
        return None, result.reason
    if not result.judge or result.judge.get("decision") not in {"support", "no_trade"}:
        if result.reasons[:1] == ("analyst_failed",):
            role = result.reasons[1]
            return None, f"analyst_failed:{role}:{result.analysts[role]['reason']}"
        return None, ":".join(result.reasons) or "judge_unavailable"
    return {"support": "take", "no_trade": "veto"}[result.judge["decision"]], result.judge["decision"]


def _decisions(root, rows, markets, headlines, journal, stream, records, clock, shutdown):
    resolved = {
        record["payload"]["id"]: record["payload"] for record in records if record["kind"] == "decision"
    }
    for identifier, prior in resolved.items():
        if identifier not in rows or rows[identifier]["entry_fingerprint"] != prior["entry_fingerprint"]:
            raise ValueError(f"previously journaled entry differs from replay: {identifier}")

    attempts_path = root / "attempts.json"
    attempts = _read(attempts_path, {})
    remaining = {key: value for key, value in attempts.items() if key not in resolved}
    bars = {market.symbol: market.bars for market in markets}
    debate = None
    for row in sorted(rows.values(), key=_entry_order):
        if shutdown.is_set():
            break
        identifier, symbol = row["id"], row["symbol"]
        if identifier in resolved:
            continue
        entry = datetime.fromisoformat(row["entry_at"])
        features, selected, source_info = {}, [], []
        verdict, reason, judge, provenance = "absent", "expired", None, {}
        failures = remaining.get(identifier, {"count": 0, "last_reason": None})
        recorded = clock()
        if recorded - entry < DEADLINE:
            if debate is None:
                debate = _debate(root, clock, shutdown)
            features, selected, sources = _evidence(bars, headlines, symbol, entry)
            source_info = [
                {
                    "source_id": s.source_id,
                    "observed_at": s.observed_at.isoformat(),
                    "available_at": s.available_at.isoformat(),
                }
                for s in sources
            ]
            result = debate.run(
                symbol,
                features,
                as_of=entry,
                sources=sources,
                headlines=[h["title"] for h in selected],
            )
            recorded = clock()
            verdict, reason = _verdict(result)
            if verdict is None:
                if shutdown.is_set() and reason.split(":")[-1] == "cancelled":
                    break
                failures = {"count": failures["count"] + 1, "last_reason": reason}
                remaining[identifier] = failures
                engine.write_json(attempts_path, remaining)
                if recorded - entry < DEADLINE:
                    continue
            if recorded - entry >= DEADLINE:
                verdict, reason = "absent", "expired"
            else:
                judge, provenance = result.judge, result.provenance
        decision = {key: row[key] for key in ("id", "variant", "symbol", "entry_at", "entry_fingerprint")} | {
            "verdict": verdict,
            "reason": reason,
            "judge": judge,
            "evidence": {"features": features, "headlines": selected, "sources": source_info},
            "headline_count": len(selected),
            "provenance": provenance,
            "recorded_at": recorded.isoformat(),
            "lag_minutes": (recorded - entry).total_seconds() / 60,
            "failed_attempts": failures["count"],
            "last_failure": failures["last_reason"],
        }
        _append(journal, stream, records, event("decision", decision, identifier))
        resolved[identifier] = decision
        remaining.pop(identifier, None)
    if remaining != _read(attempts_path, {}):
        engine.write_json(attempts_path, remaining)
    for identifier, row in rows.items():
        decision = resolved.get(identifier, {})
        row.update(
            verdict=decision.get("verdict"),
            reason=decision.get("reason", remaining.get(identifier, {}).get("last_reason", "pending")),
            failed_attempts=decision.get("failed_attempts", remaining.get(identifier, {}).get("count", 0)),
        )
    return sorted(rows.values(), key=_entry_order)


def _drawdown(rows):
    by_hour = defaultdict(list)
    for row in rows:
        by_hour[row["exit_at"]].append(row["net"])
    net = peak = worst = 0.0
    for hour in sorted(by_hour):
        net += fsum(by_hour[hour])
        peak = max(peak, net)
        worst = max(worst, peak - net)
    return worst


def _circular_p(rows):
    ordered = sorted(rows, key=_entry_order)
    if not ordered:
        return None
    values = [row["net"] for row in ordered]
    takes = [i for i, row in enumerate(ordered) if row["verdict"] == "take"]
    actual = fsum(values[i] for i in takes)
    size = len(values)
    return sum(fsum(values[(i + shift) % size] for i in takes) >= actual for shift in range(size)) / size


def _totals(rows):
    gross = fsum(row["gross"] for row in rows)
    costs = fsum(row["costs"] for row in rows)
    losses = fsum(-row["net"] for row in rows if row["net"] < 0)
    months = defaultdict(list)
    for row in rows:
        months[row["exit_at"][:7]].append(row["net"])
    ratio = costs / gross if gross > 0 else None
    return {
        "trades": len(rows),
        "gross": gross,
        "costs": costs,
        "net": fsum(row["net"] for row in rows),
        "profit_factor": fsum(row["net"] for row in rows if row["net"] > 0) / losses if losses else None,
        "drawdown": _drawdown(rows),
        "cost_to_gross": ratio,
        "fragile": ratio > 0.5 if ratio is not None else None,
        "positive_months": sum(fsum(values) > 0 for values in months.values()),
    }


def _summarize(rows):
    return _totals(rows) | {
        "families": {family: _totals([row for row in rows if row["family"] == family]) for family in FAMILIES}
    }


def _closed(rows):
    return [row for row in rows if row["status"] == "closed"]


def _counts(rows):
    closed = _closed(rows)
    verdicts = Counter(row["verdict"] for row in rows)
    return {
        "decisions": len(rows),
        "open": len(rows) - len(closed),
        "closed": len(closed),
        "closed_with_verdict": sum(row["verdict"] in {"take", "veto"} for row in closed),
        "take": verdicts["take"],
        "veto": verdicts["veto"],
        "absent": verdicts["absent"],
        "pending": verdicts[None],
    }


def _due(start, as_of, count):
    elapsed = as_of - start
    return elapsed >= PROFILE.duration or (elapsed >= MIN_AGE and count >= MIN_VERDICTS)


def _comparison(rows):
    closed = _closed(rows)
    vetoed = [row for row in closed if row["verdict"] == "veto"]
    kept = [row for row in closed if row["verdict"] != "veto"]
    decided = [row for row in closed if row["verdict"] in {"take", "veto"}]
    return {
        "without_ai": _summarize(closed),
        "with_ai": _summarize(kept),
        "vetoed": _totals(vetoed),
        "closed_without_verdict": len(closed) - len(decided),
        "closed_expired": sum(row["verdict"] == "absent" for row in closed),
        "failed_attempts": sum(row["failed_attempts"] for row in rows),
        "overlap_check_passed": True,
        "example": next(iter(vetoed or closed or rows), None),
    }


def _evaluation(rows, as_of):
    summary = _comparison(rows)
    verdicts = [row for row in _closed(rows) if row["verdict"] in {"take", "veto"}]
    takes = sum(row["verdict"] == "take" for row in verdicts)
    vetoes = len(verdicts) - takes
    baseline, aided = summary["without_ai"], summary["with_ai"]
    missing = summary["closed_without_verdict"] / baseline["trades"] if baseline["trades"] else None
    p = _circular_p(verdicts)
    criteria = {
        "min_takes_and_vetoes": takes >= 10 and vetoes >= 10,
        "max_missing_fraction": missing is not None and missing <= 0.20,
        "beats_baseline": aided["net"] > baseline["net"],
        "positive_net": aided["net"] > 0,
        "drawdown_no_worse": aided["drawdown"] <= baseline["drawdown"],
        "circular_p_at_most_005": p is not None and p <= 0.05,
    }
    enough = len(verdicts) >= MIN_VERDICTS
    return summary | {
        "as_of": as_of.isoformat(),
        "counts": _counts(rows),
        "closed_takes": takes,
        "closed_vetoes": vetoes,
        "missing_fraction": missing,
        "circular_p": p,
        "criteria": criteria,
        "result": "insufficient_data" if not enough else "pass" if all(criteria.values()) else "fail",
    }


def _advance(root, feed_dir, preregistration, journal, health, now, clock, shutdown):
    schedule = _read(root / "schedule.json", None)
    if schedule is None:
        health.update(status="waiting", reason="not_scheduled")
        return
    start = engine.utc(schedule["start"])
    if schedule != _schedule(start, preregistration):
        raise ValueError("preregistration hash or configuration digest differs from schedule")
    with journal.locked(write=True) as (stream, records):
        journal.check_anchors(records)
        if not records or records[0]["kind"] != "start" or records[0]["payload"] != schedule:
            raise ValueError("schedule differs from journal start")
        evaluation = next((row["payload"] for row in records if row["kind"] == "evaluation"), None)
        if evaluation is not None:
            health.update(status="complete", as_of=evaluation["as_of"], counts=evaluation["counts"])
            return

        headlines = _headlines(journal, stream, records, health, clock)
        as_of = min(engine.utc(now).floor("h"), start + PROFILE.duration)
        if as_of < start:
            health.update(status="waiting", reason="before_start")
            return
        warmup = max(engine.warmup_bars(), 60)
        first_bar = start - warmup * engine.HOUR
        feed.refresh(feed_dir, now=now, profile=PROFILE, through=as_of, warmup_start=first_bar)
        markets = engine.load_markets(feed_dir, as_of, PROFILE)
        engine._check_markets(markets, start, as_of, warmup, PROFILE)
        # The feed can bootstrap extra history. Use a fixed starting bar for every replay.
        markets = [
            replace(market, bars=market.bars.loc[market.bars.ts >= first_bar].reset_index(drop=True))
            for market in markets
        ]
        rows = {}
        for variant in _variants():
            results = {}
            book = engine._portfolio(markets, variant, CAPITAL, start, as_of, {}, False, results, PROFILE)
            rows.update(_entries(results[book["account_id"]], variant.name))
        rows = _decisions(root, rows, markets, headlines, journal, stream, records, clock, shutdown)
        counts = _counts(rows)
        engine.write_json(root / "shadow_log.json", {"as_of": as_of.isoformat(), "decisions": rows})
        health.update(status="healthy", as_of=as_of.isoformat(), counts=counts)
        health["ai_error"] = next(
            (
                reason
                for row in rows
                if row["verdict"] is None
                if (reason := row["reason"].split(":")[-1]) in claude_api.ACCOUNT_ERRORS
            ),
            None,
        )
        if shutdown.is_set():
            health.update(status="interrupted", reason="sigterm")
        elif _due(start, as_of, counts["closed_with_verdict"]):
            evaluation = event("evaluation", _evaluation(rows, as_of), schedule["start"])
            _append(journal, stream, records, evaluation)
            health["status"] = "complete"


def run_once(*, root=ROOT, feed_dir=FEED, preregistration=PREREGISTRATION, clock=_now, shutdown=None):
    shutdown = Event() if shutdown is None else shutdown
    now = clock()
    health = {
        "status": "blocked",
        "heartbeat": now.isoformat(),
        "as_of": None,
        "counts": _counts([]),
        "reason": None,
        "rss_errors": {},
        "ai_error": None,
    }
    try:
        with _lock(root):
            journal = _journal(root)
            try:
                previous_health = _read(root / "health.json", {})
                health["ai_error"] = previous_health.get("ai_error")
                previous = _read(root / "shadow_log.json", {})
                if previous:
                    health.update(as_of=previous["as_of"], counts=_counts(previous["decisions"]))
                try:
                    if shutdown.is_set():
                        health.update(status="interrupted", reason="sigterm")
                    else:
                        _advance(root, feed_dir, preregistration, journal, health, now, clock, shutdown)
                finally:
                    if journal.path.exists() and journal.path.stat().st_size:
                        journal.anchor(only_new=True)
            except Exception as exc:
                health.update(status="blocked", reason=str(exc) or type(exc).__name__)
            finally:
                health["heartbeat"] = clock().isoformat()
                engine.write_json(root / "health.json", health)
    except BlockingIOError:
        health["reason"] = "run_in_progress"
        engine.write_json(root / "health.json", health)
    return health


def _ai_spend(root):
    try:
        spend = claude_api.usage(root / "intel")
    except (OSError, ValueError, KeyError, TypeError):
        return {"error": "ai_spend_unavailable"}
    month = _now().strftime("%Y-%m")
    return {
        "calls": spend["calls"],
        "total_micro_usd": spend["micro_usd"],
        "this_month_micro_usd": spend["by_month"].get(month, 0),
        "month_utc": month,
    }


def _status(root):
    log = _read(root / "shadow_log.json", {"decisions": []})
    return _counts(log["decisions"]) | {"ai_spend": _ai_spend(root)}


def _report(root):
    spend = _ai_spend(root)
    if "error" in spend:
        print("Gasto de IA y llamadas a la API sin datos disponibles.")
    else:
        total, total_fraction = divmod(spend["total_micro_usd"], 1_000_000)
        monthly, monthly_fraction = divmod(spend["this_month_micro_usd"], 1_000_000)
        print(
            f"Gasto de IA USD {total}.{total_fraction:06d} en total, "
            f"USD {monthly}.{monthly_fraction:06d} este mes ({spend['month_utc']} UTC). "
            f"Llamadas a la API: {spend['calls']}."
        )
    print("Costo del servidor sin datos disponibles.")
    journal = _journal(root)
    evaluation = None
    if journal.path.exists():
        with journal.locked() as (_, records):
            journal.check_anchors(records)
            evaluation = next((row["payload"] for row in records if row["kind"] == "evaluation"), None)
    log = _read(root / "shadow_log.json", None)
    if evaluation is not None:
        result = {
            "pass": "aprobado para otra prueba simulada",
            "fail": "filtro no adoptado",
            "insufficient_data": "datos insuficientes",
        }
        print(f"Evaluación final al {evaluation['as_of']}. Resultado: {result[evaluation['result']]}.")
        summary = evaluation
    else:
        print("Resultados preliminares. La evaluación final aún no se ha realizado.")
        if log is None:
            print("Todavía no hay operaciones registradas.")
            return
        print(f"Datos al {log['as_of']}.")
        summary = _comparison(log["decisions"])

    def number(value):
        return "sin dato" if value is None else f"{value:.3f}"

    def print_totals(label, totals):
        print(
            f"{label} — {totals['trades']} operaciones, bruto USD {totals['gross']:.2f}, "
            f"costos USD {totals['costs']:.2f}, neto USD {totals['net']:.2f}, "
            f"factor de beneficio {number(totals['profit_factor'])}, "
            f"caída máxima USD {totals['drawdown']:.2f}, meses positivos {totals['positive_months']}, "
            f"costos/bruto {number(totals['cost_to_gross'])}" + (" (frágil)." if totals["fragile"] else ".")
        )

    for key, label in (("without_ai", "Sin IA"), ("with_ai", "Con IA")):
        totals = summary[key]
        print_totals(label, totals)
        for family, family_totals in totals["families"].items():
            print_totals(f"  {family}", family_totals)
    print_totals("Operaciones vetadas", summary["vetoed"])
    print(
        f"Operaciones cerradas sin veredicto: {summary['closed_without_verdict']} "
        f"({summary['closed_expired']} vencidas). Intentos de IA fallidos: {summary['failed_attempts']}."
    )
    if summary["overlap_check_passed"]:
        print("La revisión confirmó que no hay posiciones superpuestas por cartera y moneda.")
    if example := summary["example"]:
        verdict = {"take": "aprobada", "veto": "vetada", "absent": "sin veredicto", None: "pendiente"}
        print(
            f"Ejemplo — {example['symbol']} ({example['family']}), entrada {example['entry_at']} "
            f"a USD {example['entry_price']:.2f}, {verdict[example['verdict']]}. "
            f"Salida {example['exit_at'] or 'pendiente'}, neto USD {number(example['net'])}."
        )
    if evaluation is not None:
        print(
            f"Aprobadas: {evaluation['closed_takes']}. Vetadas: {evaluation['closed_vetoes']}. "
            f"Fracción sin veredicto: {number(evaluation['missing_fraction'])}. "
            f"Prueba circular p = {number(evaluation['circular_p'])}."
        )
        labels = {
            "min_takes_and_vetoes": "mínimo de aprobaciones y rechazos",
            "max_missing_fraction": "límite de decisiones sin veredicto",
            "beats_baseline": "neto superior al de las reglas",
            "positive_net": "neto positivo con IA",
            "drawdown_no_worse": "caída máxima igual o menor",
            "circular_p_at_most_005": "prueba circular",
        }
        for key, label in labels.items():
            print(f"  {label}: {'cumple' if evaluation['criteria'][key] else 'no cumple'}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("start").add_argument("--start", required=True)
    for command in ("run", "status", "report"):
        commands.add_parser(command)
    args = parser.parse_args()
    shutdown = Event()
    handler = None
    if args.command in {"start", "run"}:
        # Defer SIGTERM until durable writes finish. Run checks the flag between calls.
        handler = signal.signal(signal.SIGTERM, lambda *_: shutdown.set())
    try:
        if args.command == "start":
            print(engine._json(start_experiment(args.start)))
        elif args.command == "run":
            print(engine._json(run_once(shutdown=shutdown)))
        elif args.command == "status":
            print(engine._json(_status(ROOT)))
        else:
            _report(ROOT)
    except (KeyError, OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    finally:
        if handler is not None:
            signal.signal(signal.SIGTERM, handler)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
