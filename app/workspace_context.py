"""Build a rich, verified context snapshot of a signed-in workspace."""
from __future__ import annotations

import math
import re
from decimal import Decimal

from app.accounts import tracked
from app.evidence import read_indexes, review_periods
from app.forecasting import missing_month
from app.scenarios import rounded_cents


def usd(cents: int) -> str:
    return f"${cents / 100:,.2f}".removesuffix(".00")


def compute_revenue_stats(rows: list[dict]) -> dict:
    if not rows:
        return {"rows": [], "months": [], "count": 0}
    values = [r["mrr_cents"] for r in rows]
    latest = rows[-1]
    peak = max(rows, key=lambda r: r["mrr_cents"])
    trough = min(rows, key=lambda r: r["mrr_cents"])
    avg_cents = rounded_cents(Decimal(sum(values)) / len(values))
    deltas = []
    has_gaps = False
    for prev, curr in zip(rows, rows[1:]):
        py, pm = map(int, prev["month"].split("-"))
        cy, cm = map(int, curr["month"].split("-"))
        month_span = (cy - py) * 12 + (cm - pm)
        gap_months = max(0, month_span - 1)
        if gap_months:
            has_gaps = True
        delta = curr["mrr_cents"] - prev["mrr_cents"]
        pct = float(round(Decimal(delta * 100) / prev["mrr_cents"], 2)) if prev["mrr_cents"] else None
        deltas.append({
            "from": prev["month"], "to": curr["month"],
            "delta_cents": delta, "delta_percent": pct,
            "gap_months": gap_months,
        })
    consecutive = [d for d in deltas if d["gap_months"] == 0]
    anomalies = []
    if len(consecutive) >= 3:
        raw = [d["delta_cents"] for d in consecutive]
        mean = sum(raw) / len(raw)
        var = sum((x - mean) ** 2 for x in raw) / len(raw)
        std = math.sqrt(var)
        for d in consecutive:
            if d["delta_cents"] < 0 or (std > 0 and abs(d["delta_cents"] - mean) >= 1.5 * std):
                anomalies.append(d)
    else:
        anomalies = [d for d in consecutive if d["delta_cents"] < 0]

    return {
        "rows": rows,
        "months": [r["month"] for r in rows],
        "count": len(rows),
        "first": rows[0],
        "latest": latest,
        "previous": rows[-2] if len(rows) >= 2 else None,
        "peak": peak,
        "trough": trough,
        "average_cents": avg_cents,
        "arr_cents": latest["mrr_cents"] * 12,
        "deltas": deltas,
        "has_gaps": has_gaps,
        "anomalies": anomalies,
    }


def linear_baseline_forecast(rows: list[dict], horizon: int = 3) -> dict | None:
    """Transparent OLS linear trend baseline with residual spread bands.

    Explicitly labeled as a statistical baseline (not XGBoost/causal forecast).
    Requires at least 3 monthly points.
    """
    n = len(rows)
    if n < 3 or horizon < 1 or missing_month(rows):
        return None
    horizon = min(horizon, 12)
    ys = [r["mrr_cents"] for r in rows]
    xs = list(range(n))
    mean_x = (n - 1) / 2
    mean_y = sum(ys) / n
    denom = sum((x - mean_x) ** 2 for x in xs)
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / denom if denom else 0.0
    intercept = mean_y - slope * mean_x
    residuals = [y - (intercept + slope * x) for x, y in zip(xs, ys)]
    sigma = math.sqrt(sum(r * r for r in residuals) / max(1, n - 2)) if n > 2 else 0.0

    last_year, last_month = map(int, rows[-1]["month"].split("-"))
    points = []
    for step in range(1, horizon + 1):
        month_idx = last_month + step - 1
        year = last_year + month_idx // 12
        month = month_idx % 12 + 1
        x = n - 1 + step
        mid = max(0, round(intercept + slope * x))
        spread = round(1.2816 * sigma * math.sqrt(1 + step / n))  # ~P10/P90 under normal residuals
        points.append({
            "month": f"{year:04d}-{month:02d}",
            "p10_cents": max(0, mid - spread),
            "p50_cents": mid,
            "p90_cents": mid + spread,
        })
    return {
        "method": "linear_trend_baseline",
        "monthly_slope_cents": round(slope),
        "points": points,
        "residual_std_cents": round(sigma),
        "xgb_ready": n >= 24,
    }


