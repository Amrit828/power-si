"""Regression cases for ambiguous or impossible founder decisions."""
import pytest

from app import analysis_tools, evidence, forecasting
from app.assistant_analysis import _merge_followup


def context(mrr=10000):
    return {
        "revenue": {"count": 1, "latest": {"month": "2026-01", "mrr_cents": mrr}},
        "reviews": {"latest": None, "total": 0, "periods": []},
        "listed_price_cents": 1000,
        "implied_customers": round(mrr / 1000),
    }


@pytest.mark.parametrize("baseline,options", [
    (10000, {"user_count": 75, "discount_percent": 20}),
    (10000, {"user_count": 75, "discount_percent": 20, "billing": "annual"}),
    (10000, {"user_count": 2, "discount_percent": 20, "adoption_percent": 40}),
    (10000, {"discount_percent": 20, "use_negative_review_users": True}),
    (10000, {"discount_percent": 20, "adoption_percent": 120, "billing": "annual"}),
    (10900, {"churn_count": 11}),
    (0, {"user_count": 2, "discount_percent": 20}),
    (0, {"churn_count": 2}),
])
def test_inconsistent_assumptions_never_create_scenario_charts(baseline, options):
    result = analysis_tools.run_cohort_scenario(context(baseline), **options)
    assert result["blocked"] and not result["charts"] and result["facts"]


def test_targeted_increase_and_followup_churn_apply_only_to_requested_users():
    result = analysis_tools.run_cohort_scenario(context(), user_count=3, price_change_percent=20)
    assert result["charts"]["scenario"]["points"][-1]["value"] == 10600
    plan = _merge_followup("What about 12 users?", [
        {"name": "cohort_adjustment", "churn_count": 2}
    ], context())
    assert plan.calls[0].churn_count == 12 and plan.calls[0].user_count is None


def test_duplicate_review_id_and_explicit_cancellation_in_desk():
    row = "2026-03-04,4,We canceled because exports crash.,r4\n"
    data = evidence.parse_rows("reviews", "date,stars,body,review_id\n" + row * 3)
    assert data == [{"month": "2026-03", "topic": "reliability", "sentiment": "negative"}]


def test_annual_followup_preserves_the_discount_and_changes_only_adoption():
    previous = [{"name": "cohort_adjustment", "billing": "annual", "user_count": 3, "discount_percent": 10}]
    call = _merge_followup("What about 20% adoption?", previous, context()).calls[0]
    assert call.discount_percent == 10 and call.adoption_percent == 20 and call.user_count is None
    assert _merge_followup("What if we lose 5 users?", previous, context()) is None


def test_automatic_discount_advice_does_not_invent_paying_users():
    ctx = context(1500)
    ctx["reviews"]["latest"] = {"negative": 70, "topics": {}}
    ctx["competitors"] = [{"name": "Test", "source": "test", "url": "https://example.com",
                           "cents": 900, "observed_at": "2026-01-30", "plan": "Pro"}]
    out = analysis_tools.run_competitor_analysis(ctx, {}, auto_fetch=False, recommend_discounts=True)
    chart = out["charts"]["discount_options"]
    assert all(p["value"] >= 0 and p["delta"] >= -1500 for p in chart["points"])
    assert "70" not in " ".join(out["recommendations"])
    ctx["revenue"]["latest"]["mrr_cents"] = 0
    out = analysis_tools.run_competitor_analysis(ctx, {}, auto_fetch=False, recommend_discounts=True)
    assert "discount_options" not in out["charts"]


def test_skip_forecast_for_missing_months_and_respect_historical_cutoff():
    rows = evidence.parse_rows("revenue", "month,mrr_usd\n2025-11,100\n2025-12,200\n2026-01,300\n2026-03,9999")
    ctx = context()
    ctx["revenue"]["rows"] = rows
    assert forecasting.forecast_mrr(rows) is None
    out = analysis_tools.run_revenue_analysis(ctx, forecast_months=2)
    assert "mrr_forecast" not in out["charts"]
    assert "2026-02" in " ".join(out["facts"])
    before = analysis_tools.run_revenue_analysis(ctx, end_month="2026-01", forecast_months=1)
    chart = before["charts"]["mrr_forecast"]
    assert chart["observed"][-1]["label"] == "2026-01"
    assert chart["forecast"][0]["label"] == "2026-02"


def test_holt_tuning_uses_only_prior_observations(monkeypatch):
    rows = [{"month": f"2026-{i:02}", "mrr_cents": i * 100} for i in range(1, 10)]
    sizes = []
    tune = forecasting._tune_holt
    def recorded(values):
        sizes.append(len(values))
        return tune(values)
    monkeypatch.setattr(forecasting, "_tune_holt", recorded)
    fc = forecasting.forecast_mrr(rows)
    assert sizes == [5, 6, 7, 8, 9]
    assert fc["backtest_months"] == 4
