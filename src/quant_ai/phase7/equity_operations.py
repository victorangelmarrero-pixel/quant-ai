"""Wall-clock supervision and readiness checks for the equity profile."""

import json
import logging
from datetime import date
from logging.handlers import RotatingFileHandler

import pandas as pd

from quant_ai.data.calendar import NY, session_bounds
from quant_ai.phase7 import engine, equity, equity_feed, operations
from quant_ai.phase7.journal import KINDS, Journal
from quant_ai.phase7.profiles import EQUITY_DELAY, equity_paths, equity_profile
from quant_ai.phase7.reconcile import reconcile

OPEN_GRACE = pd.Timedelta(seconds=30)
POLL_SECONDS = 10


def journal_for(args):
    return Journal(args.root, args.journal_dir, args.anchors_dir, kinds=KINDS | {"slot"})


def _risk_clear(root):
    return operations._switch(root) == "clear"


def _disk(args, journal):
    return operations._disk_free(args, journal, args.root / "logs")


def _bounds(at):
    return session_bounds(at.tz_convert(NY).date())


def readiness(args, *, now=None, held=False):
    now = engine.utc(operations._utc_now() if now is None else now)
    profile = equity_profile(not getattr(args, "whole_shares", False))
    journal = journal_for(args)
    checks = {}

    def check(name, operation):
        try:
            value = operation()
            ok, details = value if isinstance(value, tuple) else (bool(value), None)
        except Exception as exc:
            ok, details = False, {"error": operations._error(exc)}
        checks[name] = {"status": "ok" if ok else "fail"}
        if details is not None:
            checks[name]["details"] = details

    def calendar():
        bounds = _bounds(now)
        return bool(bounds and bounds[0] <= now < bounds[1]), {
            "session": [ts.isoformat() for ts in bounds] if bounds else None
        }

    def freshness():
        markets = equity_feed.hourly(equity_feed.read(args.feed), now, profile)
        details = {
            "latest_bar_start": markets[0].bars.ts.iloc[-1].isoformat(),
            "fetched_at": {m.symbol: m.bars.fetched_at.iloc[-1].isoformat() for m in markets},
        }
        return True, details

    fresh = (
        not (args.root / "state.json").exists()
        and not journal.anchor_path.exists()
        and not any((args.root / "portfolios").glob("*.json"))
        and (not journal.path.exists() or journal.path.stat().st_size == 0)
    )

    def verify():
        with journal.locked(wait=False) as (_, records):
            anchors = journal.check_anchors(records)
            return bool(records), journal.head(records) | {"anchors_checked": anchors}

    def reconciled():
        count, errors = reconcile(args.root, journal, wait=False)
        return count == len(tuple(engine.variants())) * len(engine.CAPITALS) and not errors, {
            "portfolios": count,
            "errors": errors,
        }

    check("calendar", calendar)
    check("feed", freshness)
    check("journal", (lambda: (True, {"fresh_experiment": True})) if fresh else verify)
    check("reconcile", (lambda: (True, {"fresh_experiment": True})) if fresh else reconciled)
    check("kill_switches", lambda: _risk_clear(args.root))
    check("disk", lambda: _disk(args, journal))
    check("worker_lock", lambda: held or operations._no_worker(args.root))
    return {
        "ready": all(row["status"] == "ok" for row in checks.values()),
        "at": now.isoformat(),
        "checks": checks,
    }


def _schedule(args, journal, profile):
    path = args.root / "schedule.json"
    settings = {
        "market": profile.name,
        "fractional": profile.fractional,
        "feed": str(args.feed.resolve()),
        "journal": str(journal.path),
        "anchors": str(journal.anchor_path),
        "config_version": engine.CONFIG_VERSION,
        "cost_version": profile.cost_version,
    }
    requested = date.fromisoformat(args.start) if args.start is not None else None
    if path.exists():
        saved = json.loads(path.read_bytes())
        start = date.fromisoformat(saved["authorized_date"])
        if saved != settings | {"authorized_date": start.isoformat()} or requested not in (None, start):
            raise ValueError("equity runner settings differ from persisted schedule")
        return start
    if requested is None or (args.root / "state.json").exists():
        raise ValueError("first equity run requires an authorized NYSE date via --start YYYY-MM-DD")
    engine.write_json(path, settings | {"authorized_date": requested.isoformat()})
    return requested


