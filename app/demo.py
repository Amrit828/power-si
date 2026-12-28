from app.scenarios import SimulationInput

DEMO_INPUT = SimulationInput(
    current_customers=90,
    at_risk_customers=20,
    monthly_price_cents=5000,
    rival_price_cents=4000,
    hold_retained=10,
    match_retained=18,
    annual_signups=8,
    annual_offer_monthly_retained=8,
    annual_discount_percent=15,
)


def demo_context() -> dict:
    return {
        "source": "synthetic_demo",
        "currency": "USD",
        "previous_customers": 100,
        "current_customers": DEMO_INPUT.current_customers,
        "previous_mrr_cents": 100 * DEMO_INPUT.monthly_price_cents,
        "current_mrr_cents": DEMO_INPUT.current_customers * DEMO_INPUT.monthly_price_cents,
        "agency_cancellations": 8,
        "agency_customers_before_drop": 30,
        "billing_signal": "Failed payments were flat over the comparison windows.",
        "competitor_evidence": {
            "name": "Demo Rival",
            "previous_price_cents": 5000,
            "current_price_cents": DEMO_INPUT.rival_price_cents,
            "first_seen_days_before_drop": 7,
        },
    }