def extract_usage_percent(entry: dict) -> Decimal | None:
    """Extract a percentage rate from a usage-based competitor (e.g., '1% of MTR')."""
    if entry.get("pricing_model") != "usage_based":
        return None
    haystack = " ".join(str(entry.get(k) or "") for k in ("plan", "summary", "evidence"))
    match = re.search(r"(\d+(?:\.\d+)?)\s*%\s*of\s*(?:your\s+)?(?:gross\s+)?(?:monthly\s+tracked\s+revenue|mtr|mrr|revenue)",
                      haystack, re.I)
    if not match:
        return None
    pct = Decimal(match[1])
    return pct if 0 < pct <= 100 else None


def compute_implied_cost(entry: dict, mrr_cents: int) -> int | None:
    """Compute equivalent monthly USD cents for a usage-based % competitor at current MRR."""
    pct = extract_usage_percent(entry)
    if pct is None or mrr_cents <= 0:
        return None
    haystack = " ".join(str(entry.get(k) or "") for k in ("plan", "summary", "evidence"))
    free = re.search(r"(?:free|costs?\s+\$0).{0,40}?(?:up to|under|≤|<=)\s*\$?([\d,]+(?:\.\d+)?)", haystack, re.I)
    if free:
        threshold_cents = rounded_cents(Decimal(free[1].replace(",", "")) * 100)
        if mrr_cents <= threshold_cents:
            return 0
    return rounded_cents(Decimal(mrr_cents) * pct / 100)


def compute_review_stats(rows: list[dict]) -> dict:
    periods = review_periods(rows)
    total = sum(p["total"] for p in periods)
    negative = sum(p["negative"] for p in periods)
    topics: dict[str, int] = {}
    for p in periods:
        for topic, count in p["topics"].items():
            topics[topic] = topics.get(topic, 0) + count
    return {
        "periods": periods,
        "months": [p["month"] for p in periods],
        "total": total,
        "negative": negative,
        "negative_percent": round(100 * negative / total, 1) if total else 0.0,
        "topics": dict(sorted(topics.items(), key=lambda pair: pair[1], reverse=True)),
        "latest": periods[-1] if periods else None,
    }


def build_context(profile: dict, *, competitors: list[dict] | None = None,
                  records: dict | None = None) -> dict:
    """Assemble the complete verified workspace snapshot for planning and tools."""
    records = read_indexes(profile) if records is None else records
    competitors = tracked(profile) if competitors is None else competitors
    sources = {kind: value["source"] for kind, value in records.items()}
    rev_rows = records.get("revenue", {}).get("rows", [])
    review_rows = records.get("reviews", {}).get("rows", [])
    revenue = compute_revenue_stats(rev_rows)
    reviews = compute_review_stats(review_rows)
    listed_cents = int(profile.get("monthly_cents") or 0)
    latest_mrr = revenue["latest"]["mrr_cents"] if revenue["count"] else None
    implied_users = round(latest_mrr / listed_cents) if (latest_mrr is not None and listed_cents > 0) else None
    return {
        "company": profile["company"],
        "product": profile.get("product", ""),
        "audience": profile.get("audience", ""),
        "listed_price_cents": listed_cents,
        "sources": sources,
        "revenue": revenue,
        "reviews": reviews,
        "implied_customers": implied_users,
        "competitors": competitors,
        "summary_for_llm": {
            "company": profile["company"],
            "listed_monthly_price": usd(listed_cents) if listed_cents else None,
            "revenue_coverage": [revenue["months"][0], revenue["months"][-1]] if revenue["months"] else None,
            "latest_mrr": usd(latest_mrr) if latest_mrr is not None else None,
            "latest_mrr_month": revenue["latest"]["month"] if revenue["count"] else None,
            "previous_mrr": usd(revenue["previous"]["mrr_cents"]) if revenue.get("previous") else None,
            "estimated_customers_at_listed_price": implied_users,
            "review_coverage": [reviews["months"][0], reviews["months"][-1]] if reviews["months"] else None,
            "total_negative_reviews": reviews["negative"],
            "latest_month_negative_reviews": reviews["latest"]["negative"] if reviews["latest"] else 0,
            "latest_month_review_topics": reviews["latest"]["topics"] if reviews["latest"] else {},
            "competitors": [
                {
                    "name": c["name"],
                    "source": c["source"],
                    "pricing_model": c.get("pricing_model") or ("fixed_monthly" if "cents" in c else "unavailable"),
                    "price": usd(c["cents"]) + "/mo" if "cents" in c else (c.get("plan") or c.get("summary")),
                }
                for c in competitors
            ],
        },
    }
