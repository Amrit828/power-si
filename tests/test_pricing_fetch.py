"""Tests for verified online competitor pricing discovery and comparison."""
import json

import httpx
from fastapi.testclient import TestClient

from app import accounts, pricing_fetch, radar
from app.gemini import GeminiInterpreter, get_interpreter
from app.main import app


def _register(client, company="Marketing Pro"):
    return client.post("/api/register", json={
        "email": "mkt@example.org", "password": "test-only-passphrase", "company": company,
        "product": "Analytics", "audience": "SaaS teams", "monthly_cents": 5000,
    })


def test_ssrf_guards():
    assert pricing_fetch.safe_https_url("https://acme.com/pricing", "acme.com", check_dns=False)
    assert pricing_fetch.safe_https_url("https://www.acme.com/plans", "acme.com", check_dns=False)
    assert not pricing_fetch.safe_https_url("http://acme.com/pricing", "acme.com", check_dns=False)
    assert not pricing_fetch.safe_https_url("https://evil.com/pricing", "acme.com", check_dns=False)
    assert not pricing_fetch.safe_https_url("https://user:pass@acme.com/pricing", "acme.com", check_dns=False)
    assert not pricing_fetch.safe_https_url("https://acme.com:8080/pricing", "acme.com", check_dns=False)
    assert not pricing_fetch.safe_https_url("https://127.0.0.1/pricing", "127.0.0.1", check_dns=True)


def test_jsonld_and_heuristics():
    monthly_ld = json.dumps({
        "@context": "https://schema.org",
        "@type": "SoftwareApplication",
        "offers": [
            {"@type": "Offer", "name": "Free", "price": "0", "priceCurrency": "USD"},
            {"@type": "Offer", "name": "Pro", "price": "99", "priceCurrency": "USD",
             "priceSpecification": {"unitText": "MONTH"}},
            {"@type": "Offer", "name": "EUR Plan", "price": "10", "priceCurrency": "EUR"},
        ],
    })
    offer = pricing_fetch.extract_jsonld_offer([monthly_ld])
    assert offer["pricing_model"] == "fixed_monthly"
    assert offer["plan"] == "Pro"
    assert offer["cents"] == 9900

    annual_ld = json.dumps({
        "@type": "Offer", "name": "Annual", "price": "1200", "priceCurrency": "USD",
        "priceSpecification": {"unitText": "YEAR"},
    })
    assert pricing_fetch.extract_jsonld_offer([annual_ld])["cents"] == 10000

    custom = pricing_fetch.extract_text_heuristic(
        "Smarter Spend Starts Here. Unifies marketing and revenue insights. Get a Demo today. "
        "No public rate card, tailored to your CRM setup and integrations.")
    assert custom["pricing_model"] == "custom_quote"
    assert custom["cents"] is None

    usage = pricing_fetch.extract_text_heuristic(
        "Everything you need to grow subscriptions. Free up to $2,500 MTR, then 1% of gross monthly tracked revenue.")
    assert usage["pricing_model"] == "usage_based"

    perf = pricing_fetch.extract_text_heuristic(
        "AI payment recovery with performance-based pricing. You only pay when we recover failed payments.")
    assert perf["pricing_model"] == "performance_based"

    fixed = pricing_fetch.extract_text_heuristic(
        "Simple transparent SaaS plans for growing startups. Starter plan starts at $79/month with full API access.")
    assert fixed["pricing_model"] == "fixed_monthly"
    assert fixed["cents"] == 7900


def test_quote_verification_blocks_hallucinated_prices():
    page = "Starter costs $99 per month billed monthly. Enterprise uses custom pricing."
    assert pricing_fetch.quote_is_grounded("Starter costs $99 per month", page, 99.0)
    # Wrong dollar amount vs quote must be rejected.
    assert not pricing_fetch.quote_is_grounded("Starter costs $99 per month", page, 49.0)
    # Fabricated quote not present on page must be rejected.
    assert not pricing_fetch.quote_is_grounded("Starter costs $49 per month", page, 49.0)


