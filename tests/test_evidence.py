import json

import httpx
from fastapi.testclient import TestClient

from app import accounts, analysis_tools, assistant_analysis, radar
from app.gemini import GeminiInterpreter, get_interpreter
from app.main import app


def register(client, company="Power SI", monthly_cents=5000):
    return client.post("/api/register", json={
        "email": "test@example.org", "password": "test-only-passphrase", "company": company,
        "product": "Reporting", "audience": "Agencies", "monthly_cents": monthly_cents,
    })


def test_workspace_answers_and_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "DB", tmp_path / "workspace.sqlite3")
    monkeypatch.setattr(radar, "DATABASE", tmp_path / "prices.sqlite3")
    plans = {
        "Why did revenue fall in December?": {"calls": [
            {"name": "revenue_summary", "start_month": "2026-12", "end_month": "2026-12", "include_anomalies": True},
            {"name": "review_summary", "start_month": "2026-12", "end_month": "2026-12"},
        ]},
        "What if we grew MRR by ten percent?": {"calls": [
            {"name": "mrr_percent_scenario", "change_basis_points": 1000},
        ]},
        "What are people unhappy about?": {"calls": [
            {"name": "review_summary"},
        ]},
        "Compare our plan with competitor prices": {"calls": [
            {"name": "competitor_benchmark"},
        ]},
        "What does UnknownCo charge?": {"calls": [
            {"name": "competitor_benchmark", "competitors": ["UnknownCo"]},
        ]},
    }

    class Model:
        model = "test-lite"

        def __init__(self):
            self.attempts = []

        def structured(self, instruction, question, schema, **_kwargs):
            if schema is assistant_analysis.ToolPlan:
                key = json.loads(question)["question"] if question.startswith("{") else question
                return schema(**plans[key])
            return schema(answer=" ".join(json.loads(question)["verified_facts"]))

    with TestClient(app) as client:
        assert client.post("/api/analyze", json={"question": "Revenue?"}).status_code == 401
        assert register(client).status_code == 200
        revenue = {"name": "mrr.csv", "csv": "month,mrr_usd\n2026-11,5000\n2026-12,4500\n"}
        reviews = {"name": "reviews.csv", "csv": "date,stars,body\n2026-12-04,2,exports are slow\n"}
        assert client.post("/api/evidence/revenue", json=revenue).status_code == 200
        assert client.post("/api/evidence/reviews", json=reviews).status_code == 200
        assert client.post("/api/evidence/revenue", json={
            **revenue, "csv": revenue["csv"] + "2026-12,2000\n",
        }).status_code == 422
        app.dependency_overrides[get_interpreter] = Model
        try:
            history, scenario, review, prices, unknown = [
                client.post("/api/analyze", json={"question": q}).json() for q in plans
            ]
        finally:
            del app.dependency_overrides[get_interpreter]
        assert "$500" in history["answer"]
        assert any("do not prove causation" in a for a in history["assumptions"])
        assert set(history["charts"]) == {"mrr_history", "review_sentiment", "review_topics"}
        assert "$4,950" in scenario["answer"]
        assert "1 of 1" in review["answer"]
        assert len(prices["competitors"]) == 4
        assert unknown["competitors"] == []
        assert "No tracked competitors matched" in unknown["answer"]

        transport = httpx.MockTransport(lambda request: httpx.Response(429))
        with httpx.Client(transport=transport) as provider:
            app.dependency_overrides[get_interpreter] = lambda: GeminiInterpreter(provider, "placeholder")
            try:
                fallback = client.post("/api/analyze", json={"question": "What if MRR grows 10%?"}).json()
            finally:
                del app.dependency_overrides[get_interpreter]
        assert "$4,950" in fallback["answer"]
        assert any(t["status"] == "HTTP 429" for t in fallback["trace"])


