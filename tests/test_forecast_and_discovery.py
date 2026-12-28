"""Tests for walk-forward forecasting, non-YC web discovery, and 4 chart kinds."""
import json

import httpx
from fastapi.testclient import TestClient

from app import accounts, analysis_tools, competitor_discovery, forecasting, pricing_fetch, radar
from app.gemini import GeminiInterpreter, get_interpreter
from app.main import app


def test_forecasting_compares_holt_and_ols_with_walk_forward_mae():
    rows = [
        {"month": f"2026-{m:02d}", "mrr_cents": v * 100}
        for m, v in enumerate(
            [18420, 19890, 22480, 24710, 27360, 29530, 28940, 32160, 35680, 39540, 43680, 38640], 1
        )
    ]
    fc = forecasting.forecast_mrr(rows, horizon=3)
    assert fc["method"] in ("holt_damped", "linear_ols")
    assert set(fc["backtest_mae_cents"]) == {"linear_ols", "holt_damped"}
    assert fc["backtest_mae_cents"]["linear_ols"] is not None
    assert fc["backtest_mae_cents"]["holt_damped"] is not None
    assert fc["xgb_status"] == "needs_24_months"
    assert len(fc["points"]) == 3
    assert [p["month"] for p in fc["points"]] == ["2027-01", "2027-02", "2027-03"]
    for pt in fc["points"]:
        assert pt["p10_cents"] <= pt["p50_cents"] <= pt["p90_cents"]


def test_non_yc_web_discovery_uses_real_citations_and_skips_directories():
    def fake_gemini(request):
        body = json.loads(request.content)
        if body.get("tools"):
            return httpx.Response(200, json={"candidates": [{
                "finishReason": "STOP",
                "content": {"parts": [{"text": "Direct competitors include Chargebee (chargebee.com), Recurly (recurly.com), and G2 (g2.com)."}]},
                "groundingMetadata": {"groundingChunks": [
                    {"web": {"uri": "https://vertex.example/r1", "title": "chargebee.com"}},
                    {"web": {"uri": "https://vertex.example/r2", "title": "recurly.com"}},
                    {"web": {"uri": "https://vertex.example/r3", "title": "g2.com"}},
                ]},
            }]})
        return httpx.Response(200, json={"candidates": [{
            "finishReason": "STOP",
            "content": {"parts": [{"text": json.dumps({"competitors": [
                {"name": "Chargebee", "domain": "chargebee.com", "scope": "Subscription billing"},
                {"name": "Recurly", "domain": "recurly.com", "scope": "Recurring billing"},
                {"name": "G2", "domain": "g2.com", "scope": "Software reviews"},
            ]})}]},
        }]})

    with httpx.Client(transport=httpx.MockTransport(fake_gemini)) as client:
        interp = GeminiInterpreter(client, "test-key", "test-model")
        found = competitor_discovery.discover_via_web_search(
            {"company": "MySaaS", "product": "Subscription billing analytics", "audience": "SaaS teams"},
            interp,
            limit=4,
        )
    domains = [item["source"] for item in found]
    assert domains == ["chargebee.com", "recurly.com"]
    assert all(item["discovered_via"] == "web_search" for item in found)


def test_four_question_kinds_emit_distinct_chart_types(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "DB", tmp_path / "workspace.sqlite3")
    monkeypatch.setattr(radar, "DATABASE", tmp_path / "prices.sqlite3")
    monkeypatch.setattr(analysis_tools, "refresh_discovered", lambda entries, interpreter=None: {"updated": 0, "failed": [], "models": {}})
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    with TestClient(app) as client:
        assert client.post("/api/register", json={
            "email": "kinds@example.org", "password": "test-only-passphrase", "company": "Power SI",
            "product": "Analytics", "audience": "SaaS", "monthly_cents": 5000,
        }).status_code == 200
        assert client.post("/api/evidence/revenue", json={
            "name": "mrr.csv",
            "csv": "month,mrr_usd\n2026-07,20000\n2026-08,24000\n2026-09,28000\n2026-10,32000\n2026-11,43680\n2026-12,38640\n",
        }).status_code == 200
        assert client.post("/api/evidence/reviews", json={
            "name": "reviews.csv",
            "csv": "date,stars,body\n2026-12-01,1,exports crash\n2026-12-02,2,too expensive\n",
        }).status_code == 200

        with httpx.Client() as provider:
            app.dependency_overrides[get_interpreter] = lambda: GeminiInterpreter(provider, "")
            try:
                hist = client.post("/api/analyze", json={"question": "Show MRR trend and unusual drops"}).json()
                rev = client.post("/api/analyze", json={"question": "What are customers complaining about?"}).json()
                comp = client.post("/api/analyze", json={"question": "Compare our plan with competitor prices"}).json()
                fc = client.post("/api/analyze", json={"question": "Forecast MRR for the next 3 months"}).json()
                scen = client.post("/api/analyze", json={"question": "Can I give 10% off to 10 users?"}).json()
            finally:
                del app.dependency_overrides[get_interpreter]

    assert hist["question_kind"] == "historical"
    assert hist["charts"][hist["selected_chart"]]["kind"] == "line_anomaly"
    assert rev["question_kind"] == "reviews"
    assert rev["charts"][rev["selected_chart"]]["kind"] == "topic_bars"
    assert comp["question_kind"] == "competitors"
    assert comp["charts"][comp["selected_chart"]]["kind"] == "benchmark_bar"
    assert fc["question_kind"] == "forecast"
    assert fc["charts"][fc["selected_chart"]]["kind"] == "forecast_band"
    assert scen["question_kind"] == "scenario"
    assert scen["charts"][scen["selected_chart"]]["kind"] == "delta_bar"
