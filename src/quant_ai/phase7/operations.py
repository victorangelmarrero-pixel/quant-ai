"""Readiness checks and the wall-clock Phase 7 paper supervisor."""

import fcntl
import json
import logging
import shutil
import time
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from http.client import HTTPConnection
from logging.handlers import RotatingFileHandler
from threading import Event, Thread

import duckdb

from quant_ai.dashboard.sources import data_dir
from quant_ai.data.providers.base import ProviderError
from quant_ai.phase7 import engine, feed
from quant_ai.phase7.journal import DEFAULT_ROOT, PROJECT_DATA, Journal
from quant_ai.phase7.profiles import CRYPTO, EXCHANGE_COST_UNCONFIRMED, MULTI_ROOT, multi_paths
from quant_ai.phase7.quotes import QUOTE_DIR, CoinbaseQuotes, CollectorRate, collect, event_quotes
from quant_ai.phase7.reconcile import reconcile
from quant_ai.phase7.robinhood import QuoteError, Robinhood
from quant_ai.risk.storage import switch_status, verify_integrity

POLL_SECONDS = 25
MIN_DISK_BYTES = 256 * 1024**2


def _utc_now():
    return datetime.now(UTC)


def quote_directory(args):
    if args.quote_dir is not None:
        return args.quote_dir
    return QUOTE_DIR if args.root.resolve() == DEFAULT_ROOT.resolve() else args.root / "quotes"


def _log_directory(args):
    return PROJECT_DATA / "logs" if args.root.resolve() == DEFAULT_ROOT.resolve() else args.root / "logs"


