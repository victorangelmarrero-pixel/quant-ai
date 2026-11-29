"""Transactional capacity accounting for offline approvals."""

from datetime import timedelta
from hashlib import sha256


def snapshot_reason(db, state, at, *, fills=0):
    if state.as_of != at:
        return "snapshot_as_of_mismatch"
    previous = db.execute(
        """SELECT session_id, version, as_of, snapshot_hash, total_trades
           FROM risk_snapshots WHERE account_id = ?""",
        [state.account_id],
    ).fetchone()
    digest = sha256(state.model_dump_json().encode()).hexdigest()
    if previous:
        session, version, as_of, old_hash, total_trades = previous
        if session != state.session_id:
            return "snapshot_session_mismatch"
        if at < as_of or state.version < version:
            return "snapshot_version_stale"
        if state.version == version:
            return "snapshot_version_conflict" if digest != old_hash or fills else None
        if state.total_trades != total_trades + fills:
            return "snapshot_unreconciled_entries"
    elif fills:
        return "snapshot_unreconciled_entries"
    db.execute(
        """INSERT OR REPLACE INTO risk_snapshots VALUES (?, ?, ?, ?, ?, ?)""",
        [state.account_id, state.session_id, state.version, at, digest, state.total_trades],
    )
    return None


def pending(db, state, at):
    db.execute(
        """UPDATE risk_reservations SET status = 'expired', settled_at = ?
           WHERE account_id = ? AND status = 'pending' AND expires_at <= ?""",
        [at, state.account_id, at],
    )
    return db.execute(
        """SELECT symbol, cluster, side, notional, cash FROM risk_reservations
           WHERE account_id = ? AND status = 'pending' ORDER BY id""",
        [state.account_id],
    ).fetchall()


def reserve(db, order, state, at, notional, cash):
    identifier = sha256(
        repr((state.account_id, state.session_id, order.idempotency_key)).encode()
    ).hexdigest()
    expires = at + timedelta(seconds=min(order.timeframe.seconds, 3600))
    db.execute(
        """INSERT INTO risk_reservations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', NULL)""",
        [
            identifier,
            state.account_id,
            state.session_id,
            order.symbol.upper(),
            order.cluster,
            order.side,
            notional,
            cash,
            expires,
        ],
    )
    return identifier
