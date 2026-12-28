"""Feed mode must never touch a company page, even on discovery and on retry."""

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from intellim import activity, analyst, discovery, public_web, sentiment
from intellim.saas_api import router
from intellim.state_manager import StateManager

NOW = datetime.now(UTC)


def item(
    title="Introducing new routing rules",
    host="paydesk.com",
    age=2,
    link="https://news.google.com/rss/articles/abcdef",
):
    stamp = format_datetime(NOW - timedelta(days=age))
    return f'<item><title>{title} - Vendor</title><link>{link}</link><pubDate>{stamp}</pubDate><source url="https://{host}">Vendor</source></item>'


def feed(*items):
    return ("<rss><channel>" + "".join(items) + "</channel></rss>").encode()


def test_only_recent_matching_publishers_and_feed_links():
    content = feed(
        item(),
        item(host="paydesk.com.example.org"),
        item(host="help.paydesk.com"),
        item(age=91),
        item(age=-1),
        item(link="https://paydesk.com/news"),
        item("How to configure an integration"),
        item("Pricing guide"),
    )
    rows = list(activity.parse(content, "paydesk.com", False, NOW))
    assert len(rows) == 1
    assert rows[0]["category"] == "Product"
    assert rows[0]["title"] == "Introducing new routing rules"


def test_discovery_monitor_and_outages_without_pages(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("No HTML requests allowed")

    monkeypatch.setenv("INTELLIM_PAGE_MONITOR", "off")
    monkeypatch.setenv("INTELLIM_LLM", "gemini")
    monkeypatch.setattr(analyst, "configured", lambda: True)
    monkeypatch.setattr(public_web, "read_page", forbidden)
    monkeypatch.setattr(discovery.radar, "refresh", forbidden)
    monkeypatch.setattr(discovery.research, "run", forbidden)
    monkeypatch.setattr(sentiment, "collect", lambda _: [])
    rival = {
        "name": "Paydesk",
        "homepage": "https://paydesk.com",
        "reason": "Payroll",
        "pricing": "",
        "changelog": "https://paydesk.com/changelog",
    }
    monkeypatch.setattr(
        analyst, "gemini_json", lambda *a, **k: {"competitors": [rival]}
    )
    calls = []

    def receive(target):
        calls.append(target)
        return feed(item(), item())

    monkeypatch.setattr(activity, "fetch", receive)
    state = StateManager(tmp_path / "test.db")
    app = FastAPI()
    app.include_router(router(state))
    with TestClient(app) as client:
        assert client.put(
            "/api/saas/product", json={"company": "Acme", "website": "acme.org"}
        ).is_success
        data = client.get("/api/saas").json()
        assert not data["page_monitor"] and not data["pages"] and not data["events"]
        assert sorted(calls) == ["paydesk.com", "paydesk.com/changelog"]
        company = data["activity"]["companies"][0]
        assert len(company["items"]) == 1 and company["items"][0]["channel"]
        assert client.post("/api/saas/research").status_code == 422
        assert discovery.retry_search(state) is None
        discovery.monitor(state)
        assert len(calls) == 2

        def outage(target):
            raise httpx.ReadError("offline")

        monkeypatch.setattr(activity, "fetch", outage)
        failed = client.post("/api/saas/activity").json()["companies"][0]
        assert failed["status"] == "failed"
        assert (
            failed["items"] == company["items"]
            and failed["last_success"] == company["last_success"]
        )
        assert client.post("/api/saas/radar").json()[0]["status"] == "failed"
        assert client.get("/api/saas/activity").json()["companies"] == [failed]
        state.set_state("saas_product", '{"company":"Different company"}')
        assert activity.report(state)["companies"] == []


def test_only_google_news_xml(monkeypatch):
    def receive(request):
        assert request.url.host == "news.google.com"
        assert request.url.path == "/rss/search"
        assert request.url.params["q"] == "site:paydesk.com when:90d"
        return httpx.Response(
            200, headers={"content-type": "text/html"}, text="<html>blocked</html>"
        )

    with httpx.Client(transport=httpx.MockTransport(receive)) as client:
        monkeypatch.setattr(
            httpx,
            "stream",
            lambda method, url, **kwargs: client.stream(
                method, url, params=kwargs["params"]
            ),
        )
        assert activity.collect(("paydesk.com", False, NOW)) is None
