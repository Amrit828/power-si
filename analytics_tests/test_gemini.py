import json
from types import SimpleNamespace

import httpx
import pytest

from intellim import analyst
from intellim.state_manager import StateManager
from intellim.upstream_agent import Ask, run


@pytest.fixture
def configured(tmp_path, monkeypatch):
    monkeypatch.setattr(analyst, "ROOT", tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("FREELLMAPI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("INTELLIM_LLM", raising=False)
    return tmp_path / ".env"


@pytest.mark.parametrize(
    "route,model,valid",
    [
        ("google/gemini-3.1-flash-lite", "gemini-3.1-flash-lite", True),
        ("groq/qwen/qwen3", "gemini-3.1-flash-lite", False),
        ("google/gemini-3.1-flash-lite", "qwen", False),
        ("cache", "gemini-3.1-flash-lite", False),
    ],
)
def test_gateway_pinning(configured, monkeypatch, route, model, valid):
    configured.write_text("INTELLIM_LLM=freellmapi\nFREELLMAPI_API_KEY=fake-gateway\n")

    def transport(url, **kw):
        assert url == "http://127.0.0.1:31415/v1/chat/completions"
        assert kw["headers"]["Authorization"] == "Bearer fake-gateway"
        assert kw["json"]["model"] == "gemini-3.1-flash-lite"
        assert not kw["follow_redirects"] and not kw["trust_env"]
        assert "private figure" not in json.dumps(kw["json"])
        output = {"lead": "pricing", "support": "billing", "next": "pilot"}
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            headers={"X-Routed-Via": route},
            json={
                "model": model,
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": json.dumps(output)},
                    }
                ],
            },
        )

    monkeypatch.setattr(analyst.httpx, "post", transport)
    result = analyst.brief(
        "What happened?",
        {"pricing": "private figure", "billing": "unchanged"},
        lambda *_: None,
    )
    assert result["engine"] == (
        "FreeLLMAPI · google/gemini-3.1-flash-lite" if valid else "rules"
    )


def test_gateway_key_cannot_go_direct(configured, monkeypatch):
    monkeypatch.setenv("FREELLMAPI_API_KEY", "fake-gateway")
    configured.write_text("GEMINI_API_KEY=fake-gateway\n")
    assert not analyst.configured()


def test_gemini_routing_and_selection(configured, monkeypatch):
    calls = []

    def transport(url, **kwargs):
        assert (
            url
            == "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent"
        )
        assert kwargs["headers"] == {"x-goog-api-key": "fixture-test-key"}
        body = kwargs["json"]
        assert "fixture-test-key" not in json.dumps(body)
        assert "PRIVATE-MRR" not in json.dumps(body)
        spec = body["generationConfig"]["responseJsonSchema"]
        assert spec["additionalProperties"] is False
        assert set(spec["required"]) == set(spec["properties"])
        calls.append(body)
        output = (
            {"tool": "simulate", "metric": "mrr", "pct1": "annual_discount"}
            if "tool" in spec["properties"]
            else {"lead": "annual", "support": "baseline", "next": "pilot"}
        )
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {"parts": [{"text": json.dumps(output)}]},
                    }
                ]
            },
        )

    monkeypatch.setattr(analyst.httpx, "post", transport)
    assert analyst.provider() == "gemini" and not analyst.configured()
    configured.write_text("GEMINI_API_KEY=fixture-test-key\n")
    assert analyst.configured()
    question = "Would a 15% annual discount work?"
    assert analyst.plan(question)["pct1"] == "annual_discount"
    facts = {"annual": "PRIVATE-MRR 1234", "baseline": "PRIVATE-MRR 1220"}
    brief = analyst.brief(question, facts, lambda *_: None)
    assert brief["engine"] == "Gemini · gemini-3.1-flash-lite"
    assert brief["lines"][0]["text"] == facts["annual"]
    assert len(calls) == 2


@pytest.mark.parametrize("failure", ["missing", "rate_limit", "blocked", "invented"])
def test_fallback(configured, monkeypatch, failure):
    if failure != "missing":
        configured.write_text("GEMINI_API_KEY=fixture-test-key\n")

    def unavailable(url, **kwargs):
        assert failure != "missing"
        if failure == "rate_limit":
            return httpx.Response(429, request=httpx.Request("POST", url))
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "candidates": [
                    {
                        "finishReason": "SAFETY" if failure == "blocked" else "STOP",
                        "content": {
                            "parts": [{"text": '{"tool":"pull_stripe","metric":"mrr"}'}]
                        },
                    }
                ]
            },
        )

    monkeypatch.setattr(analyst.httpx, "post", unavailable)
    manager = SimpleNamespace(state_manager=StateManager(configured.parent / "test.db"))
    result = run(manager, Ask(question="What is the public sentiment?"))
    assert result["mode"] == "sentiment"
    assert result["answer"]["brief"]["engine"] == "rules"
    assert result["answer"]["brief"]["fallback"]
    assert "fixture-test-key" not in str(result)
