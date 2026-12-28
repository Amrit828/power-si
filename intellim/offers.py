"""Targeted price offers, using Power SI's exact one-month calculator."""

import json
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated

from pydantic import Field

from intellim import market, saas
from app import demo, scenarios as offers

Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
Quantity = Annotated[int, Field(ge=0, le=10_000_000, strict=True)]


def cents(value):
    return int((Decimal(str(value)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


class Offer(saas.Schema):
    currency: str = Field(pattern="^[A-Z]{3}$")
    customers: Quantity
    at_risk: Quantity
    price: Money
    rival: Money
    hold: Quantity
    match: Quantity
    annual: Quantity
    monthly: Quantity
    discount: int = Field(ge=0, le=100, strict=True)
    # Preserve actual recurring revenue outside the target group, even with mixed rates.
    starting_mrr: Money | None = None


def compare(value):
    quantity = value.at_risk
    price, target = cents(value.price), cents(value.rival)
    data = offers.SimulationInput(
        current_customers=value.customers,
        at_risk_customers=quantity,
        monthly_price_cents=price,
        rival_price_cents=target,
        hold_retained=value.hold,
        match_retained=value.match,
        annual_signups=value.annual,
        annual_offer_monthly_retained=value.monthly,
        annual_discount_percent=value.discount,
    )
    result = offers.simulate(data)
    starting = (
        result.current_mrr_cents
        if value.starting_mrr is None
        else cents(value.starting_mrr)
    )
    fixed = starting - quantity * price
    if fixed < 0 or (value.customers == quantity and fixed):
        raise ValueError(
            "The targeted accounts must fit the starting MRR. Check account count and price."
        )
    offset = starting - result.current_mrr_cents
    options = []
    for option in result.scenarios:
        options.append(
            {
                "strategy": option.scenario,
                "retained": option.ending_customers,
                "lost": option.lost_customers,
                "mrr": option.ending_mrr_cents + offset,
                "cash": option.next_month_cash_cents + offset,
                "delta": option.mrr_delta_vs_hold_cents,
            }
        )

    def leaders(metric):
        best = max(row[metric] for row in options)
        return [row["strategy"] for row in options if row[metric] == best]

    # Strictly beat both alternatives. Divide only after rounding annual invoices.
    need = max(options[0]["mrr"], options[1]["mrr"]) - fixed - value.monthly * price
    invoice = result.annual_invoice_per_signup_cents
    threshold = (
        0 if need < 0 else (12 * need + 6 + invoice - 1) // invoice if invoice else None
    )
    match_need = max(options[0]["mrr"], options[2]["mrr"]) - fixed
    match_min = match_need // target + 1 if target else None
    return {
        "currency": value.currency,
        "starting": starting,
        "fixed": fixed,
        "invoice": invoice,
        "options": options,
        "mrr_leaders": leaders("mrr"),
        "cash_leaders": leaders("cash"),
        "gap": max(o["mrr"] for o in options) - sorted(o["mrr"] for o in options)[1],
        "annual_min": threshold
        if threshold is not None and threshold <= quantity - value.monthly
        else None,
        "match_min": match_min
        if match_min is not None and match_min <= quantity
        else None,
    }


def defaults(customers, price, risk, example=False):
    if example:
        d = demo.DEMO_INPUT
        return {
            "customers": customers,
            "price": price / 100,
            "rival": d.rival_price_cents / 100,
            "at_risk": risk,
            "hold": d.hold_retained,
            "match": d.match_retained,
            "annual": d.annual_signups,
            "monthly": d.annual_offer_monthly_retained,
            "discount": d.annual_discount_percent,
        }
    return {
        "customers": customers,
        "price": price / 100,
        "rival": price / 100,
        "at_risk": risk,
        "hold": risk,
        "match": risk,
        "annual": 0,
        "monthly": risk,
        "discount": 0,
    }


def benchmarks(state):
    """Only offer the active watchlist and keep currency and billing terms visible."""
    valid = {
        w["url"]: w["name"]
        for w in market.watches(market.current(state))
        if w["kind"] == "pricing"
    }
    failed = {
        s["url"]
        for s in json.loads(state.get_state("radar_refresh", "[]"))
        if s["status"] == "failed"
    }
    rows = []
    with state._conn() as db:
        for r in db.execute("SELECT * FROM radar_pages ORDER BY url"):
            if r["url"] not in valid or r["url"] in failed:
                continue
            for plan, v in json.loads(r["payload"]).items():
                if not isinstance(v, dict) or "amount" not in v:
                    continue
                symbol = v["symbol"].strip()
                currency = {"$": "USD", "₹": "INR", "£": "GBP", "€": "EUR"}.get(
                    symbol, symbol
                )
                rows.append(
                    {
                        "name": valid[r["url"]],
                        "plan": plan,
                        "currency": currency,
                        "amount": v["amount"],
                        "terms": v["terms"],
                        "billing": v["billing"],
                        "url": r["url"],
                        "checked": r["checked"],
                    }
                )
    return rows
