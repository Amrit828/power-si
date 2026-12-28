"""Read one consistent, bounded SQLite export. Store aggregates and redacted reviews only."""

import csv
import io
import json
import re
import sqlite3
from bisect import bisect_left
from collections import Counter, defaultdict
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path

from app.feedback import ReviewIndex
from intellim import market, public_web, retention_csv

FUNNEL = ("visit", "signup", "activated", "paid")
FEATURES = ("feature_used", "feature_liked", "feature_error")
LIMIT = 50000


def key(product):
    return "connected:v1:" + market.identity(product)


def saved(state, product):
    return json.loads(state.get_state(key(product), "{}"))


def read(db, fields, table, optional=False):
    if optional and not db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
        return []
    result = db.execute(f"SELECT {fields} FROM {table} LIMIT {LIMIT + 1}").fetchall()
    if len(result) > LIMIT:
        raise ValueError(f"{table} exceeds {LIMIT} rows. Narrow the export window.")
    return result


def token(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
        raise ValueError("Supply opaque IDs and short feature codes only.")
    return value


def integer(value):
    if not isinstance(value, int) or not 0 <= value <= 10**12:
        raise ValueError("Counts and amounts must be non-negative integers.")
    return value


def snapshot_day(day):
    if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError("Use YYYY-MM-DD snapshot dates.")
    if date.fromisoformat(day) >= datetime.now(UTC).date():
        raise ValueError("Only closed UTC days can be collected.")
    return day


def event_summary(events, opening, lost):
    """Count distinct actors in order and distinct feature accounts per interval."""
    stages = Counter()
    reached = {}
    features = defaultdict(lambda: defaultdict(set))
    for stamp, actor, account, kind, feature in sorted(events, key=lambda row: row[0]):
        if kind in FUNNEL:
            step, last = reached.get(actor, (0, None))
            if step < len(FUNNEL) and kind == FUNNEL[step] and (last is None or stamp > last):
                stages[kind] += 1
                reached[actor] = (step + 1, stamp)
        elif account in opening:
            features[feature][kind].add(account)
    return {
        "events": len(events),
        "funnel": {stage: stages[stage] for stage in FUNNEL},
        "features": [
            {"feature": code, **{kind: len(group[kind]) for kind in FEATURES},
             "errors_left": len(group["feature_error"] & lost)}
            for code, group in sorted(features.items())
        ],
    }


def build(db, domain):
    controls = {}
    currencies = set()
    for host, day, currency, count, mrr, events in read(
        db, "domain,day,currency,active_accounts,mrr_cents,event_count", "psi_control"
    ):
        if host != domain or day in controls or not re.fullmatch("[A-Z]{3}", currency or ""):
            raise ValueError("Expected a single matching domain, one control per date and a currency code.")
        currencies.add(currency)
        controls[snapshot_day(day)] = (integer(count), integer(mrr), integer(events))
    dates = sorted(controls)
    if not 2 <= len(dates) <= 366 or len(currencies) != 1:
        raise ValueError("Provide 2–366 closed snapshots in one currency.")
    snapshots = {day: {} for day in dates}
    for day, account, mrr in read(db, "day,account_id,mrr_cents", "psi_accounts"):
        if day not in controls or account in snapshots[day]:
            raise ValueError("Unexpected snapshot or duplicate account.")
        snapshots[day][token(account)] = integer(mrr)

    batches = defaultdict(list)
    seen = {}
    duplicates = 0
    for event_id, ts, actor, account, kind, feature in read(
        db, "event_id,occurred_at,actor_id,account_id,kind,feature", "psi_events"
    ):
        token(event_id)
        token(actor)
        if account:
            token(account)
        if kind in FEATURES:
            token(account)
            token(feature)
        elif kind not in FUNNEL or feature:
            raise ValueError("Unsupported event kind or unexpected feature.")
        try:
            stamp = datetime.fromisoformat(ts)
        except (TypeError, ValueError) as exc:
            raise ValueError("Invalid event timestamp.") from exc
        if stamp.tzinfo is None:
            raise ValueError("Events need an explicit time zone.")
        stamp = stamp.astimezone(UTC)
        pos = bisect_left(dates, stamp.date().isoformat())
        if not 0 < pos < len(dates):
            raise ValueError("Event outside closed snapshot intervals.")
        item = (stamp, actor, account, kind, feature)
        if event_id in seen:
            if seen[event_id] != item:
                raise ValueError("Conflicting copies of an event ID.")
            duplicates += 1
            continue
        seen[event_id] = item
        batches[dates[pos]].append(item)

    history = []
    periods = {}
    previous = None
    for day, current in snapshots.items():
        total = sum(current.values())
        if controls[day] != (len(current), total, len(batches[day])):
            raise ValueError(f"Control mismatch on {day}. Check account, MRR and unique event totals.")
        point = {"day": day, "active": len(current)}
        if previous is not None:
            lost = previous.keys() - current.keys()
            joined = current.keys() - previous.keys()
            retained = previous.keys() & current.keys()
            point.update(lost=len(lost), joined=len(joined))
            periods[day] = event_summary(batches[day], previous, lost) | {
                "opening": sum(previous.values()), "closing": total,
                "departed": sum(previous[k] for k in lost),
                "arrived": sum(current[k] for k in joined),
                "retained_delta": sum(current[k] - previous[k] for k in retained),
            }
        history.append(point)
        previous = current

    comments = read(db, "review_id,day,account_id,stars,body", "psi_reviews", optional=True)
    index = ReviewIndex()
    reviews = []
    if comments:
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["review_id", "date", "account_id", "stars", "body"])
        for rid, day, account, stars, body in comments:
            if not dates[0] < snapshot_day(day) <= dates[-1]:
                raise ValueError("Review outside snapshot window.")
            if not isinstance(body, str) or len(body) > 4000:
                raise ValueError("Use redacted review text up to 4000 characters.")
            writer.writerow([token(rid), day, token(account) if account else "", stars,
                             re.sub(r"\S+@\S+", "[email removed]", body)])
        reviews = retention_csv.reviews(output.getvalue().encode(), snapshots=snapshots, index=index)
    return {
        "history": history, "reviews": reviews, "duplicates": index.duplicates,
        "collection": {"domain": domain, "currency": currencies.pop(), "periods": periods,
                       "duplicate_events": duplicates, "collected": datetime.now(UTC).isoformat()},
    }


