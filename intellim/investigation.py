"""Reconcile two real snapshots or replay the isolated Power SI example."""

import calendar
import csv
import hashlib
import io
import json
from collections import Counter, defaultdict
from datetime import date, timedelta
from typing import Literal

from pydantic import Field

from intellim import market, offers, saas
from app import demo, feedback

Source = Literal["business", "ledger", "example"]


class Investigation(saas.Schema):
    source: Source
    start: date | None = None
    end: date | None = None
    extra: int = Field(default=0, ge=0, le=10_000_000, strict=True)
    tier: saas.Label | None = None


class Review(saas.Schema):
    source: Source
    day: date
    stars: int = Field(ge=1, le=5, strict=True)
    body: str = Field(min_length=2, max_length=1000)


class Subscription(saas.Schema):
    day: date
    customer_id: saas.Label
    segment: saas.Label
    mrr: offers.Money
    at_risk: Literal["0", "1"] = "0"


def month_end(month):
    return date(2026, month, calendar.monthrange(2026, month)[1]).isoformat()


def example_ledger():
    return [
        {
            "day": month_end(m),
            "customer_id": a["id"],
            "segment": a["segment"],
            "mrr": a["monthly_cents"] / 100,
            "at_risk": str(int(a["at_risk"])),
        }
        for m in range(1, 13)
        for a in demo.ACCOUNTS
        if a["start_month"] <= m < (a["cancel_month"] or 13)
    ]


def sample_csv():
    buf = io.StringIO()
    rows = example_ledger()
    writer = csv.DictWriter(buf, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


def ledger_key(state):
    # Unscoped legacy ledgers cannot reliably be assigned to a product.
    return "analysis_ledger:" + market.identity(market.context(state))


def workspace(state, source):
    if source == "example":
        return "example"
    if source == "ledger":
        owner = ledger_key(state)
        raw = state.get_state(owner)
        if not raw:
            raise ValueError("Import a subscription ledger first.")
        return owner + ":" + hashlib.sha256(raw.encode()).hexdigest()
    business = saas.profile(state)
    return "business:" + market.key(
        [business.company, business.website, business.currency]
    )


def import_csv(state, raw, currency):
    if len(raw) > 10_000_000:
        raise ValueError("CSV exceeds 10 MB")
    try:
        rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), strict=True))
    except (UnicodeError, csv.Error) as exc:
        raise ValueError("Expected a UTF-8 CSV") from exc
    if not 2 <= len(rows) <= 50000:
        raise ValueError("Include 2 to 50,000 rows with at least two full snapshots.")
    seen = set()
    normalized = []
    for i, row in enumerate(rows, 2):
        try:
            item = Subscription.model_validate(row)
        except ValueError as exc:
            raise ValueError(
                f"Invalid subscription row {i}. Check day, customer_id, segment, mrr and at_risk (0 or 1)."
            ) from exc
        key = (item.day, item.customer_id)
        if key in seen:
            raise ValueError(f"Duplicate account on the same day at row {i}.")
        if not item.mrr and item.at_risk == "1":
            raise ValueError(f"Inactive account marked at risk at row {i}.")
        seen.add(key)
        normalized.append(item.model_dump(mode="json"))
    dates = {d for d, _ in seen}
    if len(dates) < 2:
        raise ValueError("Include at least two complete dated snapshots.")
    state.set_state(
        ledger_key(state), json.dumps({"currency": currency, "rows": normalized})
    )
    return {"rows": len(rows), "days": len(dates)}


def add_review(state, review):
    key = workspace(state, review.source)
    with state._conn() as db:
        db.execute(
            "INSERT INTO decision_reviews(workspace,day,stars,body) VALUES(?,?,?,?)",
            (key, str(review.day), review.stars, review.body),
        )
    return {"saved": True}


