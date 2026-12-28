"""Only isolated databases, saved HTML and normalized billing records. No live keys."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from intellim.competitor_radar import Watch, observe
from intellim.connectors import bridge
from intellim.saas_api import router
from intellim.state_manager import StateManager
from scripts import sync

PROFILE = dict(
    currency="USD",
    tiers={"Pro": 20, "Basic": 10},
    margin=0.82,
    cac=40,
    cash=25000,
    monthly_opex=2000,
    monthly_ads=300,
    monthly_churn=0.03,
)
TODAY = datetime.now(timezone.utc).date()
WATCH = Watch(
    name="Example",
    kind="pricing",
    url="https://example.com/pricing",
    tiers=["Professional"],
    cohort_map={"Professional": "Pro"},
)


def page(price):
    return f"<h3>Professional</h3><div>${price} per user/month</div>Billed yearly"


@pytest.fixture
def ctx(tmp_path):
    state = StateManager(tmp_path / "isolated.db")
    app = FastAPI()
    app.include_router(router(state))
    with TestClient(app) as client:
        assert client.put("/api/saas/profile", json=PROFILE).is_success
        yield client, state


def test_live_modules_replay_and_no_duplicate(ctx):
    c, state = ctx
    assert observe(state, WATCH, page(100))["status"] == "baseline"
    assert observe(state, WATCH, page(100))["changes"] == []
    (delta,) = observe(state, WATCH, page(80))["changes"]
    assert delta["delta_pct"] == -20
    assert delta["diff"]["sections"]["modified_sections"]
    assert "80" in delta["diff"]["added"]
    with pytest.raises(ValueError):
        observe(state, WATCH, "<h3>Professional</h3>Contact sales")
    assert observe(state, WATCH, page(80))["changes"] == []
    watch = Watch(name="Example", kind="changelog", url="https://example.com/changes")
    observed = observe(
        state, watch, '<article><h2><a href="/v2">Second release</a></h2></article>'
    )
    assert observed["observed"] == {"Second release": "https://example.com/v2"}
    start = TODAY - timedelta(days=7)
    rows = [
        dict(day=str(day), tier=tier, mrr=value, failures=0, trials=100, converted=paid)
        for day, tier, value, paid in [
            (start, "Pro", 1000, 20),
            (start, "Basic", 500, 10),
            (TODAY, "Pro", 800, 14),
            (TODAY, "Basic", 500, 10),
        ]
    ]
    assert c.post("/api/saas/metrics", json=rows).json()["accepted"] == 4
    answer = c.post("/api/saas/ask", json={"question": "Why did MRR drop?"}).json()[
        "answer"
    ]
    assert answer["candidate"]["event_type"] == "price_cut"
    assert answer["billing"]["status"] == "no increase"
    assert answer["cohorts"][0]["share_of_gross_loss"] == 1
    answer = c.post(
        "/api/saas/ask", json={"question": "Why did trial conversion drop?"}
    ).json()["answer"]
    assert answer["after"] == 0.12 and answer["before"] == 0.15


def test_partial_csv_late_data(ctx):
    c, state = ctx
    rows = "day,tier,mrr\n2026-02-03,Pro,50\ninvalid,Pro,1\n2026-02-03,Basic,-1\n"
    response = c.post("/api/saas/csv", files={"file": ("rows.csv", rows)}).json()
    assert response["accepted"] == 1 and len(response["errors"]) == 2
    c.post("/api/saas/metrics", json=[dict(day="2026-02-03", tier="Pro", seats=2)])
    assert c.get("/api/saas").json()["rows"][0]["mrr"] == 50
    assert c.post("/api/saas/simulate", json={}).status_code == 422
    assert (
        c.put("/api/saas/profile", json=dict(PROFILE, currency="INR")).status_code
        == 422
    )


def test_stripe_without_credentials(ctx, monkeypatch):
    c, state = ctx

    def subscription(tier, interval, amount, status="active"):
        return dict(
            currency="usd",
            status=status,
            items=[
                dict(
                    productName=tier,
                    planName=tier,
                    unitAmountCents=amount,
                    quantity=2,
                    interval=interval,
                    intervalCount=1,
                )
            ],
        )

    result = bridge(
        "replay",
        subscriptions=[
            subscription("Pro", "year", 24000),
            subscription("Basic", "month", 1000),
            subscription("Free", "month", 500, "trialing"),
        ],
    )
    assert result["total_mrr"] == 60 and len(result["rows"]) == 2
    monkeypatch.setattr(sync, "bridge", lambda action: result)
    assert sync.stripe_snapshot(state)["accepted"] == 2
    result["rows"].pop()
    with pytest.raises(ValueError):
        sync.stripe_snapshot(state)


def test_churn_and_retention(ctx):
    c, _ = ctx
    data = dict(
        as_of="2026-01-31",
        accounts=[dict(customer_id="A", signup_date="2025-01-01")],
        payments=[
            dict(
                customer_id="A",
                payment_date="2026-01-20",
                amount=20,
                payment_status="failed",
            )
        ],
    )
    assert (
        c.post("/api/saas/payments", json=data).json()["summary"]["failures_90d"] == 1
    )
    rows = [
        dict(
            customer_id="A",
            month="2026-01-01",
            active_mrr=20,
            expansion_mrr=0,
            contraction_mrr=0,
            active_flag=1,
            churn_flag=0,
        )
    ]
    rows.append(dict(rows[0], month="2026-02-01", active_mrr=22, expansion_mrr=2))
    assert c.post("/api/saas/retention", json=rows).json()[-1]["nrr"] == 1.1


def test_forecast_stress_retrain_and_rollback(ctx):
    c, state = ctx
    start = TODAY - timedelta(days=430)
    rows = [
        dict(
            day=str(start + timedelta(days=i)),
            tier=t,
            mrr=500 + i + i % 7,
            active=40,
            usage=i * 2,
        )
        for i in range(430)
        for t in PROFILE["tiers"]
    ]
    assert c.post("/api/saas/metrics", json=rows).json()["accepted"] == 860
    result = c.post(
        "/api/saas/ask", json={"question": "Double ad spend if churn hits 6%?"}
    )
    assert result.status_code == 200, result.text[:500]
    answer = result.json()["answer"]
    cases = answer["scenarios"]
    assert answer["assumptions"]["churn"] == 0.06
    assert cases["stress"]["p10"]["revenue"] < cases["baseline"]["p10"]["revenue"]
    assert cases["match"]["p50"]["margin"] < cases["baseline"]["p50"]["margin"]
    assert len(cases["annual"]["p50"]["path"]) == 12
    for i in range(12):
        values = [
            cases["baseline"][q]["path"][i]["net_mrr"] for q in ("p10", "p50", "p90")
        ]
        assert sorted(values) == values
    repeat = c.post("/api/saas/simulate", json={}).json()["answer"]["scenarios"]
    assert repeat["baseline"] == cases["baseline"]
    first = state.get_state("saas_active")
    more = [dict(day=str(TODAY), tier=t, mrr=950, active=40) for t in PROFILE["tiers"]]
    c.post("/api/saas/metrics", json=more)
    question = {"question": "Match their discount or offer 15% annual for 90 days?"}
    assert c.post("/api/saas/ask", json=question).status_code == 422
    observe(state, WATCH, page(100))
    observe(state, WATCH, page(75))
    matched = c.post("/api/saas/ask", json=question).json()["answer"]
    assert matched["assumptions"]["discount"] == 0.25
    assert matched["assumptions"]["months"] == 3
    assert matched["assumptions"]["annual_discount"] == 0.15
    assert c.post("/api/saas/models/train").json()["active"] != first
    assert c.post("/api/saas/models/rollback").json()["active"] == first
    c.post(
        "/api/saas/events",
        json=dict(
            day=str(TODAY), kind="outage", source="status", description="Offline"
        ),
    )
    assert c.post("/api/saas/models/train").status_code == 422
    assert c.post("/api/saas/simulate", json={"months": 1}).is_success
    assert c.get("/api/saas").json()["drift"]["suppress_retrain"]
