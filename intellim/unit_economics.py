"""Transparent scenario overlays. No assumed conversion lift from a price cut."""

from pydantic import Field

from intellim.connectors import pricing
from intellim.quantiles import LEVELS
from intellim.saas import Fraction, Schema


class Scenario(Schema):
    months: int = Field(default=12, ge=1, le=12)
    discount: Fraction = 0.20
    annual_discount: Fraction = 0.15
    annual_share: Fraction = 0.30
    churn: Fraction | None = None
    ad_multiplier: float = Field(default=1, ge=0, le=100)


def rate_card(profile, rows):
    breakdown = {}
    for row in rows:
        volume = row.get("seats", row.get("active"))
        tier = row["tier"]
        breakdown[tier] = {
            "units": volume,
            "list_price": profile.tiers[tier],
            "observed_mrr": row["mrr"],
            "list_mrr": pricing.monthly_cost(
                "seat", 0, volume, {"seat_price": profile.tiers[tier]}
            )
            if volume is not None
            else None,
        }
    return breakdown


def compare(profile, scenario, baseline, daily):
    if profile.monthly_churn >= 1:
        raise ValueError("Baseline monthly churn must be below 100%")
    current = daily.iloc[-1]
    cases = {
        "baseline": (0, 0, profile.monthly_churn, 1),
        "match": (scenario.discount, 0, profile.monthly_churn, 1),
        "annual": (
            scenario.annual_discount,
            scenario.annual_share,
            profile.monthly_churn,
            1,
        ),
    }
    if scenario.churn is not None or scenario.ad_multiplier != 1:
        cases["stress"] = (
            0,
            0,
            scenario.churn if scenario.churn is not None else profile.monthly_churn,
            scenario.ad_multiplier,
        )
    out = {}
    for name, (discount, share, churn, ads) in cases.items():
        paths = {}
        for q in LEVELS:
            cash = profile.cash
            depleted = None
            total, gross = 0.0, 0.0
            path = []
            for i, point in enumerate(baseline, 1):
                demand = point[q] * ((1 - churn) / (1 - profile.monthly_churn)) ** i
                # Annual cohort locks its starting run rate for up to twelve periods.
                locked = current.mrr * share
                run_rate = demand * (1 - share)
                revenue = run_rate * (
                    1 - discount if name == "match" else 1
                ) + locked * (1 - discount)
                costs = (run_rate + locked) * (1 - profile.margin)
                profit = revenue - costs
                expenses = profile.monthly_opex + profile.monthly_ads * ads
                cash += profit - expenses
                if cash <= 0 and depleted is None:
                    depleted = i
                total += revenue
                gross += profit
                path.append(
                    dict(
                        day=point["day"],
                        net_mrr=round(revenue, 2),
                        gross_profit=round(profit, 2),
                        cash=round(cash, 2),
                        operating_break_even=bool(profit >= expenses),
                    )
                )
            per_account = (
                gross / (len(baseline) * current.active) if current.active > 0 else 0
            )
            paths[q] = dict(
                path=path,
                revenue=round(total, 2),
                gross_profit=round(gross, 2),
                margin=round(gross / total, 4) if total else None,
                payback_months=round(profile.cac / per_account, 2)
                if per_account > 0
                else None,
                cash_exhausted_month=depleted,
            )
        out[name] = paths
    return out
