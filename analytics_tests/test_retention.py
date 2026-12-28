import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from intellim import (
    activity,
    analyst,
    investigation,
    market,
    public_web,
    research,
    retention,
    retention_csv,
    saas,
)
from intellim.saas_api import router
from intellim.state_manager import StateManager


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(public_web, "read_page", lambda *args: pytest.fail("page read"))
    state = StateManager(tmp_path / "test.db")
    state.set_state("saas_product", '{"company":"Roadtrip","product":"Trip planning"}')
    record = {
        "status": "ready",
        "competitors": [
            {
                "name": "Booking Jet",
                "homepage": "https://jet.com/",
                "domain": "jet.com",
                "pricing": "https://jet.com/pricing",
                "reason": "Offers group planning.",
            },
            {
                "name": "Rider",
                "homepage": "https://rider.com/",
                "domain": "rider.com",
                "reason": "Provides automatic reservation reminders.",
            },
        ],
    }
    state.set_state(market.key(market.context(state)), json.dumps(record))
    state.set_state(
        activity.cache_key(state),
        json.dumps(
            {
                "entries": {
                    "rider.com": {
                        "items": [
                            {
                                "title": "Calendar integrations arrive",
                                "published": "2026-11-30",
                                "url": "https://news.google.com/rss/articles/abcde",
                            }
                        ]
                    }
                }
            }
        ),
    )
    with state._conn() as db:
        payload = json.dumps(
            {
                "Team": {
                    "amount": 12,
                    "terms": "/seat/mo",
                    "symbol": "$",
                    "billing": "Billed annually",
                }
            }
        )
        db.execute(
            "INSERT INTO radar_pages VALUES(?,?,?,?)",
            ("https://jet.com/pricing", "2026-12-02", "1", payload),
        )
    return state


def test_one_story_changes_on_feedback_and_product(state):
    app = FastAPI()
    app.include_router(router(state))
    with TestClient(app) as client:

        def report(**args):
            response = client.post("/api/analysis/retention", json=args)
            assert response.is_success
            return response.json()

        assert not report()["counts"]
        demo = report(mode="simulate")
        assert demo["simulated"]
        assert report(mode="simulate", seed=4)["reviews"] != demo["reviews"]

        def history(a, b):
            raw = f"date,customers\n2026-01-31,{a}\n2026-02-28,{b}\n"
            assert client.post(
                "/api/analysis/retention/import",
                files={"customers": ("history.csv", raw)},
            ).is_success

        history(25, 20)
        price = report(
            mode="paste",
            reviews="Too expensive for our team.\nPrice is too high.\nI love it.",
        )
        assert price["topic"] == "pricing" and "20.0%" in price["customer_text"]
        assert (
            "$12 per seat per month (billed annually)"
            in price["rivals"][0]["prices"][0]["text"]
        )
        history(18, 21)
        sync = report(
            mode="paste",
            reviews="We switched to Rider because we need calendar integrations.\nThe sync never works.",
        )
        assert sync["topic"] == "integrations" and sync["rivals"][0]["name"] == "Rider"
        assert "no net decline" in sync["customer_text"]
        assert sync["recommendation"] != price["recommendation"]
        assert not sync["rivals"][0]["prices"]
        assert not report()["reviews"]
        state.set_state("saas_product", '{"company":"Other"}')
        assert report()["rivals"] == []


def test_ledger_real_reviews_no_synthetic_contamination(state):
    investigation.import_csv(
        state,
        b"day,customer_id,segment,mrr\n2025-01-31,a,Pro,25\n2025-01-31,b,Pro,25\n2025-02-28,b,Pro,25\n2025-02-28,c,Pro,25\n",
        "USD",
    )
    q = retention.Request()
    empty = retention.build(state, q)
    assert not empty["reviews"] and not empty["simulated"]
    assert empty["counts"]["joined"] == empty["counts"]["lost"] == 1
    for day, body in [
        ("2025-02-02", "The export crashes."),
        ("2025-04-05", "Too expensive."),
    ]:
        investigation.add_review(
            state, investigation.Review(day=day, source="ledger", stars=1, body=body)
        )
    saved = retention.build(state, q)
    assert saved["topic"] == "reliability" and len(saved["reviews"]) == 1
    with pytest.raises(ValueError):
        retention.build(state, retention.Request(before=25))


def test_ledger_scoped_even_when_two_companies_import_identical_data(state):
    raw = b"day,customer_id,segment,mrr\n2026-01-31,a,Pro,10\n2026-02-28,a,Pro,0\n"
    investigation.import_csv(state, raw, "USD")
    investigation.add_review(state, investigation.Review(
        source="ledger", day="2026-02-07", stars=1, body="Roadtrip is too expensive."
    ))
    original = state.get_state("saas_product")
    state.set_state("saas_product", '{"company":"Other"}')
    assert not retention.build(state, retention.Request())["counts"]
    with pytest.raises(ValueError, match="ledger"):
        investigation.snapshots(state, "ledger")
    investigation.import_csv(state, raw, "USD")
    assert not retention.build(state, retention.Request())["reviews"]
    state.set_state("saas_product", original)
    assert retention.build(state, retention.Request())["quotes"] == ["Roadtrip is too expensive."]