def test_targeted_cohort_discount_price_raise_forecast_and_usage_equiv(tmp_path, monkeypatch):
    """Covers diverse questions via general composable tools without LLM."""
    # Keep live registration results from crowding the seeded usage plan out of the comparison.
    monkeypatch.setattr(accounts, "discover", lambda *_: {"added": 0, "status": "Offline fixture"})
    monkeypatch.setattr(accounts, "DB", tmp_path / "workspace.sqlite3")
    monkeypatch.setattr(radar, "DATABASE", tmp_path / "prices.sqlite3")
    monkeypatch.setattr(analysis_tools, "refresh_discovered", lambda entries, interpreter=None: {"updated": 0, "failed": [], "models": {}})

    with TestClient(app) as client:
        assert register(client, company="Marketing Pro", monthly_cents=4000).status_code == 200
        profile = client.get("/api/session").json()["profile"]
        with accounts.database() as db:
            accounts.save_competitors(db, profile["id"], [
                {"name": "RevCat", "source": "revcat.example", "url": "https://revcat.example"},
            ])
        from app import pricing_fetch
        pricing_fetch.save_observation("revcat.example", {
            "pricing_model": "usage_based", "plan": "1% of MTR (free <= $2,500)", "cents": None,
            "summary": "Usage-based: 1% of MTR (free <= $2,500).", "evidence": "1% of MTR",
            "url": "https://revcat.example/pricing", "verification": "verified official page",
            "source_kind": "official pricing page", "content_hash": "hash1",
        }, radar.DATABASE)
        revenue = {"name": "mrr.csv", "csv": (
            "month,mrr_usd\n2026-07,20000\n2026-08,24000\n2026-09,28000\n"
            "2026-10,32000\n2026-11,43680\n2026-12,38640\n"
        )}
        reviews = {"name": "reviews.csv", "csv": (
            "date,stars,body\n2026-12-01,1,exports crash\n2026-12-02,1,app is slow\n"
            "2026-12-03,2,error on report\n2026-12-04,2,too expensive\n"
        )}
        assert client.post("/api/evidence/revenue", json=revenue).status_code == 200
        assert client.post("/api/evidence/reviews", json=reviews).status_code == 200

        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        with httpx.Client() as provider:
            app.dependency_overrides[get_interpreter] = lambda: GeminiInterpreter(provider, "")
            try:
                disc = client.post("/api/analyze", json={
                    "question": "can i provide a 10% off for the 10 users giving negative reviews, how would i affect my overall revenue (monthly billing)",
                }).json()
                hike = client.post("/api/analyze", json={"question": "What if we raise prices by 20%?"}).json()
                fc = client.post("/api/analyze", json={"question": "Forecast MRR for the next 3 months."}).json()
                comp = client.post("/api/analyze", json={"question": "Compare our plan with competitor prices"}).json()
                churn = client.post("/api/analyze", json={"question": "What if we lose 5 customers?"}).json()
            finally:
                del app.dependency_overrides[get_interpreter]

        # 10 users * $40 = $400 at risk; 10% off = $40/mo -> $38,600 MRR; break-even 1 user.
        assert "$40/month" in disc["answer"]
        assert "$38,600" in disc["answer"]
        assert "$38,240" in disc["answer"]
        assert "reliability" in disc["answer"]
        assert disc["assumptions"]

        # 20% price hike from $40 -> $48 with break-even churn tolerance.
        assert "$48/month" in hike["answer"]
        assert "Break-even" in hike["answer"]

        # 3-month baseline linear forecast with P10/P50/P90 and XGBoost readiness note.
        assert "P50" in fc["answer"] and "2027-03" in fc["answer"]
        assert "mrr_forecast" in fc["charts"]

        # Usage-based competitor translated into dollar equivalent at $38,640 MRR -> $386.40/mo.
        assert "$386.40" in comp["answer"]
        assert "competitor_prices" in comp["charts"]

        # Direct churn impact.
        assert "$200/month" in churn["answer"] and "$38,440" in churn["answer"]


def test_discovered_competitor_without_price_is_explained(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "DB", tmp_path / "workspace.sqlite3")
    monkeypatch.setattr(analysis_tools, "refresh_discovered", lambda entries, interpreter=None: {"updated": 0, "failed": [], "models": {}})
    entry = {"name": "Example", "source": "example.org", "url": "https://example.org",
             "scope": "Subscription analytics", "citation": "https://example.org/about"}
    monkeypatch.setattr(assistant_analysis, "tracked", lambda profile: [entry])

    class Model:
        model = "test"
        attempts = []

        def structured(self, instruction, question, schema, **_kwargs):
            if schema is assistant_analysis.ToolPlan:
                return schema(calls=[{"name": "competitor_benchmark"}])
            return schema(answer="Example is tracked, but no public pricing could be fetched automatically.")

    with TestClient(app) as client:
        register(client)
        app.dependency_overrides[get_interpreter] = Model
        try:
            result = client.post("/api/analyze", json={"question": "Compare competitor prices"}).json()
        finally:
            del app.dependency_overrides[get_interpreter]
    assert result["competitors"] == [entry]
    assert "no public pricing" in result["answer"]
    assert any(t["tool"] == "Competitor directory" for t in result["trace"])


def test_reported_prices_and_pricing_scenarios(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "DB", tmp_path / "workspace.sqlite3")
    monkeypatch.setattr(radar, "DATABASE", tmp_path / "prices.sqlite3")

    class Model:
        model = "test"
        attempts = []

        def structured(self, instruction, question, schema, **_kwargs):
            if schema is assistant_analysis.Answer:
                return schema(answer=" ".join(json.loads(question)["verified_facts"]))
            return schema(calls=[
                {"name": "cohort_adjustment", "match_competitor": "Example"},
                {"name": "cohort_adjustment", "discount_percent": 20, "billing": "annual", "adoption_percent": 25},
            ])

    with TestClient(app) as client:
        register(client)
        profile = client.get("/api/session").json()["profile"]
        with accounts.database() as db:
            accounts.save_competitors(db, profile["id"], [{
                "name": "Example", "source": "example.org", "url": "https://example.org",
            }])
        price = {"source": "example.org", "plan": "Pro", "monthly_cents": 4000,
                 "url": "https://example.org/pricing"}
        assert client.post("/api/competitors/price", json={**price, "url": "https://other.org"}).status_code == 422
        assert client.post("/api/competitors/price", json=price).json()["verification"] == "user reported"
        client.post("/api/evidence/revenue", json={
            "name": "mrr.csv", "csv": "month,mrr_usd\n2026-11,5000\n2026-12,4500\n",
        })
        app.dependency_overrides[get_interpreter] = Model
        try:
            result = client.post("/api/analyze", json={"question": "Compare Example and 20% off annual for 25%"}).json()
        finally:
            del app.dependency_overrides[get_interpreter]
        assert "$3,600" in result["answer"]
        assert "$4,275" in result["answer"]
        assert "$14,175" in result["answer"]
        assert "scenario_cash" in result["charts"]