def review_windows(state, source, start, end):
    key = workspace(state, source)
    window = (end - start).days
    first = start - timedelta(days=window - 1)
    items = []
    if source == "example":
        items = [
            (month_end(11 if month == "November" else 12), stars, body, None)
            for month, stars, body in feedback.SAMPLES
        ]
    with state._conn() as db:
        items.extend(
            tuple(r)
            for r in db.execute(
                "SELECT day,stars,body,NULL FROM decision_reviews WHERE workspace=? AND day BETWEEN ? AND ?",
                (key, str(first), str(end)),
            )
        )
        if source == "business" and (company := saas.profile(state).company):
            items.extend(
                tuple(r)
                for r in db.execute(
                    "SELECT published,NULL,snippet,label FROM feedback WHERE company=? AND source IN ('survey','g2') AND published BETWEEN ? AND ?",
                    (company, str(first), str(end)),
                )
            )
    windows = []
    for left, right in ((first, start), (start + timedelta(days=1), end)):
        reviews = []
        for day, stars, body, mood in items:
            if str(left) <= day <= str(right):
                label, topic = feedback.classify(stars or 3, body)
                reviews.append(
                    {
                        "day": day,
                        "stars": stars,
                        "text": body,
                        "mood": mood or label,
                        "topic": topic,
                    }
                )
        issues = Counter(r["topic"] for r in reviews if r["mood"] == "negative")
        total = len(reviews)
        windows.append(
            {
                "start": str(left),
                "end": str(right),
                "total": total,
                "negative": issues.total(),
                "negative_pct": round(100 * issues.total() / total, 1)
                if total
                else None,
                "topics": dict(issues.most_common()),
                "reviews": sorted(reviews, key=lambda r: r["day"], reverse=True)[:30],
            }
        )
    return windows


def snapshots(state, source):
    days = defaultdict(dict)
    if source == "business":
        profile = saas.profile(state)
        for r in saas.metrics(state):
            if "mrr" in r:
                days[r["day"]][r["tier"]] = r
        complete = {
            d: rows for d, rows in days.items() if rows.keys() == profile.tiers.keys()
        }
        return profile.currency, complete
    if source == "example":
        rows = example_ledger()
        currency = "USD"
    else:
        raw = state.get_state(ledger_key(state))
        if not raw:
            raise ValueError("Import a subscription ledger first.")
        data = json.loads(raw)
        currency, rows = data["currency"], data["rows"]
    for r in rows:
        days[r["day"]][r["customer_id"]] = r
    return currency, days


def totals(rows, by_tier):
    active = (
        sum(r["active"] for r in rows.values())
        if by_tier and all("active" in r for r in rows.values())
        else None
    )
    if not by_tier:
        active = sum(offers.cents(r["mrr"]) > 0 for r in rows.values())
    return {"mrr": sum(offers.cents(r["mrr"]) for r in rows.values()), "active": active}


def reconcile(before, after):
    changes = []
    cohorts = defaultdict(lambda: {"before": 0, "after": 0, "lost": 0, "churn_mrr": 0})
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key, {}), after.get(key, {})
        a, b = offers.cents(old.get("mrr", 0)), offers.cents(new.get("mrr", 0))
        segment = (old if a else new or old)["segment"]
        move = (
            "unchanged"
            if a == b
            else "joined"
            if not a
            else "canceled"
            if not b
            else "expanded"
            if b > a
            else "contracted"
        )
        group = cohorts[segment]
        group["before"] += a
        group["after"] += b
        group["lost"] += int(move == "canceled")
        if move == "canceled":
            group["churn_mrr"] += a
        changes.append(
            {
                "id": key,
                "segment": segment,
                "before": a,
                "after": b,
                "movement": move,
                "risk": new.get("at_risk") == "1",
            }
        )
    moves = {
        k: sum(r["after"] - r["before"] for r in changes if r["movement"] == k)
        for k in ("joined", "expanded", "contracted", "canceled")
    }
    return changes, [{"name": k, **v} for k, v in cohorts.items()], moves


