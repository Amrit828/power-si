import json
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app import radar
from app.demo import HISTORY
from app.main import app


def test_subscription_ledger_reconciles():
    accounts = TestClient(app).get("/api/subscriptions").json()["accounts"]
    assert len(accounts) == len({a["id"] for a in accounts}) == 105
    count = 0
    for row in HISTORY:
        count += row["new"] - row["canceled"]
        assert row["customers"] == count
        assert row["mrr_cents"] == count * 5000
    assert count == 90
    assert sum(a["at_risk"] for a in accounts) == 20


def test_seed_can_be_replayed_and_parsed(tmp_path):
    path = tmp_path / "radar.sqlite3"
    observations = radar.market(path)
    assert len(observations) == 4
    assert radar.market(path) == observations
    for row in observations:
        source = radar.SOURCES[row["source"]]
        assert radar.extract(source, row["evidence"])[0] == row["cents"]
        assert row["previous"] is None
        with pytest.raises(ValueError):
            radar.extract(source, "<script>" + row["evidence"] + "</script>")


def test_failed_refresh_keeps_previous_prices(tmp_path, monkeypatch):
    path = tmp_path / "radar.sqlite3"
    seed = json.loads(radar.SEED.read_text(encoding="utf-8"))
    html = seed[0]["evidence"].replace("(99,", "(89,")

    def get_page(_client, url):
        request = radar.httpx.Request("GET", url)
        if url == radar.SOURCES["monetisation"].url:
            return radar.httpx.Response(200, request=request, text=html)
        return radar.httpx.Response(503, request=request)

    class LaterCapture(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 1, 1, tzinfo=tz)

    monkeypatch.setattr(radar.httpx.Client, "get", get_page)
    monkeypatch.setattr(radar, "datetime", LaterCapture)
    before = radar.market(path)
    assert len(radar.refresh(path)) == 3
    after = radar.market(path)
    assert after[0]["previous"]["cents"] == 9900
    assert after[0]["cents"] == 8900
    assert before[1:] == after[1:]
