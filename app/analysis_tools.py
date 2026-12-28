"""Composable, deterministic analysis tools grounded in workspace context."""
from __future__ import annotations

import math
import re
from decimal import Decimal
from statistics import median

from app.accounts import tracked
from app.evidence import chart, price_trace, tool
from app.forecasting import forecast_mrr, missing_month
from app.pricing_fetch import refresh_discovered
from app.radar import SOURCES, named_prices
from app.scenarios import rounded_cents
from app.workspace_context import compute_implied_cost, compute_revenue_stats, usd

MAX_AUTO_COMPETITORS = 5


def _filter_range(rows: list[dict], start: str | None, end: str | None) -> list[dict]:
    return [r for r in rows if (not start or r["month"] >= start) and (not end or r["month"] <= end)]


def run_revenue_analysis(ctx: dict, *, start_month: str | None = None, end_month: str | None = None,
                         include_anomalies: bool = False, forecast_months: int = 0) -> dict:
    all_rows = ctx["revenue"]["rows"]
    if not all_rows:
        return {"facts": ["No monthly revenue CSV is imported in this workspace."],
                "charts": {}, "assumptions": [], "trace": []}
    rows = _filter_range(all_rows, start_month, end_month)
    # Include the preceding month when looking at a single month so we can compute the MoM delta.
    if start_month and start_month == end_month and len(rows) == 1:
        prior = [r for r in all_rows if r["month"] < start_month]
        if prior:
            rows = prior[-1:] + rows
    if not rows:
        return {"facts": [f"No revenue observations cover {start_month or ''} to {end_month or ''}."],
                "charts": {}, "assumptions": [], "trace": []}
    stats = compute_revenue_stats(rows)
    facts: list[str] = []
    charts: dict = {}
    assumptions: list[str] = []
    trace = [tool("Revenue analyzer", f"Analyzed {stats['count']} monthly observations.")]

    first, last = stats["first"], stats["latest"]
    facts.append(f"MRR was {usd(last['mrr_cents'])} in {last['month']} (ARR run rate {usd(stats['arr_cents'])}).")
    if stats["previous"]:
        prev = stats["previous"]
        delta = last["mrr_cents"] - prev["mrr_cents"]
        pct = f" ({abs(delta) / prev['mrr_cents'] * 100:.2f}%)" if prev["mrr_cents"] else ""
        word = "fell" if delta < 0 else "rose" if delta > 0 else "stayed flat"
        facts.append(f"From {prev['month']} to {last['month']}, MRR {word}" + (f" by {usd(abs(delta))}{pct}." if delta else "."))
    if stats["count"] >= 3:
        net = last["mrr_cents"] - first["mrr_cents"]
        pct = f" ({abs(net) / first['mrr_cents'] * 100:.2f}%)" if first["mrr_cents"] else ""
        word = "grew" if net > 0 else "declined" if net < 0 else "was flat"
        facts.append(f"Across {first['month']} to {last['month']}, MRR {word}" + (f" by {usd(abs(net))}{pct}" if net else "") +
                     f", averaging {usd(stats['average_cents'])}/month (peak {usd(stats['peak']['mrr_cents'])} in {stats['peak']['month']}, "
                     f"low {usd(stats['trough']['mrr_cents'])} in {stats['trough']['month']}).")
    missing = missing_month(rows)
    if missing:
        facts.append(f"Monthly history has gaps starting at {missing}. Averages use observed months only. Monthly anomaly checks are paused.")
    elif include_anomalies and stats["anomalies"]:
        notable = sorted(stats["anomalies"], key=lambda d: d["delta_cents"])[:3]
        parts = [f"{d['to']} ({usd(d['delta_cents'])}, {d['delta_percent']:+g}%)" if d["delta_percent"] is not None
                 else f"{d['to']} ({usd(d['delta_cents'])})" for d in notable]
        facts.append("Notable drops or unusual monthly swings: " + ", ".join(parts) + ".")
    elif include_anomalies and stats["count"] >= 3:
        facts.append("No negative monthly drops or unusual swings were detected in this range.")

    anomaly_months = {} if missing else {d["to"]: d["delta_cents"] for d in stats["anomalies"]}
    charts["mrr_history"] = {
        "id": "mrr_history",
        "label": "Monthly recurring revenue & drop anomalies",
        "unit": "usd_cents",
        "kind": "line_anomaly",
        "points": [
            {
                "label": r["month"],
                "value": r["mrr_cents"],
                "anomaly": r["month"] in anomaly_months and anomaly_months[r["month"]] < 0,
                "delta": anomaly_months.get(r["month"]),
            }
            for r in rows
        ],
    }

    if forecast_months > 0:
        training = _filter_range(all_rows, None, end_month)
        gap = missing_month(training)
        fc = forecast_mrr(training, review_periods=ctx["reviews"]["periods"], horizon=forecast_months)
        if fc:
            end_pt = fc["points"][-1]
            mae_parts = [f"{k}: {usd(v)}" for k, v in fc["backtest_mae_cents"].items() if v is not None]
            mae_note = f" Backtest MAE — {', '.join(mae_parts)}." if mae_parts else ""
            facts.append(
                f"Forecast using {fc['method']} ({len(fc['points'])} months ahead, {end_pt['month']}): "
                f"P50 {usd(end_pt['p50_cents'])} (P10 {usd(end_pt['p10_cents'])} to P90 {usd(end_pt['p90_cents'])}, "
                f"avg change {usd(fc['monthly_slope_cents'])}/mo).{mae_note}"
            )
            xgb_note = {
                "active": "XGBoost quantile model trained & compared via walk-forward validation.",
                "needs_24_months": f"Only {len(training)} months available. XGBoost needs at least 24.",
                "install_xgboost": "Install optional `xgboost` package to compare quantile boosted trees against statistical baselines.",
            }[fc["xgb_status"]]
            validation = (f"Compared one-step errors on {fc['backtest_months']} held-out months."
                          if fc["backtest_months"] else "Too little history for a backtest. Using a provisional trend.")
            assumptions.append(f"{validation} The forecast range is an estimate with unverified coverage. {xgb_note}")
            charts["mrr_forecast"] = {
                "id": "mrr_forecast",
                "label": f"MRR forecast ({fc['method']} · P10–P90 band)",
                "unit": "usd_cents",
                "kind": "forecast_band",
                "observed": [{"label": r["month"], "value": r["mrr_cents"]} for r in training[-8:]],
                "forecast": [
                    {"label": p["month"], "p10": p["p10_cents"], "p50": p["p50_cents"], "p90": p["p90_cents"]}
                    for p in fc["points"]
                ],
                "points": [{"label": r["month"], "value": r["mrr_cents"]} for r in training[-6:]] +
                          [{"label": p["month"] + " (P50)", "value": p["p50_cents"]} for p in fc["points"]],
            }
            trace.append(tool("Walk-forward forecaster", f"{fc['method']} · {validation}"))
        elif gap:
            facts.append(f"Forecast paused. Add the missing MRR observation for {gap} and any other gaps before forecasting.")
        else:
            facts.append("At least 3 monthly revenue rows are required to compute a baseline forecast.")

    return {"facts": facts, "charts": charts, "assumptions": assumptions, "trace": trace}


