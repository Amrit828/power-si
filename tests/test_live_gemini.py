import json
import os

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.mark.skipif(
    os.environ.get("RUN_LIVE_GEMINI") != "1",
    reason="Opt in with RUN_LIVE_GEMINI=1 to call Gemini.",
)
@pytest.mark.parametrize(
    ("question", "expected_overrides", "expected_annual_mrr"),
    [
        ("Run the standard pricing comparison.", {}, 424_000),
        (
            "What if seven customers take the annual offer and we give them 20% off?",
            {"annual_signups": 7, "annual_discount_percent": 20},
            418_000,
        ),
        (
            "Assume 16 customers stay if we match. Under the annual offer, "
            "6 sign annually and 9 stay monthly. Use the usual discount.",
            {"match_retained": 16, "annual_signups": 6, "annual_offer_monthly_retained": 9},
            420_500,
        ),
        ("What if we double next month's ad spend?", None, None),
    ],
)
def test_live_gemini(question, expected_overrides, expected_annual_mrr):
    assert os.environ.get("GEMINI_API_KEY", "").strip(), "Set GEMINI_API_KEY first."

    with TestClient(app) as client:
        response = client.post("/api/ask", json={"question": question})

    assert response.status_code == 200, response.text
    result = response.json()
    interpretation = result["interpretation"]
    overrides = {
        key: value for key, value in interpretation.items()
        if key not in {"status", "clarification"} and value is not None
    }
    print(json.dumps({
        "question": question,
        "model": result["model"],
        "status": interpretation["status"],
        "overrides": overrides,
        "clarification": interpretation["clarification"],
        "validation_error": result["validation_error"],
        "scenarios": result["simulation"]["scenarios"] if result["simulation"] else None,
    }))
    if expected_overrides is None:
        assert interpretation["status"] == "needs_clarification"
        assert result["simulation"] is None
        return

    assert interpretation["status"] == "interpreted"
    assert overrides == expected_overrides
    assert result["simulation"]["scenarios"][2]["ending_mrr_cents"] == expected_annual_mrr