def test_grounded_web_search_uses_real_citations_only():
    calls = []

    def fake_gemini(request):
        body = json.loads(request.content)
        calls.append(body)
        if body.get("tools"):
            return httpx.Response(200, json={"candidates": [{
                "finishReason": "STOP",
                "content": {"parts": [{"text": "SubscriptionFlow Starter is $99/month in USD."}]},
                "groundingMetadata": {"groundingChunks": [
                    {"web": {"uri": "https://other.example/blog", "title": "Blog"}},
                    {"web": {"uri": "https://subscriptionflow.com/pricing", "title": "subscriptionflow.com"}},
                ]},
            }]})
        return httpx.Response(200, json={"candidates": [{
            "finishReason": "STOP",
            "content": {"parts": [{"text": json.dumps({
                "pricing_model": "fixed_monthly", "plan": "Starter",
                "price_usd": 99.0, "summary": "Starter plan at $99/month.",
            })}]},
        }]})

    with httpx.Client(transport=httpx.MockTransport(fake_gemini)) as client:
        interp = GeminiInterpreter(client, "test-key", "test-model")
        obs = pricing_fetch.search_verified_pricing(
            {"name": "SubscriptionFlow", "source": "subscriptionflow.com", "url": "https://subscriptionflow.com"},
            interp,
        )
    assert obs["pricing_model"] == "fixed_monthly"
    assert obs["cents"] == 9900
    assert obs["url"] == "https://subscriptionflow.com/pricing"
    assert obs["verification"] == "verified web source"
    assert obs["source_kind"] == "official domain"
    assert len(calls) == 2


def test_fetch_refresh_and_compare_mixed_pricing_models(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "DB", tmp_path / "workspace.sqlite3")
    monkeypatch.setattr(radar, "DATABASE", tmp_path / "prices.sqlite3")
    monkeypatch.setattr(accounts, "directory", lambda: [])

    def fake_fetch(entry, interpreter=None):
        if entry["source"] == "subflow.example":
            return {
                "pricing_model": "fixed_monthly", "plan": "Starter", "cents": 9900,
                "summary": "Starter monthly tier", "evidence": "Starter $99/month",
                "url": "https://subflow.example/pricing",
                "verification": "verified official page", "source_kind": "official pricing page",
                "content_hash": "abc123",
            }
        return {
            "pricing_model": "custom_quote", "plan": "Custom quote", "cents": None,
            "summary": "Book a demo for custom pricing.", "evidence": "Book a demo",
            "url": "https://hockey.example/pricing",
            "verification": "verified official page", "source_kind": "official pricing page",
            "content_hash": "def456",
        }

    monkeypatch.setattr(pricing_fetch, "fetch_official_pricing", fake_fetch)

    with TestClient(app) as client:
        assert _register(client).status_code == 200
        profile = client.get("/api/session").json()["profile"]
        with accounts.database() as db:
            accounts.save_competitors(db, profile["id"], [
                {"name": "SubFlow", "source": "subflow.example", "url": "https://subflow.example"},
                {"name": "Hockey", "source": "hockey.example", "url": "https://hockey.example"},
            ])
        refreshed = client.post("/api/competitors/refresh").json()
        assert refreshed["updated"] == 2
        assert refreshed["models"] == {"subflow.example": "fixed_monthly", "hockey.example": "custom_quote"}

        listed = client.get("/api/competitors").json()
        by_source = {e["source"]: e for e in listed}
        assert by_source["subflow.example"]["cents"] == 9900
        assert by_source["subflow.example"]["refreshable"] is True
        assert by_source["hockey.example"]["pricing_model"] == "custom_quote"
        assert "cents" not in by_source["hockey.example"]

        # Compare via /api/analyze using local fallback (no LLM needed).
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        app.dependency_overrides[get_interpreter] = lambda: GeminiInterpreter(httpx.Client(), "")
        try:
            report = client.post("/api/analyze", json={"question": "Compare our listed plan with competitor prices."}).json()
        finally:
            del app.dependency_overrides[get_interpreter]
        assert "$99" in report["answer"]
        assert "custom quote" in report["answer"].lower()
        assert "competitor_prices" in report["charts"]
        assert report["charts"]["competitor_prices"]["points"][1]["value"] == 9900
