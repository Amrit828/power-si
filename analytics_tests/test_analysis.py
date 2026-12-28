import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from intellim import analyst, investigation, offers, saas
from intellim.saas_api import router
from intellim.state_manager import StateManager

BASE = {
    "currency": "USD",
    "customers": 90,
    "price": 50,
    "at_risk": 20,
    "rival": 40,
    "hold": 10,
    "match": 18,
    "annual": 8,
    "monthly": 8,
    "discount": 15,
}


@pytest.fixture
def desk(tmp_path):
    state = StateManager(tmp_path / "case.db")
    app = FastAPI()
    app.include_router(router(state))
    with TestClient(app) as client:
        yield client, state


def test_example_reconciles_and_extra_does_not_change_history(desk):
    c, state = desk
    path = "/api/analysis/diagnose"
    original = c.post(path, json={"source": "example"}).json()
    assert original["defaults"] == {k: v for k, v in BASE.items() if k != "currency"}
    assert original["bridge"]["canceled"] == -50000
    assert original["prior"] == {"active": 100, "mrr": 500000}
    assert original["now"] == {"active": 90, "mrr": 450000}
    assert original["groups"][0]["lost"] == 8
    assert original["focus"] == "reliability"
    assert [w["negative_pct"] for w in original["reviews"]] == [25, 75]
    changed = c.post(path, json={"source": "example", "extra": 5}).json()
    assert changed["stress"]["ending_mrr"] == 425000
    assert changed["history"] == original["history"]
    assert c.post(path, json={"source": "example", "extra": 21}).status_code == 422
    assert c.post(
        "/api/analysis/reviews",
        json={
            "source": "example",
            "day": "2026-12-08",
            "stars": 1,
            "body": "Too expensive",
        },
    ).is_success
    again = c.post(path, json={"source": "example"}).json()
    assert again["reviews"][-1]["negative_pct"] == 80
    assert again["focus"] == "mixed"
    assert not saas.metrics(state) and not saas.events(state)


def test_power_si_math_and_thresholds(desk):
    c, _ = desk
    result = c.post("/api/analysis/compare", json=BASE).json()
    assert [(r["mrr"], r["cash"]) for r in result["options"]] == [
        (400000, 400000),
        (422000, 422000),
        (424000, 798000),
    ]
    assert result["annual_min"] == 8 and result["match_min"] == 19
    assert result["gap"] == 2000
    assert c.post("/api/analysis/compare", json=BASE | {"annual": 7}).json()[
        "mrr_leaders"
    ] == ["match_rival"]
    assert (
        c.post("/api/analysis/compare", json=BASE | {"monthly": 13}).status_code == 422
    )
    assert (
        c.post("/api/analysis/compare", json=BASE | {"at_risk": 100}).status_code == 422
    )
    assert (
        c.post("/api/analysis/compare", json=BASE | {"starting_mrr": 400}).status_code
        == 422
    )


@pytest.mark.parametrize(
    "rival,discount,price",
    [(0, 100, 50), (50, 0, 50), (2.07, 17, 2.09), (52.31, 18, 54.95), (0.01, 50, 0.01)],
)
def test_thresholds_equal_first_strict_win(rival, discount, price):
    current = BASE | {"rival": rival, "discount": discount, "price": price}
    result = offers.compare(offers.Offer(**current))
    for field, kind, maximum in [
        ("annual", "annual_offer", 12),
        ("match", "match_rival", 20),
    ]:
        brute = next(
            (
                i
                for i in range(maximum + 1)
                if offers.compare(offers.Offer(**(current | {field: i})))["mrr_leaders"]
                == [kind]
            ),
            None,
        )
        assert result[field + "_min"] == brute


def test_account_ledger_movements_and_invalid_import(desk):
    c, state = desk
    raw = """day,customer_id,segment,mrr,at_risk
2026-01-01,A,SMB,100,0
2026-01-01,B,SMB,200,0
2026-01-01,C,Solo,50,0
2026-02-01,B,SMB,220,0
2026-02-01,C,Solo,20,1
2026-02-01,D,Solo,40,0
"""

    def upload(text):
        return c.post(
            "/api/analysis/ledger?currency=INR", files={"file": ("example.csv", text)}
        )

    assert upload(raw).json() == {"rows": 6, "days": 2}
    assert upload(raw + "2026-02-01,B,SMB,220,0").status_code == 422
    data = c.post(
        "/api/analysis/diagnose", json={"source": "ledger", "extra": 1}
    ).json()
    assert data["bridge"] == {
        "expanded": 2000,
        "contracted": -3000,
        "canceled": -10000,
        "joined": 4000,
    }
    assert data["currency"] == "INR" and data["now"]["mrr"] == 28000
    assert data["stress"]["ending_mrr"] == 26000
    assert data["prior"]["mrr"] + sum(data["bridge"].values()) == data["now"]["mrr"]
    assert data["reviews"][1]["total"] == 0
    assert not saas.metrics(state)
    assert upload(c.get("/api/analysis/example.csv").text).json()["days"] == 12


