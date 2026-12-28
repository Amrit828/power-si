"""Operator-only jobs. No endpoint can cause a billing pull."""

import argparse
import json
import time
from datetime import UTC, datetime

from intellim.connectors import bridge
from intellim.discovery import monitor
from intellim.saas import ingest, profile
from intellim.sentiment import refresh_feedback
from intellim.state_manager import StateManager


def stripe_snapshot(state):
    business = profile(state)
    report = bridge("pull")
    if report["currency"].upper() != business.currency:
        raise ValueError("Stripe currency does not match business context")
    if {r["tier"] for r in report["rows"]} != set(business.tiers):
        raise ValueError(
            "Incomplete or unknown plan set. Reconcile the profile before importing."
        )
    day = datetime.now(UTC).date().isoformat()
    result = ingest(
        state, [dict(day=day, **row) for row in report["rows"]], atomic=True
    )
    return dict(result, day=day, status=report["status"], total_mrr=report["total_mrr"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("job", choices=["stripe", "radar", "sentiment", "monitor"])
    parser.add_argument("--interval-minutes", type=int)
    args = parser.parse_args()
    state = StateManager()
    if args.interval_minutes is not None and (
        args.interval_minutes < 15 or args.job == "stripe"
    ):
        parser.error(
            "Polling is only available for public monitoring, at intervals of 15 minutes or more."
        )
    while True:
        if args.job == "stripe":
            result = stripe_snapshot(state)
        elif args.job == "monitor":
            result = monitor(state)
        else:
            result = (
                monitor(state, pages_only=True)
                if args.job == "radar"
                else refresh_feedback(state)
            )
        print(json.dumps(result, indent=2), flush=True)
        if not args.interval_minutes:
            if args.job != "stripe" and any(r["status"] == "failed" for r in result):
                raise SystemExit(1)
            break
        time.sleep(60 * args.interval_minutes)
