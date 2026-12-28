"""No external requests. Exercise profile save through scheduling and the evidence APIs."""

import json
from datetime import UTC, datetime

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from intellim import analyst, discovery, market, public_web, research, sentiment
from intellim import competitor_radar as radar
from intellim.saas_api import router
from intellim.state_manager import StateManager

PROFILE = {
    "company": "Ray",
    "website": "ray.example.org/?secret=omit",
    "product": "Payroll for US hospitals",
    "segments": ["Hospitals"],
    "currency": "USD",
    "tiers": {"Growth": 1234},
    "margin": 0.9,
    "cac": 1,
    "cash": 98765,
    "monthly_opex": 12,
    "monthly_ads": 13,
    "monthly_churn": 0.01,
}
RIVAL = {
    "name": "Paydesk",
    "homepage": "https://paydesk.com",
    "reason": "Healthcare payroll",
    "pricing": "https://other.com/pricing",
    "changelog": "https://paydesk.com/changelog",
}


@pytest.fixture
def desk(tmp_path, monkeypatch):
    # Exercise the explicitly enabled historical page-monitoring mode here.
    monkeypatch.setenv("INTELLIM_PAGE_MONITOR", "on")
    state = StateManager(tmp_path / "test.db")
    app = FastAPI()
    app.include_router(router(state))
    monkeypatch.setenv("INTELLIM_LLM", "gemini")
    monkeypatch.setattr(analyst, "configured", lambda: True)
    pages = {
        "https://ray.example.org/": "<title>Payroll for health care</title>",
        "https://paydesk.com/": '<title>Paydesk</title><a href="/plans">Pricing</a>',
        "https://paydesk.com/plans": "<h2>Starter</h2>$10 per user/month Billed yearly",
        "https://paydesk.com/changelog": '<article><h2><a href="/v1">First release</a></h2></article>',
    }
    calls = []

    def model(system, prompt, schema, max_tokens):
        calls.append(json.loads(prompt))
        return {
            "competitors": [
                RIVAL,
                RIVAL,
                RIVAL | {"name": "Our brand", "homepage": "https://ray.example.org"},
            ]
        }

    def read(url, domain):
        assert domain in ("ray.example.org", "paydesk.com")
        if url not in pages:
            raise OSError
        return url, pages[url]

    def collect(feed):
        assert feed.query == "paydesk.com"
        return [
            sentiment.Review(
                id="1",
                day=datetime.now(UTC).date(),
                url="https://news.ycombinator.com/item?id=1",
                text="I love paydesk.com",
            )
        ]

    monkeypatch.setattr(analyst, "gemini_json", model)
    monkeypatch.setattr(public_web, "read_page", read)
    monkeypatch.setattr(sentiment, "collect", collect)
    with TestClient(app) as client:
        yield client, state, pages, calls


def test_automatic_baseline_monitor_and_switch(desk, monkeypatch):
    client, state, pages, calls = desk
    assert client.post("/api/saas/discovery").status_code == 422
    assert client.put("/api/saas/profile", json=PROFILE).is_success
    assert calls == [
        {
            "company": "Ray",
            "product": PROFILE["product"],
            "website": "https://ray.example.org/",
            "plan_names": ["Growth"],
            "customer_segments": ["Hospitals"],
            "public_description": "Payroll for health care",
        }
    ]
    data = client.get("/api/saas").json()
    assert data["discovery"]["status"] == "ready"
    assert len(data["discovery"]["competitors"]) == 1
    assert len(data["pages"]) == 2 and not data["events"]
    assert data["sentiment"]["groups"][0]["current"]["positive"] == 1
    assert client.put("/api/saas/profile", json=PROFILE | {"cash": 0}).is_success
    pages["https://paydesk.com/plans"] = (
        "<h2>Starter</h2>$8 per user/month Billed yearly"
    )
    pages["https://paydesk.com/changelog"] += (
        '<article><h2><a href="/v2">Second release</a></h2></article>'
    )
    discovery.monitor(StateManager(state.db_path))
    discovery.monitor(state)
    assert len(calls) == 1
    data = client.get("/api/saas").json()
    assert {r["kind"] for r in data["events"]} == {"price_cut", "release"}
    assert (
        len(data["events"]) == 2 and data["sentiment"]["groups"][0]["current"]["n"] == 1
    )
    del pages["https://paydesk.com/plans"]
    assert client.post("/api/saas/radar").json()[0]["status"] == "failed"
    assert len(client.get("/api/saas").json()["pages"]) == 2
    monkeypatch.setenv("INTELLIM_LLM", "off")
    assert client.post("/api/saas/discovery").status_code == 202
    assert market.current(state)["status"] == "failed"
    assert len(market.current(state)["competitors"]) == 1
    assert client.put(
        "/api/saas/profile", json=PROFILE | {"product": "Event ticketing"}
    ).is_success
    data = client.get("/api/saas").json()
    assert data["discovery"]["status"] == "failed"
    assert not data["pages"] and not data["events"] and not data["sentiment"]["groups"]


