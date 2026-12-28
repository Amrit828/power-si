import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.gemini import GeminiInterpreter, get_interpreter
from app.main import app


@pytest.fixture
def client():
    with TestClient(app) as api:
        yield api
    app.dependency_overrides.clear()


def gemini_payload(**overrides):
    fields = {
        "status": "interpreted",
        "clarification": None,
        "hold_retained": None,
        "match_retained": None,
        "annual_signups": None,
        "annual_offer_monthly_retained": None,
        "annual_discount_percent": None,
    }
    return {
        "candidates": [
            {
                "finishReason": "STOP",
                "content": {"parts": [{"text": json.dumps({**fields, **overrides})}]},
            }
        ]
    }


def replace_gemini(transport_client):
    app.dependency_overrides[get_interpreter] = lambda: GeminiInterpreter(
        transport_client, "test-key", "test-model"
    )


def test_demo_reconciles_and_replays(client):
    response = client.get("/api/demo")
    assert response.status_code == 200
    demo = response.json()
    assert demo["context"]["previous_mrr_cents"] == 500_000
    assert demo["context"]["current_mrr_cents"] == 450_000
    scenarios = demo["simulation"]["scenarios"]
    assert [row["ending_customers"] for row in scenarios] == [80, 88, 86]
    assert [row["ending_mrr_cents"] for row in scenarios] == [400_000, 422_000, 424_000]
    assert [row["next_month_cash_cents"] for row in scenarios] == [400_000, 422_000, 798_000]

    replay = client.post("/api/simulate", json=demo["simulation"]["assumptions"])
    assert replay.status_code == 200
    assert replay.json() == demo["simulation"]


def test_one_fewer_annual_signup_changes_mrr_leader(client):
    assumptions = client.get("/api/demo").json()["simulation"]["assumptions"]
    response = client.post("/api/simulate", json={**assumptions, "annual_signups": 7})
    assert response.status_code == 200
    _, match, annual = response.json()["scenarios"]
    assert annual["ending_mrr_cents"] == 419_750
    assert annual["ending_mrr_cents"] < match["ending_mrr_cents"]


def test_out_of_range_cohort_is_rejected(client):
    assumptions = client.get("/api/demo").json()["simulation"]["assumptions"]
    response = client.post("/api/simulate", json={**assumptions, "annual_signups": 13})
    assert response.status_code == 422


def test_gemini_overrides_are_applied_by_the_calculator(client):
    question = "What if 7 customers take the annual offer at 20% off?"

    def fake_provider(request):
        payload = json.loads(request.content)
        assert str(request.url).endswith("/models/test-model:generateContent")
        assert request.headers["x-goog-api-key"] == "test-key"
        assert payload["contents"][0]["parts"] == [{"text": question}]
        assert payload["generationConfig"]["responseMimeType"] == "application/json"
        assert "annual_signups" in payload["generationConfig"]["responseJsonSchema"]["properties"]
        return httpx.Response(200, json=gemini_payload(annual_signups=7, annual_discount_percent=20))

    with httpx.Client(transport=httpx.MockTransport(fake_provider)) as transport_client:
        replace_gemini(transport_client)
        response = client.post("/api/ask", json={"question": question})

    assert response.status_code == 200
    result = response.json()
    assert result["interpretation"]["annual_signups"] == 7
    assert result["simulation"]["assumptions"]["annual_offer_monthly_retained"] == 8
    annual = result["simulation"]["scenarios"][2]
    assert annual["ending_mrr_cents"] == 418_000
    assert annual["next_month_cash_cents"] == 726_000


def test_gemini_clarification_and_invalid_assumptions_do_not_simulate(client):
    def fake_provider(request):
        question = json.loads(request.content)["contents"][0]["parts"][0]["text"]
        if question == "Change the prices":
            return httpx.Response(
                200,
                json=gemini_payload(
                    status="needs_clarification", clarification="Which annual discount should I use?"
                ),
            )
        return httpx.Response(200, json=gemini_payload(annual_signups=30))

    with httpx.Client(transport=httpx.MockTransport(fake_provider)) as transport_client:
        replace_gemini(transport_client)
        clarification = client.post("/api/ask", json={"question": "Change the prices"})
        out_of_range = client.post("/api/ask", json={"question": "30 sign up annually"})

    assert clarification.status_code == out_of_range.status_code == 200
    assert clarification.json()["interpretation"]["status"] == "needs_clarification"
    assert clarification.json()["simulation"] is None
    assert out_of_range.json()["validation_error"] is not None
    assert out_of_range.json()["simulation"] is None


def test_invalid_and_rate_limited_gemini_responses_are_sanitized(client):
    for upstream_status, public_status in ((200, 502), (429, 503)):
        def fake_provider(_request):
            return httpx.Response(upstream_status, json={"message": "private provider details"})

        with httpx.Client(transport=httpx.MockTransport(fake_provider)) as transport_client:
            replace_gemini(transport_client)
            response = client.post("/api/ask", json={"question": "Run the demo"})
        assert response.status_code == public_status
        assert "private provider details" not in response.text


def test_missing_key_only_disables_ask(client, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert client.get("/api/demo").status_code == 200
    response = client.post("/api/ask", json={"question": "Run the demo"})
    assert response.status_code == 503
    assert "GEMINI_API_KEY" in response.json()["detail"]
