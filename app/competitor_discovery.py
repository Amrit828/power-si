"""Multi-source competitor discovery (grounded web search + YC directory).

No hardcoded company lists. Discovers both established non-YC SaaS companies and
YC startups, validates real official domains, deduplicates by hostname, and lets
pricing_fetch capture verified pricing evidence.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict

from app.gemini import GeminiError
from app.pricing_fetch import _gemini_grounded_search, _openai_grounded_search, safe_https_url

SKIP_HOSTS = {
    "g2.com", "capterra.com", "softwareadvice.com", "getapp.com", "trustradius.com",
    "vendr.com", "wikipedia.org", "reddit.com", "youtube.com", "linkedin.com",
    "facebook.com", "twitter.com", "x.com", "medium.com", "forbes.com", "techcrunch.com",
    "ycombinator.com", "crunchbase.com", "producthunt.com", "github.com", "quora.com",
    "saasworthy.com", "crozdesk.com", "sourceforge.net", "alternative.to", "alternativeto.net",
}


class DiscoveredCompetitor(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    domain: str
    scope: str


class DiscoveredList(BaseModel):
    model_config = ConfigDict(extra="forbid")
    competitors: list[DiscoveredCompetitor]


def _clean_domain(raw: str) -> str | None:
    raw = (raw or "").strip().lower()
    if raw.startswith("http"):
        host = urlsplit(raw).hostname or ""
    else:
        host = raw.split("/")[0]
    host = host.removeprefix("www.").strip(".")
    if not host or not re.fullmatch(r"[a-z0-9.-]+[.][a-z]{2,}", host):
        return None
    if any(host == skip or host.endswith("." + skip) for skip in SKIP_HOSTS):
        return None
    return host


def discover_via_web_search(profile: dict, interpreter, *, limit: int = 5) -> list[dict]:
    """Use provider-grounded web search to find established non-YC competitors."""
    if not interpreter or not getattr(interpreter, "routes", None):
        return []
    company = profile["company"]
    query = (
        f"List {limit} established, direct commercial SaaS competitors (including well-known non-YC "
        f"companies) to a product doing: {profile['product']}. Target audience: {profile['audience']}. "
        f"Exclude {company} itself. Prefer companies with public official pricing pages."
    )
    summary_text = ""
    citations: list[dict] = []
    for provider, model, key in interpreter.routes:
        try:
            if provider == "openai":
                summary_text, citations = _openai_grounded_search(interpreter.client, model, key, query)
            else:
                summary_text, citations = _gemini_grounded_search(interpreter.client, model, key, query)
            if summary_text and citations:
                break
        except (httpx.HTTPError, KeyError, IndexError, ValueError):
            continue
    if not summary_text or not citations:
        return []

    # Only keep domains that are actually supported by returned web citations or clean official URLs.
    cited_hosts = set()
    cited_urls: dict[str, str] = {}
    for c in citations:
        title = (c.get("title") or "").lower()
        host = _clean_domain(c.get("url") or "")
        if host:
            cited_hosts.add(host)
            cited_urls.setdefault(host, c["url"])
        # Gemini redirect chunks put the real domain in web.title (e.g. "baremetrics.com").
        t_host = _clean_domain(title)
        if t_host:
            cited_hosts.add(t_host)
            cited_urls.setdefault(t_host, c["url"])

    try:
        parsed = interpreter.structured(
            "Extract up to " + str(limit) + " distinct SaaS competitors mentioned in this grounded "
            "search result. Return name, bare official domain (e.g. acme.com), and a concise scope. "
            "Never include review directories (G2, Capterra, Wikipedia) or " + company + ".",
            summary_text, DiscoveredList,
        )
    except GeminiError:
        return []

    self_name = company.casefold()
    results: list[dict] = []
    seen = set()
    for item in parsed.competitors:
        domain = _clean_domain(item.domain)
        if not domain or domain in seen or item.name.casefold() == self_name:
            continue
        # Require domain to appear in returned citation hosts OR be a reachable public HTTPS host.
        if domain not in cited_hosts and not safe_https_url(f"https://{domain}", domain, check_dns=True):
            continue
        seen.add(domain)
        results.append({
            "name": item.name.strip()[:80],
            "url": f"https://{domain}",
            "source": domain,
            "scope": item.scope.strip()[:200],
            "matches": ["web_search"],
            "citation": cited_urls.get(domain, f"https://{domain}"),
            "discovered_via": "web_search",
        })
        if len(results) >= limit:
            break
    return results