class Runner:
    def __init__(self, args, requested, journal, profile, *, clock, logger):
        self.args = args
        self.requested = requested
        self.journal = journal
        self.profile = profile
        self.clock = clock
        self.logger = logger
        self.state = None
        self.needs_recovery = True
        self.failed_open = None
        self.failure = None
        self.last_warning = None

    def _now(self):
        return engine.utc(self.clock())

    def _switch(self):
        return operations._switch(self.args.root)

    def _health(self, status, now, **details):
        state = self.state
        engine.write_json(
            self.args.root / "health.json",
            {
                "market": "equity",
                "status": status,
                "heartbeat": now.isoformat(),
                "start": state["start"] if state else None,
                "as_of": state["as_of"] if state else None,
                "portfolio_count": len(state["portfolios"]) if state else 0,
                "last_slot_status": state["slots"][-1]["status"] if state and state["slots"] else None,
                "simulated_clock": False,
                **details,
            },
        )

    def _outside_open(self, now):
        day = now.tz_convert(NY).date()
        bounds = _bounds(now)
        return (
            day < self.requested
            or day == self.failed_open
            or bounds is None
            or not bounds[0] <= now < bounds[0] + OPEN_GRACE
        )

    def _activate(self, now):
        if self._outside_open(now):
            self._health("idle", now)
            return
        # The first failed readiness within this open defers activation to the next open.
        try:
            result = readiness(self.args, now=now, held=True)
            failures = [name for name, entry in result["checks"].items() if entry["status"] == "fail"]
            if failures == ["feed"]:
                equity_feed.refresh(self.args.feed, clock=self.clock)
                now = self._now()
                result = readiness(self.args, now=now, held=True)
            if not result["ready"]:
                raise ValueError("equity open readiness failed")
            warmup = equity_feed.hourly(equity_feed.read(self.args.feed), now, self.profile)
            start = self._now()
            if self._outside_open(start):
                raise ValueError("equity readiness exceeded the opening window")
        except Exception:
            self._record_failed_open(now)
            raise
        self.needs_recovery = True
        try:
            self.state = equity.activate(
                self.args.root, self.journal, self.profile, start, warmup, self._switch
            )
        except Exception:
            self._record_failed_open(now)
            raise
        self.journal.anchor(only_new=True)
        self.needs_recovery = False
        self._health("healthy", start)

    def _record_failed_open(self, now):
        self.failed_open = now.tz_convert(NY).date()
        engine.write_json(self.args.root / "open_failure.json", {"date": self.failed_open.isoformat()})

    def _advance(self, slot, now, *, candidates=None, reason=None):
        self.needs_recovery = True
        self.state = equity.advance(
            self.args.root,
            self.journal,
            self.profile,
            self.state,
            slot,
            now,
            self._switch,
            candidates=candidates,
            reason=reason,
        )
        self.journal.anchor(only_new=True)
        self.needs_recovery = False

    def _observe(self, slot, now):
        if not _disk(self.args, self.journal)[0] or self._switch() != "clear":
            raise ValueError("equity disk or kill-switch gate failed")
        try:
            batch = equity_feed.read(self.args.feed)
            candidates = equity_feed.hourly(batch, now, self.profile, slot=slot)
        except (OSError, ValueError):
            equity_feed.refresh(self.args.feed, clock=self.clock)
            now = self._now()
            candidates = equity_feed.hourly(equity_feed.read(self.args.feed), now, self.profile, slot=slot)
        self._advance(slot, now, candidates=candidates)

    def cycle(self):
        now = self._now()
        try:
            if self.needs_recovery:
                self.state = equity.recover(self.args.root, self.journal, self.profile)
                failed = self.args.root / "open_failure.json"
                if self.state is None and failed.is_file():
                    self.failed_open = date.fromisoformat(json.loads(failed.read_bytes())["date"])
                self.needs_recovery = False
            if self.state is None:
                self._activate(now)
                self.failure = None
                return
            start = engine.utc(self.state["start"])
            last = engine.utc(self.state["as_of"])
            for slot in equity.session_slots(start):
                if slot <= last:
                    continue
                now = self._now()
                if slot > now:
                    break
                if now > slot + EQUITY_DELAY:
                    reason = (
                        self.failure[1]
                        if self.failure and self.failure[0] == slot
                        else "arrival_window_missed"
                    )
                    self._advance(slot, now, reason=reason)
                    self.failure = None
                else:
                    try:
                        self._observe(slot, now)
                    except Exception as exc:
                        self.failure = (slot, operations._error(exc))
                        raise
                    self.failure = None
            now = self._now()
            bounds = _bounds(now)
            status = "complete" if now >= equity.window_end(start) else "idle"
            if status == "idle" and bounds and bounds[0] <= now < bounds[1]:
                status = "healthy"
            self._health(status, now)
        except Exception as exc:
            reason = operations._error(exc)
            key = self.failure or (now.tz_convert(NY).date(), reason)
            if key != self.last_warning:
                self.logger.warning("Equity paper worker blocked (%s)", reason)
                self.last_warning = key
            self._health("blocked", self._now(), reason=reason)


def run(args, *, stop):
    equity_paths(args)
    if not args.authorize_paper:
        raise ValueError("equity paper scheduling requires --authorize-paper")
    profile = equity_profile(not args.whole_shares)
    journal = journal_for(args)
    with operations.worker_lock(args.root):
        requested = _schedule(args, journal, profile)
        path = args.root / "logs" / "phase7-equity-worker.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=1_048_576, backupCount=3)
        logger = logging.Logger(__name__, logging.INFO)
        logger.addHandler(handler)
        runner = Runner(args, requested, journal, profile, clock=operations._utc_now, logger=logger)
        try:
            while not stop.is_set():
                runner.cycle()
                stop.wait(POLL_SECONDS)
        finally:
            handler.close()
