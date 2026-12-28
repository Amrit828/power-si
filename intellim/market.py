"""One active watchlist per product context. Historical evidence stays in SQLite."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def context(state):
    profile = json.loads(
        state.get_state("saas_profile") or state.get_state("saas_product", "{}")
    )
    if not any(profile.get(k) for k in ("company", "website", "product")):
        return None
    return {
        "company": profile.get("company", ""),
        "website": profile.get("website", ""),
        "product": profile.get("product", ""),
        "customer_segments": profile.get("segments", [])[:20],
        "plan_names": sorted(profile.get("tiers", {}))[:20],
    }


def key(data):
    return (
        "discovery:"
        + hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    )


def identity(product):
    """Keep evidence stable across edits to segments and marketing copy."""
    product = product or {}
    name = product.get("company", "").casefold()
    site = product.get("website", "")
    if not name and not site and product.get("product"):
        return key(["", "", product["product"]])
    return key([name, site])


def current(state):
    data = context(state)
    if not data:
        return {"status": "manual", "competitors": []}
    return json.loads(
        state.get_state(key(data), '{"status":"pending","competitors":[]}')
    )


def manual(file):
    return json.loads((ROOT / file).read_text(encoding="utf8"))


def watches(record):
    if record["status"] == "manual":
        return manual("radar.json")
    return [
        {
            "name": rival["name"],
            "url": rival[kind],
            "kind": kind,
            "domain": rival["domain"],
        }
        for rival in record["competitors"]
        for kind in ("pricing", "changelog")
        if rival.get(kind)
    ]


def feeds(record):
    if record["status"] == "manual":
        return manual("feedback.json")
    return [
        {
            "company": item["name"],
            "query": item.get("query", item["domain"]),
            "context": item.get("title", "") + " " + item.get("reason", ""),
            "source": "hackernews",
        }
        for item in record["competitors"]
    ]


def scope(state):
    record = current(state)
    # Preserve legacy installations (including manually imported history) until
    # automatic monitoring has been used at least once.
    if record["status"] == "manual" and not state.get_state("discovery_used"):
        return None, None
    return {w["url"] for w in watches(record)}, {f["company"] for f in feeds(record)}
