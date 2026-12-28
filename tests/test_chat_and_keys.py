"""Tests for Gemini 3-key rotation, multi-model failover, and multi-turn chat."""
import json

import httpx
from fastapi.testclient import TestClient

from app import accounts, analysis_tools, gemini, radar
from app.gemini import GeminiInterpreter, configured_gemini_keys, configured_gemini_models, get_interpreter
from app.main import app


def test_configured_three_gemini_keys_and_models(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "alpha-key")
    monkeypatch.setenv("GEMINI_API_KEY_2", "beta-key")
    monkeypatch.setenv("GEMINI_API_KEY_3", "gamma-key")
    monkeypatch.delenv("GEMINI_API_KEYS", raising=False)
    monkeypatch.setenv("GEMINI_MODEL", "model-a")
    monkeypatch.setenv("GEMINI_FALLBACK_MODEL", "model-b")
    monkeypatch.setenv("GEMINI_FALLBACK_MODELS", "model-c,model-a")

    assert configured_gemini_keys() == ["alpha-key", "beta-key", "gamma-key"]
    assert configured_gemini_models() == ["model-a", "model-b", "model-c"]


def test_three_key_rotation_on_429_never_leaks_keys():
    seen = []

    def handler(request):
        key = request.headers["x-goog-api-key"]
        seen.append(key)
        if key in ("k1", "k2"):
            return httpx.Response(429)
        return httpx.Response(200, json={"candidates": [{
            "finishReason": "STOP",
            "content": {"parts": [{"text": json.dumps({"answer": "ok"})}]},
        }]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        interp = GeminiInterpreter(client, "k1", "m1", [("gemini", "m1", "k2"), ("gemini", "m1", "k3")])
        out = interp.generate("sys", "hi", gemini.Interpretation)
        assert json.loads(out) == {"answer": "ok"}
    assert seen == ["k1", "k2", "k3"]
    assert "k1" not in json.dumps(interp.attempts)
    assert "k2" not in json.dumps(interp.attempts)
    assert "k3" not in json.dumps(interp.attempts)
    assert interp.attempts[-1]["detail"] == "m1 (key #3)"


def test_multi_turn_chat_followups_persistence_and_clear(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "DB", tmp_path / "workspace.sqlite3")
    monkeypatch.setattr(radar, "DATABASE", tmp_path / "prices.sqlite3")
    monkeypatch.setattr(analysis_tools, "refresh_discovered", lambda entries, interpreter=None: {"updated": 0, "failed": [], "models": {}})
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY_2", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY_3", raising=False)

    with TestClient(app) as client:
        assert client.post("/api/register", json={
            "email": "chat@example.org", "password": "test-only-passphrase", "company": "Power SI",
            "product": "Analytics", "audience": "SaaS", "monthly_cents": 5000,
        }).status_code == 200
        assert client.post("/api/evidence/revenue", json={
            "name": "mrr.csv", "csv": "month,mrr_usd\n2026-11,43680\n2026-12,38640\n",
        }).status_code == 200

        with httpx.Client() as provider:
            app.dependency_overrides[get_interpreter] = lambda: GeminiInterpreter(provider, "")
            try:
                t1 = client.post("/api/analyze", json={"question": "Can I give 10% off to 10 users?"}).json()
                tid = t1["thread_id"]
                t2 = client.post("/api/analyze", json={"question": "What about 20 users?", "thread_id": tid}).json()
                t3 = client.post("/api/analyze", json={"question": "Make it annual", "thread_id": tid}).json()
                # Start a completely separate saved chat thread.
                other = client.post("/api/analyze", json={"question": "Forecast MRR for the next 3 months."}).json()
                other_tid = other["thread_id"]
            finally:
                del app.dependency_overrides[get_interpreter]

        assert tid != other_tid
        # Turn 1: 10 users * $50 * 10% = $50/mo cost -> $38,590 MRR.
        assert "$50/month" in t1["answer"] and "$38,590" in t1["answer"]
        # Turn 2: follows up on Turn 1 -> 20 users * $50 * 10% = $100/mo cost -> $38,540 MRR.
        assert "20 users" in t2["answer"] and "$100/month" in t2["answer"] and "$38,540" in t2["answer"]
        # Turn 3: follows up on Turn 2 -> annual offer for 20 users at 10% off!
        assert "annual offer" in t3["answer"].lower() and "20 users" in t3["answer"]

        threads = client.get("/api/chats").json()["threads"]
        assert len(threads) == 2
        counts = {t["id"]: t["message_count"] for t in threads}
        assert counts[tid] == 3
        assert counts[other_tid] == 1

        # Loading each thread returns only its own turns.
        assert len(client.get(f"/api/chats/{tid}").json()["turns"]) == 3
        assert len(client.get(f"/api/chats/{other_tid}").json()["turns"]) == 1

        # Deleting one thread preserves the other.
        assert client.delete(f"/api/chats/{tid}").status_code == 200
        remaining = client.get("/api/chats").json()["threads"]
        assert [t["id"] for t in remaining] == [other_tid]

        # Isolation: another company cannot read or delete the first company's thread.
        client.post("/api/logout")
        assert client.post("/api/register", json={
            "email": "other@example.org", "password": "test-only-passphrase", "company": "OtherCo",
            "product": "CRM", "audience": "Teams", "monthly_cents": 3000,
        }).status_code == 200
        assert client.get(f"/api/chats/{other_tid}").status_code == 404
        assert client.delete(f"/api/chats/{other_tid}").status_code == 404
