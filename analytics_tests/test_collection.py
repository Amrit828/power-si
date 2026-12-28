import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from intellim import activity, analyst, collection, discovery, market, releases, retention
from intellim.state_manager import StateManager
from scripts import product_events

SQL = Path(__file__).resolve().parents[1] / "data/examples/collection.sql"


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "export.db"
    with sqlite3.connect(path) as db:
        db.executescript(SQL.read_text(encoding="utf-8"))
    state = StateManager(tmp_path / "workspace.db")
    state.set_state("saas_product", '{"company":"Test","website":"https://demo.example.org"}')
    return state, path


def test_replay_and_scope(source):
    state, path = source
    before = path.read_bytes()
    collection.collect(state, path, preview=True)
    assert not collection.saved(state, market.context(state))
    for _ in range(2):
        data = collection.collect(state, path)
        assert "prospect03" not in json.dumps(data)
        out = retention.build(state, retention.Request())
        c = out["collection"]
        assert c["funnel"] == {"visit": 100, "signup": 20, "activated": 10, "paid": 2}
        assert c["previous_funnel"]["paid"] == 1
        assert c["closing"] == c["opening"] - c["departed"] + c["arrived"] + c["retained_delta"] == 17000
        assert "3 of 3" in c["detail"] and "0 of 7" in c["detail"]
        assert out["review_evidence"]["left"]["mentions"] == 2
        assert out["diagnosis"]["driver"] == "retention"
    assert path.read_bytes() == before
    previous = retention.build(state, retention.Request(end="2026-02-28"))
    assert not previous["reviews"] and previous["collection"]["closing"] == 26000
    state.set_state("saas_product", '{"company":"Other","website":"https://other.org"}')
    assert not retention.build(state, retention.Request())["counts"]
    with pytest.raises(ValueError):
        collection.collect(state, path)


@pytest.mark.parametrize("sql", [
    "DELETE FROM psi_accounts WHERE account_id='a2'",
    "UPDATE psi_control SET currency='EUR' WHERE day='2026-03-31'",
    "UPDATE psi_events SET occurred_at='2026-03-02' WHERE kind='paid'",
    "UPDATE psi_control SET event_count=0",
    "UPDATE psi_events SET kind='unsupported'",
    "UPDATE psi_control SET day='2099-01-01' WHERE day='2026-03-31'",
    "INSERT INTO psi_events SELECT event_id,occurred_at,'different',account_id,kind,feature FROM psi_events LIMIT 1",
])
def test_bad_export_never_replaces_previous_snapshot(source, sql):
    state, path = source
    original = collection.collect(state, path)
    with sqlite3.connect(path) as db:
        db.execute(sql)
    with pytest.raises(ValueError):
        collection.collect(state, path)
    assert collection.saved(state, market.context(state)) == original


def test_retry_and_funnel_order(source):
    state, path = source
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO psi_events SELECT * FROM psi_events LIMIT 1")
        db.execute("UPDATE psi_events SET occurred_at='2026-03-01T08:00:00Z' WHERE event_id='03paid0'")
    result = collection.collect(state, path)
    assert result["collection"]["duplicate_events"] == 1
    assert result["collection"]["periods"]["2026-03-31"]["funnel"]["paid"] == 1


def test_outbox_only_valid_opted_in_events():
    db = sqlite3.connect(":memory:")
    product_events.install(db)
    args = dict(event_id="one", actor_id="u1", occurred_at=datetime.now(UTC), kind="visit")
    assert not product_events.record(db, allowed=False, **args)
    assert product_events.record(db, allowed=True, **args)
    assert not product_events.record(db, allowed=True, **args)
    with pytest.raises(ValueError):
        product_events.record(db, allowed=True, **(args | {"kind": "signup"}))
    with pytest.raises(ValueError):
        product_events.record(db, allowed=True, **(args | {"actor_id": "a@example.org"}))
    assert db.execute("SELECT count(*) FROM psi_outbox").fetchone()[0] == 1
    db.close()


def test_roles_and_release_source(source, monkeypatch):
    state, _ = source
    monkeypatch.setattr(analyst, "configured", lambda: True)
    monkeypatch.setattr(analyst, "provider", lambda: "gemini")
    monkeypatch.setattr(discovery, "page_monitor", lambda: False)
    roles = ["direct", "suite", "suite", "substitute", "bad"]
    raw = [{"name": f"Desk{i}", "role": role, "homepage": f"https://desk{i}.org",
            "pricing": "", "changelog": "", "reason": "Shared support queue"}
           for i, role in enumerate(roles)]
    monkeypatch.setattr(analyst, "gemini_json", lambda *a, **kw: {"competitors": raw})
    data = market.context(state)
    matches = discovery.candidates(data)
    assert [r["role"] for r in matches] == ["direct", "suite", "substitute"]
    discovery.save(state, data, {"status": "ready", "competitors": matches})
    monkeypatch.setenv("INTELLIM_RELEASE_REPOS", "desk0.org=org/desk")
    monkeypatch.setattr(activity, "collect", lambda job: [])
    meta = {"full_name": "org/desk", "fork": False, "homepage": "https://desk0.org"}
    released = {"draft": False, "prerelease": False, "published_at": (datetime.now(UTC)-timedelta(days=2)).isoformat(),
                "html_url": "https://github.com/org/desk/releases/tag/v1", "tag_name": "v1"}
    monkeypatch.setattr(releases, "get_json", lambda path: meta if path=="org/desk" else [
        released, released, released | {"prerelease":True}, released | {"html_url":"https://other.org"}
    ])
    company = activity.refresh(state)["companies"][0]
    assert len(company["items"]) == 1 and company["items"][0]["source"] == "github"
    meta["homepage"] = "https://other.org"
    retry = activity.refresh(state, force=True)["companies"][0]
    assert retry["release_status"] == "failed" and retry["items"] == company["items"]
    monkeypatch.setenv("INTELLIM_RELEASE_REPOS", "desk0.org=invalid")
    assert not activity.refresh(state)["companies"][0]["items"]
