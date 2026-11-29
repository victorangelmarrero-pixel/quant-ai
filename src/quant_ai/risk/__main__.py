"""Manual controls for the offline risk journal."""

import argparse

import duckdb

from quant_ai.config import load_settings
from quant_ai.risk.storage import RiskJournal, engage, switch_event, switch_status, verify_integrity

CONFIRM_RESET = "RESET-RISK-KILL-SWITCH"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["kill-switch"])
    parser.add_argument("action", choices=["status", "engage", "reset", "verify"])
    parser.add_argument("--confirm")
    args = parser.parse_args()
    if args.action == "reset" and args.confirm != CONFIRM_RESET:
        parser.error(f"reset requires --confirm {CONFIRM_RESET}")
    try:
        with RiskJournal(load_settings().data_dir).transaction() as connection:
            if not verify_integrity(connection):
                raise ValueError("risk journal integrity check failed")
            if args.action == "verify":
                print("HYPOTHETICAL | risk journal hash chains verified")
                return
            if args.action == "engage":
                engage(connection, "manual", actor="operator_cli")
            elif args.action == "reset":
                switch_event(connection, False, "manual_reset", actor="operator_cli")
            engaged, reason = switch_status(connection)
    except (OSError, ValueError, duckdb.Error) as exc:
        parser.error(str(exc))
    print(f"HYPOTHETICAL | kill switch {'engaged' if engaged else 'clear'} | {reason}")


if __name__ == "__main__":
    main()