def test_product_only_and_recovery(desk):
    client, state, pages, calls = desk
    url = "https://paydesk.com/changelog"
    original = pages[url]
    pages[url] = '<main><h1>Changelog</h1><a href="/">Get started</a>Loading...</main>'
    assert client.put(
        "/api/saas/product", json={"product": "Payroll for US hospitals"}
    ).is_success
    result = client.get("/api/saas").json()
    assert result["profile"] is None and result["rows"] == []
    assert result["discovery"]["status"] == "partial"
    pages[url] = original
    discovery.monitor(state)
    assert market.current(state)["status"] == "ready"
    assert len(calls) == 1 and not calls[0]["plan_names"]
    assert len(client.get("/api/saas").json()["pages"]) == 2
    finances = {
        k: v
        for k, v in PROFILE.items()
        if k not in ("company", "product", "website", "segments")
    }
    assert (
        client.put("/api/saas/profile", json=finances).json()["product"]
        == "Payroll for US hospitals"
    )


def test_partial_watchlist_and_ambiguous_pricing(desk):
    client, state, pages, _ = desk
    pages["https://paydesk.com/plans"] = "<h2>Starter</h2>$3 / month or $30 / year"
    del pages["https://paydesk.com/changelog"]
    client.put("/api/saas/profile", json=PROFILE)
    assert market.current(state)["status"] == "partial"
    assert len(market.watches(market.current(state))) == 1
    pages["https://paydesk.com/plans"] = "<h2>Starter</h2>$4 / month or $40 / year"
    radar.refresh(state)
    (event,) = client.get("/api/saas").json()["events"]
    assert event["kind"] == "page_edit" and event["evidence"]["delta_pct"] is None


@pytest.mark.parametrize(
    "url",
    [
        "http://paydesk.com",
        "https://localhost",
        "https://127.0.0.1",
        "https://paydesk.com@attacker.com",
        "https://paydesk.com:444",
        "https://fakepaydesk.com",
        "https://abc.paydesk.com.attacker.com",
        "https://[::1]",
    ],
)
def test_reject_untrusted_links(url):
    with pytest.raises(ValueError):
        public_web.public_url(url, "paydesk.com")


def test_reject_mixed_dns(monkeypatch):
    monkeypatch.setattr(
        public_web.socket,
        "getaddrinfo",
        lambda *a, **k: [
            (0, 0, 0, "", (ip, 443)) for ip in ("8.8.8.8", "169.254.169.254")
        ],
    )
    with pytest.raises(ValueError):
        public_web.read_page("https://foo.org/", "foo.org")


def test_manual_check_repairs_linked_release_cards(desk):
    client, _, pages, calls = desk
    del pages["https://paydesk.com/changelog"]
    client.put("/api/saas/product", json={"company": "Ray", "product": "Payroll"})
    pages["https://paydesk.com/"] += '<a href="/changes/en">Product updates</a>'
    pages["https://paydesk.com/changes/en"] = (
        '<a href="/changes/en/234"><h2>Payroll exports</h2></a>'
    )
    result = client.post("/api/saas/radar").json()
    assert any(row["status"] == "verified" for row in result)
    assert len(calls) == 1
    assert client.get("/api/saas/discovery").json()["status"] == "ready"
    watch = radar.Watch(
        name="Paydesk",
        domain="paydesk.com",
        url="https://updates.paydesk.com/",
        kind="changelog",
    )
    entries = radar.extract(
        watch,
        '<a href="/publications/x"><article><h1>Readable release title</h1></article></a>',
    )
    assert entries == {
        "Readable release title": "https://updates.paydesk.com/publications/x"
    }