def collect(state, path, *, preview=False):
    product = market.context(state)
    if not product or not product.get("website"):
        raise ValueError("Save a product and public website in this workspace first.")
    domain = public_web.domain_of(product["website"])
    uri = Path(path).resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        result = build(db, domain)
    if not preview:
        if market.context(state) != product:
            raise ValueError("Product changed during collection. Retry for the current product.")
        prior = saved(state, product)
        if prior and prior["history"][-1]["day"] > result["history"][-1]["day"]:
            raise ValueError("Older export would roll the workspace back.")
        state.set_state(key(product), json.dumps(result))
    return result


def evidence(data, counts, diagnosis):
    meta = data.get("collection")
    if not meta:
        return None
    period = meta["periods"][counts["end"]]
    prior = meta["periods"].get(counts["start"]) if diagnosis.get("previous_start") else None
    details = []
    if prior:
        observed = []
        for stage, label in zip(FUNNEL, ("visitors", "signups", "activations", "paid conversions")):
            before, after = prior["funnel"][stage], period["funnel"][stage]
            if before != after:
                observed.append(f"{label} went from {before:,} to {after:,}")
        if observed:
            details.append("In the recorded funnel, " + " and ".join(observed) + ".")
    left = counts["lost"]
    stayed = counts["before"] - left
    if left and stayed:
        for row in sorted(period["features"], key=lambda r: -r["errors_left"]):
            matched = row["errors_left"]
            retained = row["feature_error"] - matched
            if matched >= 2 and matched * stayed > retained * left:
                details.append(
                    f"{row['feature']} errors affected {matched} of {left} accounts that left "
                    f"and {retained} of {stayed} that stayed. Check the event sequence before blaming the error."
                )
                break
    return {k: v for k, v in meta.items() if k != "periods"} | period | {
        "previous_funnel": prior["funnel"] if prior else None,
        "detail": " ".join(details),
    }


def example():
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript((Path(__file__).resolve().parents[1] / "data/examples/collection.sql").read_text(encoding="utf-8"))
        return build(db, "demo.example.org") | {"sample": True}
