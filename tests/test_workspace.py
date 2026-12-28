import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import accounts, storefront
from app.diagnosis import Advice
from app.gemini import GeminiInterpreter
from app.main import app


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "DB", tmp_path / "test.sqlite3")
    monkeypatch.setattr(accounts, "refresh_discovered", lambda entries, interpreter=None: {"updated": 0, "failed": [], "models": {}})
    monkeypatch.setattr(accounts, "discover_via_web_search", lambda profile, interpreter, limit=4: [])
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(accounts, "directory", lambda: [
        {"name": "Example", "status": "Active", "website": "https://example.org",
         "one_liner": "SaaS subscription forecasting", "slug": "example"}
    ])
    with TestClient(app) as client:
        yield client


def test_signup_rescan_and_isolation(workspace):
    credentials = dict(email="one@example.org", password="long-demo-pass")
    data = dict(**credentials, company="Power SI", product="Subscription forecasting",
                audience="Founders", monthly_cents=3500)
    assert workspace.post("/api/register", json=data).json()["added"] == 4
    assert workspace.post("/api/register", json=data).status_code == 409
    assert workspace.get("/api/demo").json()["context"]["current_mrr_cents"] == 315000
    assert workspace.post("/api/competitors/scan").json()["added"] == 1
    assert workspace.post("/api/competitors/scan").json()["added"] == 0
    workspace.post("/api/logout")
    assert workspace.post("/api/competitors/scan").status_code == 401
    data.update(company="Other", email="other@example.org", product="Coffee beans")
    assert workspace.post("/api/register", json=data).status_code == 200
    assert workspace.get("/api/competitors").json() == []
    workspace.post("/api/logout")
    assert workspace.post("/api/login", json=credentials).status_code == 200
    assert len(workspace.get("/api/competitors").json()) == 5


def test_review_and_shock_flow(workspace):
    body = {"question": "Why did our MRR drop?", "extra_cancellations": 5}
    before = workspace.post("/api/ask", json=body).json()["diagnosis"]
    assert before["lost_mrr_cents"] == 75000
    assert before["agency_losses"] == 13
    assert before["reviews"][1]["negative_percent"] == 75
    with TestClient(storefront.app) as shop:
        assert shop.post("/reviews/demo", json={"stars": 1, "body": "Too expensive"}).status_code == 200
    after = workspace.post("/api/ask", json=body).json()["diagnosis"]
    assert after["reviews"][1]["negative_percent"] == 80
    assert after["reviews"][1]["complaints"]["pricing"] == 2
    assert after["model"] is None
    assert workspace.get("/api/demo").json()["context"]["current_mrr_cents"] == 450000


def test_failover_across_providers():
    calls = []

    def provider(request):
        key = request.headers["x-goog-api-key"]
        calls.append((request.url.path, key))
        if key != "third-key":
            return httpx.Response(429)
        text = json.dumps({"focus": "pricing", "suggestion": "Interview customers."})
        return httpx.Response(200, json={"candidates": [{
            "finishReason": "STOP", "content": {"parts": [{"text": text}]},
        }]})

    routes = [("gemini", "first", "second-key"), ("gemini", "backup", "third-key")]
    with httpx.Client(transport=httpx.MockTransport(provider)) as client:
        model = GeminiInterpreter(client, "first-key", "first", routes)
        assert model.structured("Instructions", "Question", Advice).focus == "pricing"
        assert model.model == "backup"
        # Ensure raw key strings never leak into trace attempts.
        trace_str = json.dumps(model.attempts)
        assert "first-key" not in trace_str
        assert "second-key" not in trace_str
        assert "third-key" not in trace_str
    assert calls == [
        ("/v1beta/models/first:generateContent", "first-key"),
        ("/v1beta/models/first:generateContent", "second-key"),
        ("/v1beta/models/backup:generateContent", "third-key"),
    ]