@contextmanager
def worker_lock(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _no_worker(root):
    try:
        stream = (root / "worker.lock").open("r")
    except FileNotFoundError:
        return True
    with stream:
        fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
    return True


def _local_clear(root):
    return json.loads((root / "kill_switch.json").read_bytes()).get("state") == "clear"


def _risk_status():
    with duckdb.connect(str(data_dir() / "risk.duckdb"), read_only=True) as db:
        db.begin()
        return verify_integrity(db), switch_status(db)[0] is False


def _disk_free(args, journal, quotes):
    free = {}
    for path in (
        args.root,
        args.feed,
        journal.directory,
        journal.anchor_path.parent,
        quotes,
        _log_directory(args),
    ):
        if path is None:
            continue
        path = path.expanduser().resolve()
        existing = next(part for part in (path, *path.parents) if part.exists())
        free[str(path)] = shutil.disk_usage(existing).free
    return min(free.values()) >= MIN_DISK_BYTES, free


def _dashboard_reachable():
    with closing(HTTPConnection("127.0.0.1", 8765, timeout=2)) as connection:
        connection.request("GET", "/api/phase7/health")
        with connection.getresponse() as response:
            return 200 <= response.status < 300


def readiness(args, *, now=None, profile=CRYPTO):
    now = engine.utc(now if now is not None else _utc_now())
    journal = Journal(args.root, args.journal_dir, args.anchors_dir)
    quotes = quote_directory(args) if profile.live_quotes else None
    checks = {}

    def check(name, operation, *, warning=False):
        try:
            value = operation()
            ok, details = value if isinstance(value, tuple) else (bool(value), None)
        except Exception as exc:
            ok, details = False, {"error": _error(exc)}
        checks[name] = {"status": "ok" if ok else "warn" if warning else "fail"}
        if details is not None:
            checks[name]["details"] = details

    def feed_fresh():
        end = feed.check(args.feed, now, profile)
        age = (now - end).total_seconds()
        return age <= engine.MAX_FEED_DELAY.total_seconds(), {
            "closed_through": end.isoformat(),
            "age_seconds": age,
        }

    def quotes_fresh():
        latest = event_quotes(quotes, profile.symbols, (now,))[now.isoformat()]
        return len(latest) == len(profile.symbols), {
            "age_seconds": {
                symbol: (now - engine.utc(latest[symbol]["received_at"])).total_seconds()
                if symbol in latest
                else None
                for symbol in profile.symbols
            }
        }

    fresh = not journal.path.exists() and not (args.root / "state.json").exists()

    def verify_journal():
        if fresh:
            return True, {"fresh_experiment": True}
        with journal.locked(wait=False) as (_, records):
            anchors = journal.check_anchors(records)
            return bool(records), journal.head(records) | {"anchors_checked": anchors}

    def reconcile_journal():
        if fresh:
            return True, {"fresh_experiment": True}
        count, errors = reconcile(args.root, journal, wait=False)
        return count > 0 and not errors, {"portfolios": count, "errors": errors}

    check("feed", feed_fresh)
    if profile.live_quotes:
        check("quote_collector", quotes_fresh)
        if args.skip_robinhood_probe:
            checks["robinhood_get"] = {"status": "skipped"}
        else:
            check(
                "robinhood_get",
                lambda: Robinhood(rate=_quote_rate(quotes, profile)).best_bid_ask(profile.symbols),
            )
    if EXCHANGE_COST_UNCONFIRMED in profile.flags:
        checks["exchange_cost"] = {"status": "fail", "details": profile.cost_version}
    check("journal", verify_journal)
    check("reconcile", reconcile_journal)
    try:
        intact, risk_clear = _risk_status()
    except Exception as exc:
        intact, risk_clear = False, False
        checks["risk_db"] = {"status": "fail", "details": {"error": _error(exc)}}
    else:
        check("risk_db", lambda: intact)
    check("kill_switches", lambda: _kill_switches(args.root, risk_clear))
    check("disk", lambda: _disk_free(args, journal, quotes))
    check("worker_lock", lambda: _no_worker(args.root))
    check("dashboard", _dashboard_reachable, warning=True)
    return {
        "ready": all(row["status"] != "fail" for row in checks.values()),
        "at": now.isoformat(),
        "checks": checks,
    }


def _kill_switches(root, risk_clear):
    local = _local_clear(root)
    return local and risk_clear, {"paper_clear": local, "risk_clear": risk_clear}


def _switch(root):
    if _local_clear(root) and all(_risk_status()):
        return "clear"
    return "blocked"


def _error(exc):
    if type(exc) in {ValueError, QuoteError} or isinstance(exc, ProviderError):
        return str(exc)
    return type(exc).__name__


def _schedule(args, now, journal, quotes, *, official, profile=CRYPTO):
    path = args.root / "schedule.json"
    requested = engine.utc(args.start) if args.start is not None else None
    if requested is not None and requested != requested.floor("h"):
        raise ValueError("paper start must align to a UTC hour")
    settings = {
        "feed": str(args.feed.resolve()),
        "quote_dir": str(quotes.resolve()) if quotes is not None else None,
        "journal": str(journal.path),
        "anchors": str(journal.anchor_path),
        "config_version": engine.CONFIG_VERSION,
    }
    if profile.catch_up:
        settings["market"] = profile.name
    if path.exists():
        existing = json.loads(path.read_bytes())
        start = engine.utc(existing["start"])
        if existing != settings | {"start": start.isoformat()} or requested not in (None, start):
            raise ValueError("runner settings differ from persisted schedule")
        return start
    if (args.root / "state.json").exists():
        raise ValueError("existing checkpoint has no autonomous schedule; use a fresh paper root")
    if official and (requested is None or requested <= now):
        raise ValueError("first official run requires an explicit future --start")
    if requested is not None and requested <= now:
        raise ValueError("paper start must be a future UTC hour")
    start = requested if requested is not None else now.floor("h") + engine.HOUR
    engine.write_json(path, settings | {"start": start.isoformat()})
    return start


def _recover(root, journal, start, profile=CRYPTO):
    state_path = root / "state.json"
    if not state_path.exists():
        return start, 0, 0
    state = json.loads(state_path.read_bytes())
    if state["configuration"] != engine._configuration(start, tuple(engine.variants()), False, profile):
        raise ValueError("paper checkpoint configuration differs from runner")
    late_hours = len(state["late_hours"]) if profile.catch_up else 0
    with journal.locked(write=True) as (stream, records):
        journal.check_anchors(records)
        engine._finish_checkpoint(journal, stream, records, state, state_path)
        for book in state["portfolios"]:
            path = root / "portfolios" / f"{book['account_id']}.json"
            if not path.is_file() or path.read_text() != engine._json(book) + "\n":
                engine.write_json(path, book)
    journal.anchor(only_new=True)
    return engine.utc(state["as_of"]), len(state["portfolios"]), late_hours


def _quote_rate(directory, profile):
    # Share the existing official throttle across the two official collectors.
    official_multi = profile.catch_up and directory.resolve() == (MULTI_ROOT / "quotes").resolve()
    return CollectorRate(QUOTE_DIR if official_multi else directory)


def _collect(directory, stop, logger, profile=CRYPTO):
    client = Robinhood(rate=_quote_rate(directory, profile))
    with closing(CoinbaseQuotes()) as coinbase:
        while not stop.is_set():
            began = time.monotonic()
            try:
                collect(client, profile.symbols, directory, coinbase)
            except Exception as exc:
                logger.warning("Quote poll failed (%s)", _error(exc))
            stop.wait(max(0, POLL_SECONDS - (time.monotonic() - began)))


class Runner:
    def __init__(self, args, start, journal, quotes, logger, *, clock=_utc_now, profile=CRYPTO, stop=None):
        self.args, self.start, self.journal, self.quotes = args, start, journal, quotes
        self.logger, self.clock = logger, clock
        self.profile = profile
        self.stop = stop if stop is not None else Event()
        self.end = start + profile.duration
        self.committed = start
        self.portfolio_count = 0
        self.late_hours = 0
        self.needs_recovery = True
        self.refreshed = None
        self.failure = None

    def _heartbeat(self, status, now, **details):
        engine.write_json(
            self.args.root / "health.json",
            {
                "status": status,
                "heartbeat": now.isoformat(),
                "as_of": self.committed.isoformat() if self.committed > self.start else None,
                "simulated_clock": False,
                "portfolio_count": self.portfolio_count,
                **details,
            }
            | ({"late_hours": self.late_hours} if self.profile.catch_up else {}),
        )

    def _tick(self, slot, observed):
        if not _disk_free(self.args, self.journal, self.quotes)[0]:
            raise ValueError("insufficient disk space")
        markets = engine.load_markets(self.args.feed, slot, self.profile)
        if self.profile.catch_up:
            observed = engine.utc(self.clock())
        self.needs_recovery = True
        return engine.tick(
            self.args.root,
            markets,
            self.start,
            observed,
            lambda: _switch(self.args.root),
            quote_dir=self.quotes,
            journal_dir=self.args.journal_dir,
            anchors_dir=self.args.anchors_dir,
            profile=self.profile,
            slot=slot if self.profile.catch_up else None,
        )

    def _anchored(self, slot, state):
        self.journal.anchor(only_new=True)
        self.committed = slot
        self.portfolio_count = len(state["portfolios"])
        if self.profile.catch_up:
            self.late_hours = len(state["late_hours"])
        self.needs_recovery = False
        self.logger.info("Committed and anchored paper tick %s", slot.isoformat())
        self._heartbeat("complete" if slot == self.end else "healthy", engine.utc(self.clock()))

    def cycle(self):
        phase = "recover"
        try:
            if self.needs_recovery:
                self.committed, self.portfolio_count, self.late_hours = _recover(
                    self.args.root, self.journal, self.start, self.profile
                )
                self.needs_recovery = False
            now = engine.utc(self.clock())
            slot = now.floor("h")
            if self.committed == self.end:
                self._heartbeat("complete", now)
                return True
            if self.profile.catch_up and slot <= self.start:
                # A distant authorized start must not consume the feed's row cap.
                self._heartbeat("waiting", now, reason="waiting for first completed tick")
                return False
            phase = "feed"
            if self.refreshed != slot:
                if self.profile.catch_up:
                    feed.refresh(
                        self.args.feed,
                        now=now,
                        profile=self.profile,
                        through=min(slot, self.end),
                        warmup_start=self.start - engine.warmup_bars() * engine.HOUR,
                    )
                else:
                    feed.refresh(self.args.feed, now=now)
                self.refreshed = slot
            if slot <= self.start:
                self._heartbeat("waiting", now, reason="waiting for first completed tick")
            elif self.committed == slot:
                self._heartbeat("healthy", now)
            elif self.profile.catch_up:
                while self.committed < min(slot, self.end) and not self.stop.is_set():
                    phase = "tick"
                    next_slot = self.committed + engine.HOUR
                    state = self._tick(next_slot, engine.utc(self.clock()))
                    phase = "anchor"
                    self._anchored(next_slot, state)
            else:
                phase = "tick"
                observed = engine.utc(self.clock())
                if observed.floor("h") != slot or observed - slot > engine.MAX_FEED_DELAY:
                    raise ValueError("completed hour exceeded its allowed arrival window")
                if slot != self.committed + engine.HOUR:
                    raise ValueError("paper clock skipped a tick")
                state = self._tick(slot, observed)
                phase = "anchor"
                self._anchored(slot, state)
            self.failure = None
        except Exception as exc:
            now = engine.utc(self.clock())
            reason = _error(exc)
            failure = (now.floor("h"), phase, reason)
            if failure != self.failure:
                self.logger.warning(
                    "Paper tick blocked in %s for %s (%s)", phase, failure[0].isoformat(), reason
                )
                self.failure = failure
            self._heartbeat("blocked", now, phase=phase, reason=reason)
        return self.committed == self.end


def run(args, *, stop=None, profile=CRYPTO):
    if stop is None:
        stop = Event()
    if profile.catch_up:
        multi_paths(args, profile)
    root = args.root.resolve()
    official_root = DEFAULT_ROOT.resolve()
    official = profile.catch_up or root == official_root
    if official and not args.authorize_paper:
        raise ValueError("official paper scheduling requires --authorize-paper")
    if official and EXCHANGE_COST_UNCONFIRMED in profile.flags:
        raise ValueError(f"{profile.name} exchange costs are UNCONFIRMED ({profile.cost_version})")
    if not official and root.is_relative_to(official_root):
        raise ValueError("use the official root or a separate paper root")
    journal = Journal(args.root, args.journal_dir, args.anchors_dir)
    quotes = quote_directory(args) if profile.live_quotes else None
    with worker_lock(args.root):
        start = _schedule(args, engine.utc(_utc_now()), journal, quotes, official=official, profile=profile)
        log_dir = _log_directory(args)
        log_dir.mkdir(parents=True, exist_ok=True)
        with closing(
            RotatingFileHandler(log_dir / "phase7-worker.log", maxBytes=1_048_576, backupCount=3)
        ) as handler:
            formatter = logging.Formatter("%(asctime)sZ %(levelname)s %(message)s", "%Y-%m-%dT%H:%M:%S")
            formatter.converter = time.gmtime
            handler.setFormatter(formatter)
            logger = logging.Logger(__name__, logging.INFO)
            logger.addHandler(handler)
            runner = Runner(args, start, journal, quotes, logger, clock=_utc_now, profile=profile, stop=stop)
            quote_stop = Event()
            collector = None
            if profile.live_quotes:
                collector_args = (quotes, quote_stop, logger) + ((profile,) if profile.catch_up else ())
                collector = Thread(target=_collect, args=collector_args, name="phase7-quotes")
                collector.start()
            try:
                while not stop.is_set():
                    try:
                        if runner.cycle():
                            quote_stop.set()
                    except OSError as exc:
                        logger.error("Cannot publish Phase 7 health (%s)", _error(exc))
                    stop.wait(POLL_SECONDS)
            finally:
                quote_stop.set()
                if collector is not None:
                    collector.join()
