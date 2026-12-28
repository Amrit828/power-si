"""Daily financial observations, partial upserts and auditable cohort comparisons."""

import json
from datetime import date, timedelta
from typing import Annotated, Literal

import pandas as pd
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from intellim import market

from intellim.public_web import public_url

Amount = Annotated[float, Field(ge=0, le=1e15)]
Count = Annotated[int, Field(ge=0, le=10**12)]
Fraction = Annotated[float, Field(ge=0, le=1)]
Label = Annotated[str, Field(min_length=1, max_length=150)]


class Schema(BaseModel):
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, str_strip_whitespace=True
    )


class Product(Schema):
    company: str = Field(default="", max_length=150)
    website: str = Field(default="", max_length=255)
    product: str = Field(default="", max_length=1200)
    segments: list[Label] = []

    @field_validator("website")
    @classmethod
    def normalize_website(cls, value):
        if not value:
            return ""
        return public_url(value if "://" in value else "https://" + value)


class Profile(Product):
    currency: str = Field(pattern="^[A-Z]{3}$")
    tiers: dict[Label, Amount] = Field(min_length=1)
    margin: Fraction
    cac: Amount
    cash: Amount
    monthly_opex: Amount
    monthly_ads: Amount
    monthly_churn: Fraction


class Metric(Schema):
    day: date
    tier: Label
    mrr: Amount | None = None
    active: Count | None = None
    seats: Count | None = None
    trials: Count | None = None
    converted: Count | None = None
    failures: Count | None = None
    open_failed_invoices_30d: Count | None = None
    cancellations: Count | None = None
    usage: Amount | None = None

    @model_validator(mode="after")
    def consistent(self):
        if (
            self.trials is not None
            and self.converted is not None
            and self.converted > self.trials
        ):
            raise ValueError("Converted exceeds trials")
        if len(self.model_dump(exclude_none=True)) <= 2:
            raise ValueError("Supply a measurement")
        return self


class Event(Schema):
    day: date
    tier: Label = "ALL"
    kind: Literal["deploy", "outage", "promo", "billing_incident"]
    source: Label
    description: str = Field(min_length=1, max_length=1000)


def profile(state):
    raw = state.get_state("saas_profile")
    if not raw:
        raise ValueError("Set a business profile before entering financial data")
    return Profile.model_validate_json(raw)


def set_profile(state, value):
    if state.get_state("saas_profile"):
        prior = profile(state)
        changed_owner = market.identity(prior.model_dump()) != market.identity(value.model_dump())
        if changed_owner or (prior.currency, prior.tiers.keys()) != (value.currency, value.tiers.keys()):
            with state._conn() as db:
                if db.execute("SELECT 1 FROM saas_metrics LIMIT 1").fetchone():
                    if changed_owner:
                        raise ValueError(
                            "Daily financial data belongs to this product. Use a separate workspace for another company."
                        )
                    raise ValueError(
                        "Use a separate database for a different currency or cohort universe"
                    )
    state.set_state("saas_profile", value.model_dump_json())
    return value


def ingest(state, rows, *, atomic=False):
    business = profile(state)
    errors = []
    with state._conn() as db:
        db.execute("BEGIN IMMEDIATE")
        for i, raw in enumerate(rows):
            try:
                row = Metric.model_validate(
                    {k: v for k, v in raw.items() if v not in ("", None)}
                )
                if row.tier not in business.tiers:
                    raise ValueError("Unknown tier")
                key = (row.day.isoformat(), row.tier)
                prev = db.execute(
                    "SELECT payload FROM saas_metrics WHERE day=? AND tier=?", key
                ).fetchone()
                merged = json.loads(prev[0]) if prev else {}
                merged.update(row.model_dump(mode="json", exclude_none=True))
                valid = Metric.model_validate(merged)
                db.execute(
                    "INSERT OR REPLACE INTO saas_metrics VALUES(?,?,?)",
                    (*key, valid.model_dump_json(exclude_none=True)),
                )
            except (ValueError, AttributeError) as e:
                if atomic:
                    raise ValueError("Invalid billing snapshot. Nothing saved.") from e
                reason = (
                    e.errors()[0]["msg"] if isinstance(e, ValidationError) else str(e)
                )
                errors.append(dict(index=i, reason=reason))
    return dict(accepted=len(rows) - len(errors), errors=errors)