def investigate(state, q):
    currency, days = snapshots(state, q.source)
    dates = sorted(days)
    if len(dates) < 2:
        raise ValueError(
            "Import at least two days of MRR for every pricing tier, or choose the Power SI example."
        )
    end = q.end or date.fromisoformat(dates[-1])
    start = q.start or date.fromisoformat(dates[-2])
    if (
        start >= end
        or str(start) not in days
        or str(end) not in days
        or (end - start).days > 3650
        or start.toordinal() <= (end - start).days
    ):
        raise ValueError(
            "Choose two available dates up to ten years apart, earlier date first."
        )
    by_tier = q.source == "business"
    example = q.source == "example"
    history = [{"day": d, **totals(days[d], by_tier)} for d in dates]
    a, b = days[str(start)], days[str(end)]
    prior, now = totals(a, by_tier), totals(b, by_tier)
    rows, bridge = [], None
    billing = None
    if by_tier:
        groups = [
            {
                "name": k,
                "before": offers.cents(a[k]["mrr"]),
                "after": offers.cents(b[k]["mrr"]),
                "lost": None,
                "churn_mrr": None,
            }
            for k in b
        ]
        if all("failures" in r for r in [*a.values(), *b.values()]):
            billing = [sum(r["failures"] for r in block.values()) for block in (a, b)]
        tier = q.tier or max(b, key=lambda k: b[k]["mrr"])
        if tier not in b:
            raise ValueError("Choose a tier from this snapshot.")
        selected = b[tier]
        n = selected.get("active")
        price = offers.cents(saas.profile(state).tiers[tier])
        mrr = offers.cents(selected["mrr"])
        risk = 0
        affected = []
    else:
        rows, groups, bridge = reconcile(a, b)
        n = now["active"]
        affected = sorted([r for r in rows if r["risk"]], key=lambda r: r["id"])
        # A one-price offer applies to one comparable cohort. Keep other
        # subscriptions at their observed totals instead of using a rounded mean.
        rates = Counter(r["after"] for r in affected)
        if rates:
            price, risk = rates.most_common(1)[0]
        else:
            risk = 0
            paid = Counter(r["after"] for r in rows if r["after"])
            price = paid.most_common(1)[0][0] if paid else 0
        mrr = now["mrr"]
        tier = None
    groups.sort(key=lambda r: r["after"] - r["before"])
    # Stress is a separate overlay. A snapshot of active counts cannot identify churn.
    cap = len(affected) if not by_tier else min(n or 0, mrr // price) if price else 0
    if q.extra > cap:
        raise ValueError("Additional cancellations exceed the eligible accounts.")
    stress = (
        sum(r["after"] for r in affected[: q.extra]) if not by_tier else q.extra * price
    )
    windows = review_windows(state, q.source, start, end)
    topics = windows[1]["topics"]
    leaders = [name for name, value in topics.items() if value == max(topics.values())]
    focus = leaders[0] if len(leaders) == 1 else "mixed" if leaders else None
    if billing and billing[1] > billing[0]:
        focus = "billing"
    action = {
        "reliability": "Compare errors and outages for accounts that left versus accounts that stayed.",
        "support": "Compare support response times for lost and retained accounts.",
        "pricing": "Check exit interviews for price objections before testing a targeted offer.",
        "billing": "Reconcile failed renewals against payment recovery logs before changing prices.",
    }.get(
        focus,
        "Ask customers in the most affected group what changed. Compare their answers with retained customers.",
    )
    events = []
    if by_tier:
        events = [
            {k: r[k] for k in ("day", "tier", "kind", "source")}
            for r in saas.events(state, str(start + timedelta(days=1)), str(end))
        ]
    elif example and str(start) < "2026-12-24" <= str(end):
        events = [
            {
                "day": "2026-12-24",
                "tier": "All",
                "kind": "price_cut",
                "source": "Fictional rival · $50 to $40",
            }
        ]
    default = offers.defaults(
        n or 0, price, risk, example and str(end) == month_end(12)
    )
    return {
        "source": q.source,
        "currency": currency,
        "history": history,
        "start": start,
        "end": end,
        "prior": prior,
        "now": now,
        "billing": billing,
        "groups": groups,
        "bridge": bridge,
        "accounts": rows,
        "events": events[:30],
        "reviews": windows,
        "focus": focus,
        "action": action,
        "tier": tier,
        "tiers": sorted(b) if by_tier else [],
        "target_mrr": mrr,
        "target_count": n,
        "stress": {
            "limit": cap,
            "extra": q.extra,
            "loss": stress,
            "ending_mrr": now["mrr"] - stress,
        },
        "defaults": default,
        "benchmarks": offers.benchmarks(state),
    }
