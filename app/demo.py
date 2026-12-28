"""Power SI's synthetic first year, with one $50 monthly plan."""
from app.scenarios import SimulationInput

MONTHLY_PRICE = 5000


def subscriptions() -> list[dict]:
    accounts = []
    for month, signups in enumerate([5, 6, 7, 8, 8, 9, 10, 11, 12, 14, 15, 0], 1):
        for _ in range(signups):
            index = len(accounts) + 1
            canceled = {33: 7, 34: 8, 36: 9, 48: 10, 60: 11}.get(index)
            if index in (1, 4, 7, 10, 13, 16, 19, 22, 41, 44):
                canceled = 12
            accounts.append({
                "id": f"PS-{index:03}",
                "segment": "agency" if index <= 30 else "software",
                "start_month": month,
                "cancel_month": canceled,
                "monthly_cents": MONTHLY_PRICE,
                "at_risk": canceled is None and index <= 28,
            })
    return accounts


ACCOUNTS = subscriptions()


def monthly_metrics(month: int) -> dict:
    active = [
        row for row in ACCOUNTS
        if row["start_month"] <= month and (row["cancel_month"] or 13) > month
    ]
    return {
        "month": f"2026-{month:02}",
        "customers": len(active),
        "mrr_cents": sum(row["monthly_cents"] for row in active),
        "new": sum(row["start_month"] == month for row in ACCOUNTS),
        "canceled": sum(row["cancel_month"] == month for row in ACCOUNTS),
    }


HISTORY = [monthly_metrics(month) for month in range(1, 13)]

DEMO_INPUT = SimulationInput(
    current_customers=HISTORY[-1]["customers"],
    at_risk_customers=sum(row["at_risk"] for row in ACCOUNTS),
    monthly_price_cents=MONTHLY_PRICE,
    rival_price_cents=4000,
    hold_retained=10,
    match_retained=18,
    annual_signups=8,
    annual_offer_monthly_retained=8,
    annual_discount_percent=15,
)


def demo_context() -> dict:
    agencies = [row for row in ACCOUNTS if row["segment"] == "agency"]
    return {
        "company": "Power SI",
        "history": HISTORY,
        "source": "synthetic_demo",
        "currency": "USD",
        "previous_customers": HISTORY[-2]["customers"],
        "current_customers": DEMO_INPUT.current_customers,
        "previous_mrr_cents": HISTORY[-2]["mrr_cents"],
        "current_mrr_cents": HISTORY[-1]["mrr_cents"],
        "agency_cancellations": sum(row["cancel_month"] == 12 for row in agencies),
        "agency_customers_before_drop": sum(row["cancel_month"] in (None, 12) for row in agencies),
        "billing_signal": "Failed payments were flat over the comparison windows.",
        "competitor_evidence": {
            "name": "Demo Rival",
            "previous_price_cents": 5000,
            "current_price_cents": DEMO_INPUT.rival_price_cents,
            "first_seen_days_before_drop": 7,
        },
    }