def test_pricing_tiers_without_faq_or_calculator(desk):
    _, state, _, _ = desk
    watch = radar.Watch(
        name="Paydesk",
        domain="paydesk.com",
        url="https://paydesk.com/pricing",
        kind="pricing",
    )
    radar.observe(state, watch, "<div>Plans for $25</div>")
    body = """<h2>Essential</h2>Pay annually <del>$29</del>$19 per seat/mo New customers save 35% AI $0.99 per outcome
    <h2>Advanced</h2>Pay annually $85 per seat/mo AI $0.99 per outcome
    <h2>Your estimate</h2>$90 /mo
    <h3>What is an add-on?</h3>$100 /month"""
    result = radar.observe(state, watch, body)
    assert result["status"] == "baseline" and result["changes"] == []
    assert set(result["observed"]) == {"Essential", "Advanced"}
    assert result["observed"]["Essential"]["amount"] == 19
    assert "introductory" in result["observed"]["Essential"]["billing"]
    cards = radar.extract(
        watch,
        "<section>Billed annually<div><span>Starter</span><div><span>$25</span> /seat/mo</div></div><div><span>Pro</span><div><span>$65</span> /seat/mo</div></div></section>",
    )
    assert cards["Pro"]["amount"] == 65


def test_jsonld_preserves_distinct_commitments():
    watch = radar.Watch(
        name="Paydesk",
        domain="paydesk.com",
        url="https://paydesk.com/pricing",
        kind="pricing",
    )
    offers = {
        "name": "Pro",
        "priceSpecification": [
            {
                "price": p,
                "priceCurrency": "USD",
                "unitCode": "MON",
                "name": "Per month, billed " + period,
            }
            for period, p in [("monthly", "60"), ("annually", "50")]
        ],
    }
    schema = {
        "@graph": [{"@type": "SoftwareApplication", "offers": {"offers": [offers]}}]
    }
    prices = radar.extract(
        watch, '<script type="application/ld+json">' + json.dumps(schema) + "</script>"
    )
    assert prices["Pro · Billed annually"]["amount"] == 50
    assert prices["Pro · Billed monthly"]["amount"] == 60


def test_contextual_mentions(monkeypatch):
    feed = sentiment.Feed(
        company="Front",
        query="front.com",
        source="hackernews",
        context="Shared inbox for support teams",
    )

    def search(feed, query):
        for i, text in enumerate(
            [
                "Front door hinges",
                "I switched to Front for the team inbox",
                "traffic on waterfront.com",
                "front.com is down",
            ]
        ):
            if query.lower() in text.lower():
                yield sentiment.Review(
                    id=str(i),
                    day=datetime.now(UTC).date(),
                    url="https://hn.example.org",
                    text=text,
                )

    monkeypatch.setattr(sentiment, "search", search)
    assert {r.id for r in sentiment.collect(feed)} == {"1", "3"}


def test_connection_retry(monkeypatch):
    attempts = []

    def read(url, domain, attempt):
        attempts.append(attempt)
        if not attempt:
            raise public_web.httpx.ConnectError("Connection reset")
        return url, "ok"

    monkeypatch.setattr(public_web, "read_once", read)
    assert public_web.read_page("https://paydesk.com/", "paydesk.com")[1] == "ok"
    assert attempts == [0, 1]


def test_independent_citation_contract(desk, monkeypatch):
    client, _, pages, _ = desk
    url = "https://paydesk.com/plans"
    text = "Payroll tools for hospital teams"
    pages[url] += f"<p>{text}</p>"
    monkeypatch.setattr(research, "enabled", lambda: False)
    client.put("/api/saas/profile", json=PROFILE)
    monkeypatch.setattr(research, "enabled", lambda: True)
    source = {
        "domain": "paydesk.com",
        "url": url,
        "quote": text,
        "summary": "Payroll for hospitals.",
        "kind": "pricing",
    }

    def search(system, prompt, schema, **kwargs):
        assert (
            kwargs["search"]
            and "98765" not in prompt
            and "ray.example.org" not in prompt
        )
        return [
            source,
            source | {"url": "https://evil.com/", "kind": "changelog"},
            source | {"summary": "Plan costs $999 per month."},
            source
            | {
                "kind": "changelog",
                "url": "https://paydesk.com/changelog",
                "quote": "A made up release title",
            },
        ], False

    monkeypatch.setattr(analyst, "gemini_json", search)
    result = client.post("/api/saas/research").json()
    assert result["status"] == "checked" and result["proposed"] == 4
    assert [c["quote"] for c in result["sources"]] == [text]
    pages[url] = pages[url].replace(text, "Updated payroll")
    client.post("/api/saas/radar")
    data = client.get("/api/saas").json()
    assert not data["discovery"]["research"]["sources"]
    assert not data["events"]