def metrics(state):
    with state._conn() as db:
        return [
            json.loads(r[0])
            for r in db.execute("SELECT payload FROM saas_metrics ORDER BY day,tier")
        ]


def events(state, first="0001-01-01", last="9999-12-31"):
    urls, _ = market.scope(state)
    with state._conn() as db:
        return [
            dict(r) | {"evidence": json.loads(r["evidence"])}
            for r in db.execute(
                "SELECT * FROM saas_events WHERE day BETWEEN ? AND ? ORDER BY day DESC,id DESC",
                (first, last),
            )
            if urls is None
            or r["source"] in urls
            or r["kind"] in ("deploy", "outage", "promo", "billing_incident")
        ]


class CohortEvents:
    def __init__(self, rows):
        self.rows = rows

    def _events_df(self):
        return pd.DataFrame(
            [
                dict(
                    date=pd.Timestamp(r["day"]),
                    entity_id=r["tier"],
                    event_id=str(r["id"]),
                    event_type=r["kind"],
                    event_title=r["source"],
                    event_strength=1.0 if r["tier"] != "ALL" else 0.5,
                )
                for r in self.rows
            ]
        )

    def find_likely_event(
        self,
        entity_id: str,
        target_date: str,
        signal_target: str | None = None,
        lookback_days: int = 5,
    ) -> dict:
        df = self._events_df()
        if df.empty:
            return {}

        target_dt = pd.to_datetime(target_date, errors="coerce")
        if pd.isna(target_dt):
            return {}

        start_dt = target_dt - timedelta(days=lookback_days)

        candidates = df[(df["date"] >= start_dt) & (df["date"] <= target_dt)].copy()

        if candidates.empty:
            return {}

        if "entity_id" in candidates.columns:
            candidates = candidates[
                (candidates["entity_id"].astype(str) == str(entity_id))
                | (candidates["entity_id"].astype(str) == "ALL")
            ]

        if candidates.empty:
            return {}

        if signal_target and "signal_target" in candidates.columns:
            preferred = candidates[
                candidates["signal_target"].astype(str) == str(signal_target)
            ].copy()
            if not preferred.empty:
                candidates = preferred

        if "event_strength" not in candidates.columns:
            candidates["event_strength"] = 0.5

        candidates["event_strength"] = pd.to_numeric(
            candidates["event_strength"], errors="coerce"
        ).fillna(0.5)

        # strongest and latest event wins
        candidates = candidates.sort_values(
            ["event_strength", "date"], ascending=[False, False]
        )

        best = candidates.iloc[0]

        return {
            "event_id": best.get("event_id"),
            "event_date": str(best.get("date").date())
            if pd.notna(best.get("date"))
            else None,
            "event_type": best.get("event_type"),
            "event_title": best.get("event_title", best.get("event_name")),
            "event_description": best.get("event_description", best.get("notes")),
            "event_scope": best.get("event_scope"),
            "signal_target": best.get("signal_target"),
            "event_strength": float(best.get("event_strength", 0.5)),
            "impact_direction": best.get("impact_direction"),
            "signal_story": best.get("signal_story"),
            "priority": best.get("priority"),
            "notes": best.get("notes"),
        }


