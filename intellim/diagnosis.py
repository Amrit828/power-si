"""Decompose observed customer movements independently of review topics."""

import calendar
from datetime import date


def comparable(a, b, c):
    dates = [date.fromisoformat(day) for day in (a, b, c)]
    first, mid, end = dates
    if mid - first == end - mid:
        return True
    months = [d.year * 12 + d.month for d in dates]
    return months[2] - months[1] == months[1] - months[0] and (
        first.day == mid.day == end.day
        or all(d.day == calendar.monthrange(d.year, d.month)[1] for d in dates)
    )


def movement(counts, history):
    if not counts:
        return {"driver": "unknown", "detail": ""}
    if counts["after"] >= counts["before"]:
        return {"driver": "no_decline", "detail": "Check individual losses separately from overall growth."}
    if "lost" not in counts:
        return {"driver": "totals", "detail": (
            "Totals alone cannot separate fewer arrivals from more departures. "
            "Include complete account snapshots to distinguish them."
        )}
    idx = next((i for i, row in enumerate(history) if row["day"] == counts["end"]), 0)
    if idx < 2 or "lost" not in history[idx - 1]:
        return {"driver": "single_interval", "detail": (
            "One interval shows who became inactive. Add an earlier snapshot to see whether losses accelerated."
        )}
    opening, previous, current = history[idx - 2:idx + 1]
    if not comparable(opening["day"], previous["day"], current["day"]):
        return {"driver": "unequal_intervals", "detail": (
            "These periods have different lengths. Use comparable snapshots before interpreting a change in losses."
        )}
    fewer = previous["joined"] - current["joined"]
    more = current["lost"] - previous["lost"]
    driver = "persistent"
    if fewer > 0 and more > 0:
        driver = "mixed"
    elif fewer > 0 and fewer + more > 0:
        driver = "acquisition"
    elif more > 0 and fewer + more > 0:
        driver = "retention"
    detail = {
        "acquisition": "Fewer new or returning customers explain the slowdown.",
        "retention": "More customers stopped being active, outweighing gains.",
        "mixed": "Fewer arrivals and more departures both hurt growth.",
        "persistent": "The customer base is shrinking, but net losses did not worsen.",
    }[driver]
    detail += (
        f" Compared with the preceding period, arrivals went from {previous['joined']:,} to {current['joined']:,}"
        f" and departures from {previous['lost']:,} to {current['lost']:,}."
    )
    if opening["active"] and previous["active"]:
        old = previous["lost"] / opening["active"]
        new = current["lost"] / previous["active"]
        detail += f" The share of starting accounts lost went from {old:.1%} to {new:.1%}."
    return {
        "driver": driver, "detail": detail,
        "previous_start": opening["day"], "previous_end": previous["day"],
        "arrival_delta": -fewer, "departure_delta": more, "net_change_delta": -fewer - more,
    }


def review_evidence(rows, tags, topic):
    """Count reviews, never infer the number of people behind them."""
    groups = {}
    for outcome in ("left", "stayed"):
        subset = [labels for row, labels in zip(rows, tags) if row.get("outcome") == outcome]
        groups[outcome] = {"reviews": len(subset), "mentions": sum(topic in t for t in subset)}
    left, stayed = groups["left"], groups["stayed"]
    detail = ""
    if topic and (left["reviews"] or stayed["reviews"]):
        parts = [
            f"{g['mentions']} of {g['reviews']} reviews from accounts that {outcome}"
            for outcome, g in groups.items() if g["reviews"]
        ]
        detail = f"Mentions of {topic} appeared in " + " and ".join(parts) + "."
    contradicted = bool(
        topic and left["reviews"] and stayed["reviews"]
        and left["mentions"] * stayed["reviews"] <= stayed["mentions"] * left["reviews"]
    )
    if contradicted:
        detail += " This complaint was at least as common among reviews from accounts that stayed."
    return {**groups, "detail": detail, "contradicted": contradicted}
