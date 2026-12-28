"""Isolated, reproducible founder decisions. No writes to the operator's metrics or radar."""

from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from threading import Lock
from typing import Literal

from pydantic import Field

from intellim import analyst, saas
from intellim.competitor_radar import Watch, observe
from intellim.state_manager import StateManager

LOCK = Lock()
START = "2026-11-30"
END = "2026-12-28"
CUT = "2026-12-10"


class Replay(saas.Schema):
    case: Literal["ravi", "flowpilot"] = "ravi"
    returning: int = Field(default=10, ge=0, le=20)
    offer: int = Field(default=850, ge=0, le=1000)
    annual_customers: int = Field(default=12, ge=0, le=40)
    match_churn: saas.Fraction = 0.035
    question: str = Field(default="", max_length=500)
    use_llm: bool = True


def rupees(v):
    return int(Decimal(v).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def winback(before, lost, price, rival, returning, offer):
    if not 0 <= returning <= lost <= before:
        raise ValueError("Returning shops must be among those lost")
    retained = before - lost
    current = retained * price
    cash = {
        "baseline": current,
        "match": retained * rival,
        "targeted": current + returning * offer,
    }
    return {key: {"revenue": v, "change": v - current} for key, v in cash.items()}


def contracts(current, rival, inputs):
    n, price = inputs["at_risk"], inputs["price"]
    unaffected = current - n * price
    if unaffected < 0:
        raise ValueError("At-risk contract value exceeds current revenue")
    margin = Decimal(str(inputs["margin"]))
    cases = {}
    for name, rate, fee, count in [
        ("baseline", inputs["churn"], price, 0),
        ("match", inputs["match_churn"], rival, 0),
        ("annual", inputs["churn"], price, inputs["annual_customers"]),
    ]:
        annual = Decimal(count * price) * (1 - Decimal(str(inputs["annual_discount"])))
        retention = 1 - Decimal(str(rate))
        path = [
            unaffected + annual + Decimal((n - count) * fee) * retention**month
            for month in range(inputs["months"])
        ]
        total = sum(path)
        if name == "baseline":
            baseline = total
        cases[name] = {
            "revenue": rupees(total),
            "gross_profit": rupees(total * margin),
            "upfront_billings": rupees(annual * inputs["months"]),
            "change": rupees(total - baseline),
            "unrounded": str(total),
            "gain_pct": round(float(100 * (total / baseline - 1)), 2),
            "at_risk_gain_pct": round(
                float(
                    100
                    * (total - baseline)
                    / (baseline - unaffected * inputs["months"])
                ),
                2,
            ),
            "monthly_revenue": [round(float(v), 2) for v in path],
        }
    return cases


def price_event(state, tier, price, rival):
    watch = Watch(
        name="Rival X",
        kind="pricing",
        url="https://rival.example/pricing",
        tiers=[tier],
        terms="per month",
        billing="Monthly",
        cohort_map={tier: tier},
    )
    snapshots = [
        {"day": d, "html": f"<h3>{tier}</h3><div>₹{v} per month</div>Monthly"}
        for d, v in [("2026-12-09", price), (CUT, rival)]
    ]
    with LOCK:
        if not saas.events(state):
            for record in snapshots:
                observe(
                    state,
                    watch,
                    record["html"],
                    observed_at=datetime.fromisoformat(record["day"]).replace(
                        tzinfo=UTC
                    ),
                )
    return snapshots, saas.events(state)[0]


def replay(base_path, request):
    trace = []

    def log(tool, output):
        trace.append(
            {
                "tool": tool,
                "timestamp": datetime.now(UTC).isoformat(),
                "output": output,
            }
        )

    folder = Path(base_path).parent / "illustrations"
    folder.mkdir(parents=True, exist_ok=True)
    state = StateManager(folder / (request.case + ".db"))
    simple = request.case == "ravi"
    if simple:
        inputs = {
            "shops": 100,
            "lost": 20,
            "price": 1000,
            "returning": request.returning,
            "offer": request.offer,
            "assumptions": "Illustrative dates, cancellation batches and unchanged billing counts. No added returns in the blanket-cut case.",
        }
        segments = {
            "Local shops": [
                inputs["shops"] * inputs["price"],
                (inputs["shops"] - inputs["lost"]) * inputs["price"],
            ]
        }
        billing = [{"attempts": 100, "failures": 2, "lost_mrr": 0} for _ in range(2)]
        inputs["cancellations"] = [
            {"day": "2026-12-05", "shops": 4},
            {"day": "2026-12-18", "shops": 16},
        ]
        rival = 700
    else:
        inputs = {
            "at_risk": 40,
            "price": 5000,
            "churn": 0.06,
            "match_churn": request.match_churn,
            "annual_customers": request.annual_customers,
            "annual_discount": 0.15,
            "margin": 0.82,
            "months": 12,
        }
        segments = {
            "Mid-market monthly": [550000, 457600],
            "SMB monthly": [250000, 242000],
            "Annual customers": [200000, 190400],
        }
        billing = [
            {"attempts": 1000, "failures": 20, "lost_mrr": 20000},
            {"attempts": 1000, "failures": 21, "lost_mrr": 21000},
        ]
        rival = 4000
    sample = [
        {"day": day, "tier": tier, "mrr": values[i]}
        for tier, values in segments.items()
        for i, day in enumerate([START, END])
    ]
    log(
        "synthetic_inputs",
        {"metrics": sample, "billing": billing, "assumptions": inputs},
    )
    html, event = price_event(state, next(iter(segments)), inputs["price"], rival)
    price = event["evidence"]
    rival = int(price["after"]["amount"])
    lag = (date.fromisoformat(END) - date.fromisoformat(event["day"])).days
    log(
        "detect_competitor_change",
        {"snapshots": html, "stored_event": event, "days_before_snapshot": lag},
    )
    diagnosis = saas.diagnose(
        state, "mrr", 28, log, sample=sample, billing_totals=billing
    )
    first = diagnosis["cohorts"][0]
    loss = diagnosis["before"] - diagnosis["after"]
    stats = {
        "decline_pct": round(100 * loss / diagnosis["before"], 2),
        "loss": loss,
        "cohort_decline_pct": round(-100 * first["change"] / first["before"], 2),
        "loss_share_pct": round(-100 * first["change"] / loss, 2),
        "lag_days": lag,
    }
    facts = {
        "pricing": f"Rival X cut its price from ₹{price['before']['amount']:,.0f} to ₹{rival:,} on Dec 10, {lag} days before the snapshot.",
        "billing": f"The payment failure rate stayed at {diagnosis['billing']['current_rate']:.1%}."
        if simple
        else f"The failure rate rose from {diagnosis['billing']['previous_rate']:.1%} to {diagnosis['billing']['current_rate']:.1%}. Additional billing losses explain at most ₹{diagnosis['billing']['additional_loss']:,} of the decline.",
    }
    if simple:
        after = sum(
            c["shops"] for c in inputs["cancellations"] if c["day"] > event["day"]
        )
        facts["timing"] = (
            f"{after} of {inputs['lost']} shops left after the rival cut its price."
        )
        cases = winback(
            inputs["shops"],
            inputs["lost"],
            inputs["price"],
            rival,
            inputs["returning"],
            inputs["offer"],
        )
        formula = "Keep current shops at the original price and add returning shops at the offer price. Matching reprices all retained shops."
    else:
        facts["cohort"] = (
            f"{first['tier']} accounts for {stats['loss_share_pct']:g}% of the monthly revenue loss."
        )
        cases = contracts(int(diagnosis["after"]), rival, inputs)
        formula = "Each month = unaffected MRR + locked monthly revenue + remaining at-risk accounts × fee × (1 − churn) ^ (month − 1). Churn follows billing. Round totals only. Upfront billings are included once."
    log(
        "compare_decisions",
        {"calculation": formula, "statistics": stats, "strategies": cases},
    )
    best = max(cases, key=lambda k: cases[k]["revenue"])
    facts["offers"] = (
        f"Under the supplied assumptions, {best} has the highest revenue at INR {cases[best]['revenue']:,}."
    )
    facts["limits"] = (
        "The timing suggests a possible reason. Ask the customers who left before changing prices."
    )
    response = {
        "case": request.case,
        "synthetic": True,
        "inputs": inputs,
        "diagnosis": diagnosis,
        "stats": stats,
        "event": event,
        "strategies": cases,
        "best": best,
        "facts": facts,
    }
    if request.question:
        plan = (
            analyst.attempt(analyst.plan, request.question) if request.use_llm else None
        )
        log("select_demo_evidence", {"question": request.question, "plan": plan})
        if plan and plan["tool"] in ("simulate", "stress"):
            facts = {"offers": facts["offers"], **facts}
        response["brief"] = analyst.brief(
            request.question, facts, log, request.use_llm, "interviews"
        )
    return {"answer": response, "trace": trace}