PSYCHOLOGY_BY_TOPIC = {
    "reliability": (
        "Broken trust & workflow disruption",
        "bugs, crashes, or slowness erode confidence in data accuracy and create anxiety about relying on the product",
    ),
    "pricing": (
        "Perceived value mismatch & price anchoring",
        "when product friction rises or free rivals exist, the plan starts feeling unfair relative to perceived value",
    ),
    "support": (
        "Feeling unheard & abandonment friction",
        "slow or unresolved help during an issue amplifies frustration and accelerates switching intent",
    ),
    "other": (
        "Unmet expectations or unclear value",
        "feedback falls outside standard themes; short customer interviews are needed to uncover the exact driver",
    ),
}


def run_review_analysis(ctx: dict, *, start_month: str | None = None, end_month: str | None = None,
                        include_psychology: bool = False) -> dict:
    all_periods = ctx["reviews"]["periods"]
    if not all_periods:
        return {"facts": ["No customer reviews CSV is imported in this workspace."],
                "charts": {}, "assumptions": [], "trace": [], "hypotheses": []}
    periods = _filter_range(all_periods, start_month, end_month)
    if not periods:
        return {"facts": [f"No uploaded reviews cover {start_month or ''} to {end_month or ''}."],
                "charts": {}, "assumptions": [], "trace": [], "hypotheses": []}
    last = periods[-1]
    facts = [
        f"In {last['month']}, {last['negative']} of {last['total']} reviews were classified negative ({last['negative_percent']:g}%)."
    ]
    if len(periods) > 1:
        first = periods[0]
        facts.append(f"Earlier in {first['month']}, {first['negative']} of {first['total']} reviews were negative ({first['negative_percent']:g}%).")
    ranked = sorted(last["topics"].items(), key=lambda pair: pair[1], reverse=True) if last["topics"] else []
    if ranked:
        breakdown = ", ".join(f"{name} ({count})" for name, count in ranked)
        facts.append(f"Negative review themes in {last['month']}: {breakdown}.")
    facts.append(f"Across all imported reviews, {ctx['reviews']['negative']} of {ctx['reviews']['total']} were negative.")

    hypotheses: list[str] = []
    assumptions = ["Review sentiment and topics are classified by star ratings and keywords (no raw review text sent to models)."]
    if include_psychology and ranked:
        total_neg = last["negative"]
        for topic, count in ranked:
            title, desc = PSYCHOLOGY_BY_TOPIC.get(topic, PSYCHOLOGY_BY_TOPIC["other"])
            hypotheses.append(
                f"{title} ({count} of {total_neg} negative reviews in {last['month']}, '{topic}'): {desc}."
            )
        assumptions.append(
            "Psychological factors are labeled hypotheses derived from complaint themes, not proven causal findings."
        )

    charts = {
        "review_sentiment": chart("review_sentiment", periods,
                                  "Share of reviews classified negative", "percent", "negative_percent"),
    }
    topic_totals: dict[str, int] = {}
    for p in periods:
        for t, c in p["topics"].items():
            topic_totals[t] = topic_totals.get(t, 0) + c
    if topic_totals:
        ranked_topics = sorted(topic_totals.items(), key=lambda pair: pair[1], reverse=True)
        charts["review_topics"] = {
            "id": "review_topics",
            "label": "Negative review breakdown by theme",
            "unit": "count",
            "kind": "topic_bars",
            "points": [{"label": name.title(), "value": count} for name, count in ranked_topics],
        }
    return {
        "facts": facts,
        "hypotheses": hypotheses,
        "charts": charts,
        "assumptions": assumptions,
        "trace": [tool("Review sentiment", f"Aggregated {len(periods)} month(s) of classified reviews.")],
    }