def test_business_snapshots_missing_days_and_real_reviews(desk):
    c, state = desk
    profile = {
        "currency": "INR",
        "tiers": {"Solo": 500, "Team": 1500},
        "cac": 100,
        "margin": 0.7,
        "cash": 100000,
        "monthly_opex": 10000,
        "monthly_ads": 500,
        "monthly_churn": 0.04,
    }
    saas.set_profile(state, saas.Profile(**profile))
    saas.ingest(
        state,
        [
            {"day": day, "tier": tier, "active": n, "mrr": price * n, "failures": i}
            for i, day in enumerate(["2025-02-01", "2025-02-02", "2025-02-14"])
            for tier, price, n in [("Solo", 500, 4 - i), ("Team", 1500, 4)]
            if not (i == 1 and tier == "Team")
        ],
    )
    c.post(
        "/api/analysis/reviews",
        json={
            "day": "2025-02-11",
            "body": "Support was terrible",
            "stars": 1,
            "source": "business",
        },
    )
    data = investigation.investigate(
        state, investigation.Investigation(source="business", tier="Solo")
    )
    assert data["now"]["mrr"] == 700000 and data["billing"] == [0, 4]
    assert data["target_mrr"] == 100000 and data["defaults"]["customers"] == 2
    assert data["bridge"] is None and data["groups"][0]["lost"] is None
    assert data["reviews"][1]["topics"] == {"support": 1}
    assert data["focus"] == "billing"
    assert len(data["history"]) == 2
    assert (
        c.post(
            "/api/analysis/diagnose", json={"source": "business", "start": "2025-02-02"}
        ).status_code
        == 422
    )


def test_question_edits_validate_aggregates_and_reject_unrelated(desk, monkeypatch):
    c, _ = desk

    def ask(q):
        return c.post(
            "/api/analysis/interpret", json={"question": q, "assumptions": BASE}
        )

    assert (
        ask(
            "What if seven customers take the annual offer and we give them 20% off?"
        ).json()["comparison"]["options"][2]["mrr"]
        == 418000
    )
    assert ask(
        "Assume 16 customers stay if we match. Under the annual offer, 6 sign annually and 9 stay monthly. Use the usual discount."
    ).json()["changes"] == {"match": 16, "annual": 6, "monthly": 9}
    assert ask("Double next month's ad spend").status_code == 422
    assert ask("19 annual signups").status_code == 422

    def route(system, prompt, slots):
        assert "4500" not in prompt and "monthly_price" not in prompt
        return {"0": "annual"}

    monkeypatch.setattr(analyst, "choose", route)
    assert ask("If 5 people prepay?").json()["changes"] == {"annual": 5}


def test_mixed_ledger_preserves_other_accounts(desk):
    client, _ = desk
    csv = b"day,customer_id,segment,mrr,at_risk\n2025-01-01,A,Pro,17,0\n2025-02-01,A,Pro,17,1\n2025-02-01,B,Pro,17,1\n2025-02-01,C,Custom,19,1"
    assert client.post(
        "/api/analysis/ledger?currency=EUR", files={"file": ("data.csv", csv)}
    ).is_success
    report = client.post("/api/analysis/diagnose", json={"source": "ledger"}).json()
    assert report["defaults"]["at_risk"] == 2 and report["defaults"]["price"] == 17
    assert report["stress"]["limit"] == 3
    comparison = client.post(
        "/api/analysis/compare",
        json=report["defaults"] | {"currency": "EUR", "starting_mrr": 53},
    ).json()
    assert comparison["fixed"] == 1900
    assert all(row["mrr"] == 5300 for row in comparison["options"])


def test_benchmarks_exclude_failed_and_stale_competitors(desk):
    import json

    _, state = desk
    state.set_state("saas_product", json.dumps({"company": "Test"}))
    from intellim import market

    url = "https://rival.example.com/pricing"
    state.set_state(
        market.key(market.context(state)),
        json.dumps(
            {
                "status": "partial",
                "competitors": [
                    {"name": "Rival", "domain": "rival.example.com", "pricing": url}
                ],
            }
        ),
    )
    payload = json.dumps(
        {
            "Pro": {
                "amount": 42,
                "symbol": "€",
                "billing": "Billed annually",
                "terms": "per seat/month",
            }
        }
    )
    with state._conn() as db:
        for u in [url, "https://older.example.com/pricing"]:
            db.execute(
                "INSERT INTO radar_pages VALUES(?,?,?,?)",
                (u, "2026-12-16", "digest", payload),
            )
    (result,) = offers.benchmarks(state)
    assert (result["name"], result["amount"], result["currency"]) == (
        "Rival",
        42,
        "EUR",
    )
    state.set_state("radar_refresh", json.dumps([{"url": url, "status": "failed"}]))
    assert not offers.benchmarks(state)