def diagnose(state, metric, days, trace, *, sample=None, billing_totals=None):
    data = metrics(state) if sample is None else sample
    tiers = (
        profile(state).tiers
        if sample is None
        else dict.fromkeys(r["tier"] for r in data)
    )
    required = ["trials", "converted"] if metric == "conversion" else ["mrr"]
    by_day = {}
    for row in data:
        if all(k in row for k in required):
            by_day.setdefault(row["day"], {})[row["tier"]] = row
    complete = [d for d, rows in by_day.items() if rows.keys() == tiers.keys()]
    if not complete:
        raise ValueError("No complete cohort snapshot for that metric")
    end = date.fromisoformat(complete[-1])
    start = end - timedelta(days=days)
    if start.isoformat() not in complete:
        raise ValueError(f"Missing complete comparison snapshot for {start}")
    a, b = by_day[start.isoformat()], by_day[end.isoformat()]

    def value(rows):
        if metric == "mrr":
            return round(sum(r["mrr"] for r in rows), 2)
        trials = sum(r["trials"] for r in rows)
        if not trials:
            raise ValueError("Conversion undefined for zero trials")
        return sum(r["converted"] for r in rows) / trials

    before, after = value(a.values()), value(b.values())
    cohorts = []
    for tier in tiers:
        x, y = value([a[tier]]), value([b[tier]])
        cohorts.append(dict(tier=tier, before=x, after=y, change=round(y - x, 8)))
    cohorts.sort(key=lambda r: r["change"])
    loss = sum(max(0, -r["change"]) for r in cohorts)
    if metric == "mrr" and loss:
        for c in cohorts:
            c["share_of_gross_loss"] = round(max(0, -c["change"]) / loss, 4)
    trace("get_cohort_breakdown", dict(start=str(start), end=str(end), cohorts=cohorts))
    billing = {"status": "unknown"}
    if billing_totals:
        x, y = billing_totals
        rates = [r["failures"] / r["attempts"] for r in billing_totals]
        difference = round(100 * (rates[1] - rates[0]), 4)
        billing = dict(
            status="nearly stable"
            if abs(difference) <= 0.2
            else "increased"
            if difference > 0
            else "no increase",
            previous_rate=rates[0],
            current_rate=rates[1],
            change_pp=difference,
            additional_loss=y["lost_mrr"] - x["lost_mrr"],
        )
    for field in ["failures", "open_failed_invoices_30d"]:
        if all(field in r for r in [*a.values(), *b.values()]):
            x, y = (sum(r[field] for r in rows.values()) for rows in (a, b))
            billing = dict(
                measure=field,
                before=x,
                after=y,
                status="increased" if y > x else "no increase",
            )
            break
    trace("check_billing_failures", billing)
    recent = events(state, str(end - timedelta(days=21)), str(end))
    trace("get_competitor_and_internal_events", recent)
    match = CohortEvents(recent).find_likely_event(
        cohorts[0]["tier"], str(end), lookback_days=21
    )
    trace("rank_by_cohort_and_recency", match)
    with state._conn() as db:
        pred = (
            db.execute(
                "SELECT * FROM saas_predictions WHERE day=? ORDER BY rowid DESC LIMIT 1",
                (str(end),),
            ).fetchone()
            if metric == "mrr"
            else None
        )
    band = (
        None
        if not pred
        else dict(pred) | {"outside": not pred["p10"] <= after <= pred["p90"]}
    )
    trace("check_prediction_band", band)
    message = f"{metric.upper()} moved from {before:,.2f} to {after:,.2f}."
    if metric == "conversion":
        message = f"Trial conversion moved from {before:.2%} to {after:.2%}."
    if cohorts[0]["change"] < 0:
        message += f" {cohorts[0]['tier']} had the largest decline."
    message += {
        "unknown": " Payment failure counts are missing.",
        "increased": " Payment failures rose. Check billing first.",
        "no increase": " Payment failures did not increase.",
        "nearly stable": " The failure rate changed by at most 0.2 percentage points.",
    }[billing["status"]]
    if match:
        message += f" Check {match['event_type']} on {match['event_date']} [event {match['event_id']}]. Timing alone cannot establish causation."
    else:
        message += " No matching event in the 21-day window."
    return dict(
        summary=message,
        metric=metric,
        as_of=end,
        before=before,
        after=after,
        cohorts=cohorts,
        billing=billing,
        candidate=match,
        band=band,
    )