def _match_competitors(entries: list[dict], requested: list[str] | None, question: str) -> list[dict]:
    if requested:
        keys = {name.casefold().strip() for name in requested if name.strip()}
        matched = [e for e in entries if e["name"].casefold() in keys or e["source"].casefold() in keys
                   or any(k in e["name"].casefold() or k in e["source"].casefold() for k in keys)]
        return matched
    named = named_prices(question, entries)
    if named:
        return named
    return entries[:MAX_AUTO_COMPETITORS]


def run_competitor_analysis(ctx: dict, profile: dict, *, interpreter=None,
                            requested: list[str] | None = None, question: str = "",
                            auto_fetch: bool = True, recommend_discounts: bool = False,
                            asks_service_quality: bool = False) -> dict:
    """Pull verified online pricing for competitors, analyze positioning, and optionally suggest targeted discounts."""
    entries = list(ctx["competitors"])
    trace = []
    # Automatically pull online data for unpriced tracked competitors (up to MAX_AUTO_COMPETITORS).
    if auto_fetch and entries:
        missing = [
            e for e in entries[:MAX_AUTO_COMPETITORS]
            if e["source"] not in SOURCES
            and "cents" not in e
            and e.get("pricing_model") not in ("usage_based", "custom_quote", "performance_based")
        ]
        if missing:
            fetched = refresh_discovered(missing, interpreter=interpreter)
            trace.append(tool(
                "Auto online pricing radar",
                f"Checked {len(missing)} competitor(s) online · verified {fetched['updated']}",
                "completed" if fetched["updated"] else "partial",
            ))
            if fetched["updated"]:
                entries = tracked(profile)
                ctx["competitors"] = entries

    selected = _match_competitors(entries, requested, question) if requested or named_prices(question, entries) else entries
    if not selected:
        return {
            "facts": ["No tracked competitors matched your request. Use Scan for competitors to discover candidates."],
            "competitors": [], "charts": {}, "assumptions": [], "trace": trace, "recommendations": [],
        }

    latest_mrr = ctx["revenue"]["latest"]["mrr_cents"] if ctx["revenue"]["count"] else 0
    listed_cents = ctx["listed_price_cents"]
    facts: list[str] = [f"Your workspace's listed plan is {usd(listed_cents)}/month."]
    assumptions = ["Competitor plans differ in features and packaging; direct price gaps should be weighed against scope."]
    priced_points = [{"label": "Our listed plan", "value": listed_cents}]
    paid_fixed: list[dict] = []
    free_tiers: list[dict] = []
    comp_facts: list[str] = []

    for entry in selected:
        if "cents" in entry:
            if entry["cents"] > 0:
                paid_fixed.append(entry)
            else:
                free_tiers.append(entry)
            origin = ("user-reported" if entry.get("verification") == "user reported"
                      else "verified web source" if entry.get("verification") == "verified web source"
                      else "official pricing page")
            plan_label = entry.get("plan") or "Listed plan"
            comp_facts.append(f"{entry['name']} ({plan_label}): {usd(entry['cents'])}/month ({origin}, {entry['observed_at'][:10]}).")
            priced_points.append({"label": f"{entry['name']} · {plan_label}", "value": entry["cents"]})
            if entry.get("previous") and entry["previous"].get("cents") is not None and re.search(
                    r"change|cut|increase|previous|before|history", question, re.I):
                prev = entry["previous"]
                comp_facts.append(f"Prior captured price for {entry['name']} was {usd(prev['cents'])}/month on {prev['observed_at'][:10]}.")
            trace.extend(price_trace([entry]))
        elif entry.get("pricing_model") == "usage_based":
            implied = compute_implied_cost(entry, latest_mrr) if latest_mrr else None
            detail = entry.get("plan") or entry.get("summary") or "Usage-based pricing"
            if implied is not None:
                comp_facts.append(f"{entry['name']}: {detail} — equivalent to ~{usd(implied)}/month at your current {usd(latest_mrr)} MRR.")
                priced_points.append({"label": f"{entry['name']} (implied at MRR)", "value": implied})
                assumptions.append(f"{entry['name']} equivalent cost assumes your full {usd(latest_mrr)} MRR counts toward its usage fee.")
            else:
                comp_facts.append(f"{entry['name']}: {detail} (official pricing page, {entry['observed_at'][:10]}).")
            trace.extend(price_trace([entry]))
        elif entry.get("pricing_model") in ("custom_quote", "performance_based"):
            label = entry["pricing_model"].replace("_", " ")
            detail = entry.get("plan") or entry.get("summary") or label
            comp_facts.append(f"{entry['name']}: {detail} ({label}, checked {entry['observed_at'][:10]}).")
            trace.extend(price_trace([entry]))
        else:
            comp_facts.append(f"{entry['name']} has no public pricing saved in this workspace (blocked or unparseable).")
            trace.append(tool("Competitor directory", entry.get("citation", entry["url"])))

    # Add computed positioning statistics for paid fixed-price competitors.
    if paid_fixed and listed_cents > 0:
        paid_vals = sorted(e["cents"] for e in paid_fixed)
        min_e = min(paid_fixed, key=lambda e: e["cents"])
        max_e = max(paid_fixed, key=lambda e: e["cents"])
        med_cents = rounded_cents(Decimal(str(median(paid_vals))))
        above_us = [e for e in paid_fixed if e["cents"] > listed_cents]
        below_us = [e for e in paid_fixed if e["cents"] < listed_cents]
        pos_parts = [f"Paid fixed-price range: {usd(min_e['cents'])}–{usd(max_e['cents'])}/month (median {usd(med_cents)}/month)."]
        if below_us:
            nearest = max(below_us, key=lambda e: e["cents"])
            diff = listed_cents - nearest["cents"]
            pos_parts.append(f"You are {usd(diff)}/month above {nearest['name']} ({usd(nearest['cents'])}/month).")
        if above_us:
            cheapest_above = min(above_us, key=lambda e: e["cents"])
            pct_below = round(100 * (cheapest_above["cents"] - listed_cents) / cheapest_above["cents"])
            pos_parts.append(f"You are {pct_below}% cheaper than {cheapest_above['name']} ({usd(cheapest_above['cents'])}/month).")
        outliers = [e for e in paid_fixed if e["cents"] >= listed_cents * 5]
        if outliers:
            out_names = ", ".join(f"{e['name']} ({usd(e['cents'])}/mo)" for e in outliers)
            pos_parts.append(f"Outlier alert: {out_names} is 5x+ your listed price and may be an adjacent enterprise tier rather than a direct peer.")
        facts.append(" ".join(pos_parts))
    facts.extend(comp_facts)

    service_notes: list[str] = []
    if asks_service_quality:
        service_notes.append(
            "Cannot verify whether competitors offer better services yet: this workspace only captures "
            "published prices and short scope blurbs (no rival feature matrices, uptime/SLAs, or competitor reviews)."
        )
        service_notes.append(
            "What can be compared now: on price alone, your plan is competitive against captured fixed-price peers. "
            "To compare service quality directly, upload competitor review data or feature checklists."
        )

    charts: dict = {}
    if len(priced_points) > 1:
        charts["competitor_prices"] = {
            "id": "competitor_prices",
            "label": "Competitor pricing vs. our listed plan (USD/mo)",
            "unit": "usd_cents",
            "kind": "benchmark_bar",
            "reference_cents": listed_cents,
            "reference_label": f"Our plan ({usd(listed_cents)}/mo)",
            "points": priced_points,
        }

    recommendations: list[str] = []
    if recommend_discounts and not (0 < listed_cents <= latest_mrr):
        facts.append("Enter positive MRR covering at least one listed plan before comparing discounts.")
    elif recommend_discounts:
        cohort = min(10, latest_mrr // listed_cents)
        cohort_label = f"{cohort} hypothetical renewals"
        blanket_10_cost = rounded_cents(Decimal(latest_mrr) * Decimal("0.10"))

        below_us = [e for e in paid_fixed if e["cents"] < listed_cents]
        if below_us:
            nearest = max(below_us, key=lambda e: e["cents"])
            gap = listed_cents - nearest["cents"]
            pct = float(round(Decimal(gap * 100) / listed_cents, 1))
            cohort_cost = gap * cohort
            recommendations.append(
                f"Option 1 — Price-match {nearest['name']} ({pct:g}% off → {usd(nearest['cents'])}/mo): "
                f"offer only to price-objecting prospects or renewals. Cost: {usd(gap)}/user/mo "
                f"({usd(cohort_cost)}/mo for {cohort_label}, vs {usd(blanket_10_cost)}/mo for a blanket 10% cut)."
            )

        save_per_user = rounded_cents(Decimal(listed_cents) * Decimal("0.10"))
        save_price = listed_cents - save_per_user
        save_cohort_cost = save_per_user * cohort
        churn_risk = listed_cents * cohort
        be_users = math.ceil(save_cohort_cost / listed_cents) if listed_cents else cohort
        recommendations.append(
            f"Option 2 — Targeted 10% retention save (→ {usd(save_price)}/mo, 3–6 months): "
            f"limit to {cohort_label} instead of a blanket discount. Cost: {usd(save_cohort_cost)}/mo "
            f"(vs {usd(churn_risk)}/mo churn risk and {usd(blanket_10_cost)}/mo for a blanket 10% cut). "
            f"If all renew, this matches or beats full-price revenue when at least {be_users} of {cohort} would otherwise leave."
        )

        annual_eff = rounded_cents(Decimal(listed_cents) * Decimal("0.85"))
        annual_upfront = annual_eff * 12
        recommendations.append(
            f"Option 3 — Annual prepay incentive (15% off → {usd(annual_eff)}/mo effective, {usd(annual_upfront)} upfront/year): "
            "collects a year upfront if customers accept. Renewal after the year is uncertain."
        )

        if free_tiers:
            names = ", ".join(e["name"] for e in free_tiers)
            recommendations.append(
                f"Free-tier note ({names}): do not discount existing paid plans to $0; "
                "use a limited starter/trial tier strictly for micro-team acquisition."
            )

        recommendations.extend(_review_topic_warning(ctx, discount_requested=True))
        assumptions.append(
            f"Illustration using up to ten renewals at {usd(listed_cents)}/month. Review counts do not identify paying accounts."
        )

        if latest_mrr:
            charts["discount_options"] = {
                "id": "discount_options",
                "label": f"Monthly MRR: targeted vs. blanket discount ({cohort} users)",
                "unit": "usd_cents",
                "kind": "delta_bar",
                "baseline_cents": latest_mrr,
                "points": [
                    {"label": "Current MRR", "value": latest_mrr, "delta": 0},
                    {"label": f"Targeted 10% ({cohort} users)", "value": max(0, latest_mrr - save_cohort_cost), "delta": -save_cohort_cost},
                    {"label": f"All {cohort} churn", "value": max(0, latest_mrr - churn_risk), "delta": -churn_risk},
                    {"label": "Blanket 10% (everyone)", "value": max(0, latest_mrr - blanket_10_cost), "delta": -blanket_10_cost},
                ],
            }

    return {
        "facts": facts,
        "recommendations": recommendations,
        "service_notes": service_notes,
        "competitors": selected,
        "charts": charts,
        "assumptions": assumptions,
        "trace": trace,
    }


def _review_topic_warning(ctx: dict, *, discount_requested: bool) -> list[str]:
    latest = ctx["reviews"]["latest"]
    if not discount_requested or not latest or not latest["topics"]:
        return []
    total_neg = latest["negative"]
    pricing_neg = latest["topics"].get("pricing", 0)
    top_topic, top_count = max(latest["topics"].items(), key=lambda pair: pair[1])
    if top_topic != "pricing" and total_neg >= 2:
        return [
            f"Context check from {latest['month']} reviews: {top_count} of {total_neg} negative reviews cite "
            f"{top_topic}, while only {pricing_neg} cite pricing. A discount alone may not resolve {top_topic}-driven churn."
        ]
    return []


def run_cohort_scenario(
    ctx: dict,
    *,
    user_count: int | None = None,
    use_negative_review_users: bool = False,
    discount_percent: float | None = None,
    price_change_percent: float | None = None,
    churn_count: int | None = None,
    match_competitor: str | None = None,
    billing: str = "monthly",
    adoption_percent: float | None = None,
) -> dict:
    """General Decimal scenario engine for targeted discounts, price changes, churn & annual offers."""
    rev = ctx["revenue"]
    if not rev["count"]:
        return {"facts": ["Import monthly revenue before running a revenue scenario."],
                "charts": {}, "assumptions": [], "competitors": [], "trace": []}
    base_mrr = rev["latest"]["mrr_cents"]
    month = rev["latest"]["month"]
    unit_price = ctx["listed_price_cents"]
    if unit_price <= 0:
        return {"facts": ["Set a listed monthly plan price in your workspace profile to model per-user changes."],
                "charts": {}, "assumptions": [], "competitors": [], "trace": []}

    def blocked(message):
        return {"facts": [message], "charts": {}, "assumptions": [], "competitors": [],
                "blocked": True, "trace": [tool("Scenario checks", message, "needs_input")]}

    if base_mrr <= 0:
        return blocked(f"MRR for {month} is zero. Enter a positive revenue baseline before modeling paid accounts.")
    est_users = base_mrr // unit_price
    facts: list[str] = []
    assumptions: list[str] = []
    charts: dict = {}
    competitors_used: list[dict] = []
    trace = [tool("Cohort scenario engine", "Computed exact USD scenarios using Decimal math.")]
    cohort = user_count
    if cohort is None and use_negative_review_users:
        return blocked("Reviews can repeat or come from free users. Specify the number of paying accounts to model.")
    if adoption_percent is not None and billing != "annual":
        return blocked("Specify a paying account count for a targeted monthly offer. Adoption percentages apply to annual offers.")
    if adoption_percent is not None and (not 0 <= adoption_percent <= 100 or cohort is not None):
        return blocked("Give either an account count or an adoption percentage between 0 and 100.")
    if sum(x is not None for x in (discount_percent, churn_count, match_competitor, price_change_percent)) > 1:
        return blocked("Model one change at a time so the revenue impact is unambiguous.")
    if discount_percent is not None and not 0 <= discount_percent <= 100:
        return blocked("Choose a discount between 0% and 100%.")
    for size in (cohort, churn_count):
        if size is not None and (size < 0 or size > est_users):
            return blocked(f"At {usd(unit_price)} per account, {usd(base_mrr)} MRR supports at most "
                           f"{est_users} full-price accounts. Check the count or plan price.")
    if cohort == 0:
        return blocked("Choose at least one paying account for the offer.")

    # Case A: Match a competitor's published monthly price.
    if match_competitor:
        if est_users == 0:
            return blocked("Listed plan price exceeds total MRR. Verify the monthly price before matching a competitor.")
        matched = _match_competitors(ctx["competitors"], [match_competitor], match_competitor)
        priced = [e for e in matched if "cents" in e]
        if len(priced) > 1:
            return blocked("Several prices match that name. Specify one competitor and plan.")
        if not priced:
            return {"facts": [f"No fixed monthly USD price is captured for {match_competitor} to match."],
                    "charts": {}, "assumptions": [], "competitors": matched, "trace": trace}
        rival = priced[0]
        competitors_used.append(rival)
        target_users = cohort if cohort is not None else est_users
        delta = (rival["cents"] - unit_price) * target_users
        new_mrr = max(0, base_mrr + delta)
        scope = f"{target_users} users" if cohort is not None else f"all ~{est_users} estimated users"
        facts.append(
            f"Starting from {month} MRR of {usd(base_mrr)}, matching {rival['name']}'s {usd(rival['cents'])}/month "
            f"for {scope} (vs your {usd(unit_price)}/month) shifts MRR to {usd(new_mrr)} ({usd(delta)})."
        )
        assumptions.append(f"Assumes each affected user pays your listed {usd(unit_price)}/month plan with no change in customer count.")
        charts["scenario"] = {
            "id": "scenario", "label": f"MRR matching {rival['name']}", "unit": "usd_cents", "kind": "bar",
            "points": [{"label": "Current MRR", "value": base_mrr}, {"label": f"Match {rival['name']}", "value": new_mrr}],
        }
        trace.extend(price_trace([rival]))
        return {"facts": facts, "charts": charts, "assumptions": assumptions,
                "competitors": competitors_used, "trace": trace}

    # Case B: Targeted or blanket discount (monthly or annual).
    if discount_percent is not None and 0 <= discount_percent <= 100:
        disc_dec = Decimal(str(discount_percent)) / 100
        if billing == "annual":
            if adoption_percent is None and cohort is None:
                adoption_percent = 25.0
                assumptions.append("Assumed 25% of customers switch to annual billing (no share was specified).")
            switched_mrr = (Decimal(cohort * unit_price) if cohort is not None
                            else Decimal(base_mrr) * Decimal(str(adoption_percent)) / 100)
            switched_mrr = min(switched_mrr, Decimal(base_mrr))
            annual_mrr = rounded_cents(Decimal(base_mrr) - switched_mrr * disc_dec)
            immediate_cash = rounded_cents(Decimal(base_mrr) - switched_mrr + switched_mrr * (1 - disc_dec) * 12)
            label = f"{cohort} users" if cohort is not None else f"{adoption_percent:g}% of MRR"
            facts.append(
                f"Starting from {month} MRR of {usd(base_mrr)}, an annual offer at {discount_percent:g}% off for {label} "
                f"produces {usd(annual_mrr)} MRR ({usd(annual_mrr - base_mrr)}) and {usd(immediate_cash)} immediate cash collected."
            )
            assumptions.append("Assumes full upfront annual payment and no change in total active customers.")
            charts["scenario"] = {
                "id": "scenario", "label": "Annual offer MRR vs current", "unit": "usd_cents", "kind": "bar",
                "points": [{"label": "Current MRR", "value": base_mrr}, {"label": "Annual offer MRR", "value": annual_mrr}],
            }
            charts["scenario_cash"] = {
                "id": "scenario_cash", "label": "Immediate cash collected", "unit": "usd_cents", "kind": "bar",
                "points": [{"label": "Monthly billing", "value": base_mrr}, {"label": "With annual offer", "value": immediate_cash}],
            }
            facts.extend(_review_topic_warning(ctx, discount_requested=True))
            return {"facts": facts, "charts": charts, "assumptions": assumptions,
                    "competitors": [], "trace": trace}

        # Monthly billing discount (targeted cohort if cohort given, else whole MRR).
        if cohort is not None:
            cohort_mrr = cohort * unit_price
            cost_cents = rounded_cents(Decimal(cohort_mrr) * disc_dec)
            discounted_mrr = max(0, base_mrr - cost_cents)
            churn_all_mrr = max(0, base_mrr - cohort_mrr)
            net_saved = discounted_mrr - churn_all_mrr
            break_even = (cost_cents + unit_price - 1) // unit_price
            facts.append(
                f"Starting from {month} MRR of {usd(base_mrr)}, giving {discount_percent:g}% off to {cohort} users "
                f"(at {usd(unit_price)}/month each, {usd(cohort_mrr)}/month at risk) costs {usd(cost_cents)}/month "
                f"({cost_cents / base_mrr * 100:.2f}% of MRR), leaving {usd(discounted_mrr)}/month if all {cohort} stay."
            )
            facts.append(
                f"If all {cohort} churn instead, MRR drops to {usd(churn_all_mrr)} (-{usd(cohort_mrr)}/month). "
                f"Keeping all {cohort} saves {usd(net_saved)}/month vs full churn. If all accept and stay, "
                f"the offer breaks even when {break_even} would otherwise have left at full price."
            )
            assumptions.append(
                f"Assumes each of the {cohort} users pays your listed {usd(unit_price)}/month plan "
                "(no per-account billing CSV was uploaded to verify individual tiers)."
            )
            charts["scenario"] = {
                "id": "scenario", "label": f"Targeted {discount_percent:g}% discount ({cohort} users)",
                "unit": "usd_cents", "kind": "delta_bar", "baseline_cents": base_mrr,
                "points": [
                    {"label": "Current MRR", "value": base_mrr, "delta": 0},
                    {"label": f"Give {discount_percent:g}% off (all stay)", "value": discounted_mrr, "delta": discounted_mrr - base_mrr},
                    {"label": f"No discount (all {cohort} churn)", "value": churn_all_mrr, "delta": churn_all_mrr - base_mrr},
                ],
            }
            facts.extend(_review_topic_warning(ctx, discount_requested=True))
            return {"facts": facts, "charts": charts, "assumptions": assumptions,
                    "competitors": [], "trace": trace}

        # Blanket monthly discount.
        new_mrr = rounded_cents(Decimal(base_mrr) * (1 - disc_dec))
        facts.append(
            f"A blanket {discount_percent:g}% monthly discount from {month} MRR of {usd(base_mrr)} "
            f"reduces MRR to {usd(new_mrr)} (-{usd(base_mrr - new_mrr)}/month)."
        )
        assumptions.append("Applies the discount uniformly across all MRR with no customer count change.")
        charts["scenario"] = {
            "id": "scenario", "label": "Blanket discount impact", "unit": "usd_cents", "kind": "bar",
            "points": [{"label": "Current MRR", "value": base_mrr}, {"label": f"{discount_percent:g}% off", "value": new_mrr}],
        }
        return {"facts": facts, "charts": charts, "assumptions": assumptions, "competitors": [], "trace": trace}

    # Case C: Price increase (or decrease) with break-even churn tolerance.
    if price_change_percent is not None and -90 <= price_change_percent <= 500:
        change = Decimal(str(price_change_percent)) / 100
        new_unit = rounded_cents(Decimal(unit_price) * (1 + change))
        new_mrr = (base_mrr + (new_unit - unit_price) * cohort if cohort is not None
                   else rounded_cents(Decimal(base_mrr) * (1 + change)))
        if cohort is not None:
            facts.append(f"Changing the price for {cohort} accounts from {usd(unit_price)} to {usd(new_unit)} "
                         f"moves MRR from {usd(base_mrr)} to {usd(new_mrr)} if all stay.")
        elif new_unit > 0 and change > 0 and est_users > 0:
            max_loss = min(est_users, (new_mrr - base_mrr) // new_unit)
            facts.append(
                f"Starting from {month} MRR of {usd(base_mrr)} (~{est_users} users at {usd(unit_price)}/month), "
                f"a {price_change_percent:g}% price increase raises the plan to {usd(new_unit)}/month and MRR to "
                f"{usd(new_mrr)} if nobody leaves. Break-even: you can afford to lose up to {max_loss} users "
                f"({max_loss / est_users * 100:.1f}%) before MRR drops below {usd(base_mrr)}."
            )
        else:
            facts.append(
                f"A {price_change_percent:g}% price change shifts the listed plan from {usd(unit_price)} to "
                f"{usd(new_unit)}/month and MRR from {usd(base_mrr)} to {usd(new_mrr)} (assuming constant users)."
            )
        assumptions.append(f"Uses listed plan price of {usd(unit_price)}/month and ~{est_users} estimated users.")
        charts["scenario"] = {
            "id": "scenario", "label": f"MRR with {price_change_percent:+g}% price change",
            "unit": "usd_cents", "kind": "delta_bar", "baseline_cents": base_mrr,
            "points": [
                {"label": "Current MRR", "value": base_mrr, "delta": 0},
                {"label": "Adjusted MRR", "value": new_mrr, "delta": new_mrr - base_mrr},
            ],
        }
        return {"facts": facts, "charts": charts, "assumptions": assumptions, "competitors": [], "trace": trace}

    # Case D: Direct churn / retention count impact.
    if churn_count is not None and churn_count >= 0:
        loss = churn_count * unit_price
        after = max(0, base_mrr - loss)
        facts.append(
            f"Losing {churn_count} users at {usd(unit_price)}/month costs {usd(loss)}/month "
            f"({loss / base_mrr * 100:.2f}% of {month} MRR), lowering MRR from {usd(base_mrr)} to {usd(after)}."
        )
        assumptions.append(f"Assumes each departing user pays your listed {usd(unit_price)}/month plan.")
        charts["scenario"] = {
            "id": "scenario", "label": f"MRR if {churn_count} users churn",
            "unit": "usd_cents", "kind": "delta_bar", "baseline_cents": base_mrr,
            "points": [
                {"label": "Current MRR", "value": base_mrr, "delta": 0},
                {"label": f"After -{churn_count} users", "value": after, "delta": after - base_mrr},
            ],
        }
        return {"facts": facts, "charts": charts, "assumptions": assumptions, "competitors": [], "trace": trace}

    return {"facts": ["Specify a discount %, price change %, churn count, or competitor to simulate."],
            "charts": {}, "assumptions": [], "competitors": [], "trace": trace}


def run_mrr_percent_scenario(ctx: dict, change_basis_points: int) -> dict:
    if not ctx["revenue"]["count"]:
        return {"facts": ["Import monthly revenue before running an MRR percentage scenario."],
                "charts": {}, "assumptions": [], "trace": []}
    if not -10000 <= change_basis_points <= 100000:
        return {"facts": ["Specify an MRR percentage change between -100% and +1,000%."],
                "charts": {}, "assumptions": [], "trace": []}
    latest = ctx["revenue"]["latest"]
    projected = rounded_cents(Decimal(latest["mrr_cents"]) * (10000 + change_basis_points) / 10000)
    direction = "decrease" if change_basis_points < 0 else "increase"
    return {
        "facts": [
            f"Starting from {latest['month']} MRR of {usd(latest['mrr_cents'])}, an assumed "
            f"{abs(change_basis_points) / 100:g}% {direction} would produce {usd(projected)} in MRR."
        ],
        "charts": {
            "scenario": {
                "id": "scenario", "label": "Observed and hypothetical MRR", "unit": "usd_cents",
                "kind": "delta_bar", "baseline_cents": latest["mrr_cents"],
                "points": [
                    {"label": "Observed", "value": latest["mrr_cents"], "delta": 0},
                    {"label": "Hypothetical", "value": projected, "delta": projected - latest["mrr_cents"]},
                ],
            }
        },
        "assumptions": ["Applies the stated percentage directly to the latest observed monthly MRR."],
        "trace": [tool("MRR scenario calculator", f"Applied {change_basis_points / 100:+g}% to {latest['month']} MRR.")],
    }