def test_yearless_month_and_grounded_numbers():
    records = {"revenue": {"rows": [{"month": "2026-12"}]}}
    assert assistant_analysis.resolve_month("Why December?", "2025-12", "2025-12", records) == ("2026-12", "2026-12")
    assert assistant_analysis.grounded_numbers("MRR fell to $4,500.", ["MRR was $4,500."])
    assert not assistant_analysis.grounded_numbers("MRR was $9,000.", ["MRR was $4,500."])


def test_competitor_discount_advice_never_invents_blanket_cut(tmp_path, monkeypatch):
    """Asking for target discount advice produces positioning stats + targeted options, never a blanket cut."""
    monkeypatch.setattr(accounts, "DB", tmp_path / "workspace.sqlite3")
    monkeypatch.setattr(radar, "DATABASE", tmp_path / "prices.sqlite3")
    monkeypatch.setattr(analysis_tools, "refresh_discovered", lambda entries, interpreter=None: {"updated": 0, "failed": [], "models": {}})

    class HallucinatingPlanner:
        model = "test"
        attempts = []

        def structured(self, instruction, question, schema, **_kwargs):
            if schema is assistant_analysis.ToolPlan:
                # Even if an LLM erroneously emits cohort_adjustment(discount_percent=10), guard converts it.
                return schema(calls=[{"name": "cohort_adjustment", "discount_percent": 10}])
            return schema(answer="\n".join("- " + f for f in json.loads(question)["verified_facts"]))

    with TestClient(app) as client:
        assert register(client, company="Power SI", monthly_cents=5000).status_code == 200
        assert client.post("/api/evidence/revenue", json={
            "name": "mrr.csv", "csv": "month,mrr_usd\n2026-11,43680\n2026-12,38640\n",
        }).status_code == 200
        assert client.post("/api/evidence/reviews", json={
            "name": "reviews.csv",
            "csv": "date,stars,body\n2026-12-01,1,exports crash\n2026-12-02,1,app is slow\n2026-12-03,2,too expensive\n",
        }).status_code == 200
        app.dependency_overrides[get_interpreter] = HallucinatingPlanner
        try:
            res = client.post("/api/analyze", json={
                "question": "analyse my competitors and give me some target discount that i can employ",
            }).json()
        finally:
            del app.dependency_overrides[get_interpreter]

    assert "A blanket 10% monthly discount" not in res["answer"]
    assert "Paid fixed-price range" in res["answer"]
    assert "Price-match Baremetrics" in res["answer"]
    assert "Targeted 10% retention save" in res["answer"]
    assert "Annual prepay incentive" in res["answer"]
    assert "reliability" in res["answer"]
    assert "discount_options" in res["charts"]
    assert any(s["title"] == "Targeted discount options" for s in res["sections"])


def test_psychology_and_service_quality_questions_answer_directly(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "DB", tmp_path / "workspace.sqlite3")
    monkeypatch.setattr(radar, "DATABASE", tmp_path / "prices.sqlite3")
    monkeypatch.setattr(analysis_tools, "refresh_discovered", lambda entries, interpreter=None: {"updated": 0, "failed": [], "models": {}})
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY_2", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY_3", raising=False)

    with TestClient(app) as client:
        assert register(client, company="Power SI", monthly_cents=5000).status_code == 200
        assert client.post("/api/evidence/revenue", json={
            "name": "mrr.csv", "csv": "month,mrr_usd\n2026-11,43680\n2026-12,38640\n",
        }).status_code == 200
        assert client.post("/api/evidence/reviews", json={
            "name": "reviews.csv",
            "csv": "date,stars,body\n2026-12-01,1,exports crash\n2026-12-02,1,app is slow\n2026-12-03,2,too expensive\n",
        }).status_code == 200
        with httpx.Client() as provider:
            app.dependency_overrides[get_interpreter] = lambda: GeminiInterpreter(provider, "")
            try:
                res = client.post("/api/analyze", json={
                    "question": "my customers are churning, identify the most probable psychological factors, and are my competitors offering better services than me?",
                }).json()
            finally:
                del app.dependency_overrides[get_interpreter]

    titles = [s["title"] for s in res["sections"]]
    assert "Probable churn psychology (hypotheses)" in titles
    assert "Service quality check" in titles
    assert "Broken trust" in res["answer"]
    assert "Cannot verify whether competitors offer better services" in res["answer"]