def test_future_competitor_post_cannot_drive_history(state):
    state.set_state(retention_csv.key(state), json.dumps({
        "history": retention_csv.customers(b"month,customers\n2026-02,10\n2026-03,9\n2026-11,8")
    }))
    def report(day):
        return retention.build(state, retention.Request(
            mode="paste", end=day, reviews="We need calendar integrations.\nOur tools never sync."
        ))
    march = report("2026-03-31")
    assert all(not rival["post"] and not rival["related"] for rival in march["rivals"])
    assert "Rider" not in march["takeaway"]
    november = report("2026-11-30")
    assert november["rivals"][0]["post"]["published"] == "2026-11-30"
    assert "Rider" in november["takeaway"]


def test_cannot_relabel_existing_daily_metrics(state):
    saas.set_profile(state, saas.Profile(
        company="Alpha", currency="USD", tiers={"Pro": 10}, margin=0.8,
        cac=2, cash=5000, monthly_opex=200, monthly_ads=30, monthly_churn=0.02,
    ))
    assert saas.ingest(state, [{"day": "2026-01-31", "tier": "Pro", "active": 18}])["accepted"]
    with pytest.raises(ValueError, match="separate workspace"):
        saas.set_profile(state, saas.profile(state).model_copy(update={"company": "Beta"}))
    assert saas.profile(state).company == "Alpha"


def test_no_assumed_cause_and_label_import(state):
    tie = retention.build(
        state,
        retention.Request(
            mode="paste", reviews="Support never replied.\nToo expensive."
        ),
    )
    assert tie["topic"] is None and "tied" in tie["summary"]
    positive = retention.build(
        state,
        retention.Request(
            mode="paste", reviews="Excellent support. The price is fair."
        ),
    )
    assert not positive["topics"]
    imported = retention.build(
        state,
        retention.Request(),
        [{"month": "2025-10", "sentiment": "negative", "topic": "support"}],
    )
    assert (
        imported["topic"] == "support"
        and not imported["simulated"]
        and not imported["quotes"]
    )


def test_gemini_suggests_only_a_test_and_never_gets_reviews(state, monkeypatch):
    monkeypatch.setattr(analyst, "provider", lambda: "gemini")
    monkeypatch.setattr(analyst, "configured", lambda: True)

    def propose(system, prompt, *args):
        assert json.loads(prompt)["issue"] == "pricing"
        assert "secret" not in prompt and "4300" not in prompt
        return {
            "change": change,
            "measure": "Compare renewals against the existing group.",
        }

    monkeypatch.setattr(analyst, "gemini_json", propose)
    state.set_state(
        retention_csv.key(state),
        json.dumps(
            {
                "history": retention_csv.customers(
                    b"date,customers\n2026-01,4300\n2026-02,4100"
                )
            }
        ),
    )
    request = retention.Request(
        mode="paste",
        reviews="Too expensive for secret project.",
        tailor=True,
    )
    change = "Test a weekend pass for infrequent travelers."
    result = retention.build(state, request)
    assert result["tailored"] and change in result["recommendation"]
    change = "Charge all travelers $12 each month."
    result = retention.build(state, request)
    assert (
        not result["tailored"]
        and result["recommendation"] == retention.TESTS["pricing"]
    )


def test_daily_only_complete_counts(state):
    saas.set_profile(
        state,
        saas.Profile(
            company="Other",
            currency="INR",
            tiers={"Pro": 40, "Basic": 20},
            margin=0.8,
            cac=1,
            cash=1,
            monthly_opex=1,
            monthly_ads=1,
            monthly_churn=0.1,
        ),
    )
    saas.ingest(
        state,
        [
            {"day": day, "active": n, "tier": tier}
            for tier in ("Pro", "Basic")
            for day, n in [("2025-01-01", 25), ("2025-02-01", 20)]
        ]
        + [{"day": "2025-02-02", "active": 25, "tier": "Pro"}],
    )
    result = retention.build(state, retention.Request())
    assert result["counts"]["after"] == 40 and result["counts"]["before"] == 50
    assert "stopped paying" not in result["customer_text"]


def test_price_lead_requires_search_metadata_and_first_party_host(state, monkeypatch):
    monkeypatch.setattr(research, "enabled", lambda: True)
    data = {
        "domain": "rider.com",
        "kind": "pricing",
        "quote": "Basic costs $11 per seat per month",
        "summary": "Basic plan costs $11 monthly",
        "url": "https://rider.com/pricing",
    }
    q = retention.Request(
        mode="paste", reviews="Private text. Too expensive.", search_prices=True
    )

    def lookup(instructions, prompt, *args, **kw):
        assert json.loads(prompt) == ["rider.com"] and kw["search"]
        return [data], grounded

    monkeypatch.setattr(analyst, "gemini_json", lookup)

    def rival():
        return next(
            r for r in retention.build(state, q)["rivals"] if r["name"] == "Rider"
        )

    grounded = False
    assert "lead" not in rival()
    grounded = True
    assert rival()["lead"]["text"] == data["quote"] and not rival()["prices"]
    data["url"] = "https://elsewhere.com/pricing"
    assert "lead" not in rival()