def test_google_finds_new_official_source(desk, monkeypatch):
    client, _, pages, _ = desk
    original = analyst.gemini_json
    del pages["https://paydesk.com/changelog"]
    url = "https://news.paydesk.com/product-updates"
    text = "New payroll export for group practices"
    pages[url] = (
        f'<title>Product updates</title><article><h2><a href="/v2">{text}</a></h2></article>'
    )

    def search(system, prompt, schema, **kwargs):
        if not kwargs.get("search"):
            return original(system, prompt, schema, **kwargs)
        return [
            {
                "domain": "paydesk.com",
                "url": url,
                "quote": text,
                "summary": "New group payroll export.",
                "kind": "changelog",
            }
        ], True

    monkeypatch.setattr(research, "enabled", lambda: True)
    monkeypatch.setattr(analyst, "gemini_json", search)
    client.put("/api/saas/profile", json=PROFILE)
    record = client.get("/api/saas/discovery").json()
    assert record["competitors"][0]["changelog"] == url
    assert record["research"]["sources"][0]["quote"] == text
    assert record["status"] == "ready"


def test_search_rate_limit_preserves_radar(desk, monkeypatch):
    client, state, _, _ = desk
    monkeypatch.setattr(research, "enabled", lambda: False)
    client.put("/api/saas/profile", json=PROFILE)
    monkeypatch.setattr(research, "enabled", lambda: True)
    count = []

    def limited(*args, **kw):
        count.append(1)
        httpx.Response(
            429,
            headers={"Retry-After": "600"},
            request=httpx.Request("POST", "https://example.org"),
        ).raise_for_status()

    monkeypatch.setattr(analyst, "gemini_json", limited)
    for _ in range(2):
        assert client.post("/api/saas/research").json()["status"] == "rate_limited"
    assert len(count) == 1
    assert len(client.get("/api/saas").json()["pages"]) == 2
    assert discovery.retry_search(state) is None
    assert len(count) == 1
    record = market.current(state)
    record["research"]["next_check"] = "2000-01-01T00:00:00+00:00"
    discovery.save(state, market.context(state), record)
    assert discovery.retry_search(state)["status"] == "rate_limited"
    assert len(count) == 2


@pytest.mark.parametrize("provider", ["gemini", "freellmapi"])
def test_search_tool_payload(provider, monkeypatch):
    monkeypatch.setenv("INTELLIM_LLM", provider)
    monkeypatch.setenv("GEMINI_API_KEY", "direct-test")
    monkeypatch.setenv("FREELLMAPI_API_KEY", "gateway-test")
    model = analyst.model_name()

    def post(url, **kwargs):
        payload = kwargs["json"]
        data = json.dumps({"sources": []})
        if provider == "gemini":
            assert payload["tools"] == [{"google_search": {}}]
            assert kwargs["headers"]["x-goog-api-key"] == "direct-test"
            response = {
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {"parts": [{"text": data}]},
                        "groundingMetadata": {
                            "webSearchQueries": ["plans"],
                            "groundingChunks": [
                                {"web": {"uri": "https://example.org"}}
                            ],
                        },
                    }
                ]
            }
        else:
            assert (
                url.startswith("http://127.0.0.1:31415/")
                and kwargs["headers"]["Authorization"] == "Bearer gateway-test"
            )
            assert payload["tools"][0]["function"]["name"] == "google_search"
            response = {
                "model": model,
                "choices": [{"message": {"content": data}, "finish_reason": "stop"}],
            }
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            headers={"x-routed-via": "google/" + model},
            json=response,
        )

    monkeypatch.setattr(analyst.httpx, "post", post)
    assert analyst.gemini_json("Search", "{}", None, search=True) == (
        [],
        provider == "gemini",
    )


def test_feedback_citation_is_scoped_to_a_public_review(monkeypatch):
    rival = {
        "domain": "paydesk.com",
        "name": "Paydesk",
        "homepage": "https://paydesk.com/",
    }
    item = {
        "domain": "paydesk.com",
        "kind": "feedback",
        "url": "https://www.trustpilot.com/review/paydesk.com",
        "summary": "A user found payroll easier.",
        "quote": "Paydesk made payroll much easier for us",
    }
    assert research.sanitize(item, {"paydesk.com": rival})
    assert not research.sanitize(
        item | {"url": "https://www.trustpilot.com/review/unrelated.com"},
        {"paydesk.com": rival},
    )
    monkeypatch.setattr(
        public_web,
        "read_page",
        lambda url, host: (url, "<article><p>" + item["quote"] + "</p></article>"),
    )
    result = research.verify(item, rival)
    assert result["url"] == item["url"]
    record = {
        "competitors": [rival],
        "research": {"status": "checked", "sources": [result]},
    }
    monkeypatch.setattr(
        public_web,
        "read_page",
        lambda url, host: (url, "<script>" + item["quote"] + "</script>"),
    )
    research.recheck_feedback(record)
    assert not record["research"]["sources"]
