import json

import httpx
from fastapi.testclient import TestClient

from app import accounts
from app import evidence
from app.gemini import GeminiInterpreter, get_interpreter
from app.main import app


def test_imports_and_analysis_survive_rate_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "DB", tmp_path / "evidence.sqlite3")
    credentials = {"email": "import@example.org", "password": "test-only-passphrase",
                   "company": "Power SI", "product": "Reporting", "audience": "Agencies", "monthly_cents": 5000}
    revenue = {"name": "mrr.csv", "csv": "month,mrr_usd\n2026-11,5000\n2026-12,4500\n"}
    reviews = {"name": "review feed", "url": "https://example.org/reviews",
               "csv": "date,stars,body\n2026-12-04,2,exports are slow\n"}
    with TestClient(app) as client:
        assert client.post("/api/evidence/revenue", json=revenue).status_code == 401
        assert client.post("/api/register", json=credentials).status_code == 200
        assert client.post("/api/evidence/revenue", json=revenue).status_code == 200
        assert client.post("/api/evidence/reviews", json=reviews).status_code == 200
        assert client.post("/api/evidence/revenue",
                           json={**revenue, "csv": revenue["csv"] + "2026-12,2000\n"}).status_code == 422
        transport = httpx.MockTransport(lambda req: httpx.Response(429, text="provider detail"))
        with httpx.Client(transport=transport) as provider:
            app.dependency_overrides[get_interpreter] = lambda: GeminiInterpreter(provider, "placeholder", "test-model")
            try:
                data = client.post("/api/analyze", json={"mode": "historical", "question": "What did reviews say?"}).json()
            finally:
                del app.dependency_overrides[get_interpreter]
        assert data["comparison"]["delta_cents"] == -50000
        assert data["comparison"]["delta_percent"] == -10.0
        assert data["reviews"][0]["negative"] == 1
        assert data["selected_chart"] == "review_sentiment"
        assert data["sources"]["reviews"]["url"] == reviews["url"]
        assert {"tool": "gemini", "detail": "test-model", "status": "HTTP 429"} in data["trace"]
        assert "provider detail" not in str(data)
        assert client.post("/api/logout").status_code == 200
        assert client.get("/api/evidence").status_code == 401


def test_analyze_routes_natural_language_in_one_model_call(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "DB", tmp_path / "routing.sqlite3")
    questions = {
        "Why did MRR fall by 10%?": ("historical", None, "mrr_history"),
        "Where would recurring revenue land with a ten percent lift?": ("scenario", 1000, None),
        "How should I invest my savings?": ("clarify", None, None),
    }
    calls = []

    def respond(request):
        payload = json.loads(request.content)
        question = payload["contents"][0]["parts"][0]["text"]
        calls.append(question)
        intent, change, chart = questions[question]
        plan = {
            "intent": intent, "change_basis_points": change, "chart": chart,
            "clarification": "Would you like to analyze MRR or review trends?" if intent == "clarify" else None,
        }
        return httpx.Response(200, json={"candidates": [{
            "finishReason": "STOP", "content": {"parts": [{"text": json.dumps(plan)}]},
        }]})

    with TestClient(app) as client, httpx.Client(transport=httpx.MockTransport(respond)) as provider:
        credentials = {"email": "routing@example.org", "password": "test-only-passphrase",
                       "company": "Power SI", "product": "Reporting", "audience": "Agencies", "monthly_cents": 5000}
        assert client.post("/api/register", json=credentials).status_code == 200
        assert client.post("/api/evidence/revenue", json={
            "name": "mrr.csv", "csv": "month,mrr_usd\n2026-11,5000\n2026-12,4500\n",
        }).status_code == 200
        app.dependency_overrides[get_interpreter] = lambda: GeminiInterpreter(provider, "placeholder", "test-lite")
        try:
            historical, scenario, unclear = [
                client.post("/api/analyze", json={"question": question}).json() for question in questions
            ]
        finally:
            del app.dependency_overrides[get_interpreter]
    assert calls == list(questions)
    assert historical["comparison"]["delta_percent"] == -10.0
    assert scenario["scenario"]["projected_cents"] == 495000
    assert "Would you like" in unclear["error"]
    assert any(step["tool"] == "Question routing" and "scenario" in step["detail"] for step in scenario["trace"])


def test_public_pricing_question_works_without_workspace_csv(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "DB", tmp_path / "pricing.sqlite3")
    captured = {"name": "Baremetrics", "source": "baremetrics", "plan": "Launch", "cents": 4900,
                "url": "https://baremetrics.com/pricing", "observed_at": "2026-12-28", "previous": None}
    monkeypatch.setattr(evidence, "tracked", lambda profile: [captured])

    class PricingModel:
        model = "test-lite"
        attempts = []

        def structured(self, instruction, question, schema):
            return schema(intent="competitors", chart=None, change_basis_points=None, clarification=None)

    with TestClient(app) as client:
        assert client.post("/api/register", json={
            "email": "pricing@example.org", "password": "test-only-passphrase", "company": "Power SI",
            "product": "Reporting", "audience": "Agencies", "monthly_cents": 5000,
        }).status_code == 200
        app.dependency_overrides[get_interpreter] = PricingModel
        try:
            response = client.post("/api/analyze", json={"question": "What does Baremetrics charge?"})
        finally:
            del app.dependency_overrides[get_interpreter]
    assert response.status_code == 200
    report = response.json()
    assert report["competitors"] == [captured]
    assert report["charts"]["competitor_prices"]["points"][1]["value"] == 4900
    assert any(step["tool"] == "Official pricing page" for step in report["trace"])
