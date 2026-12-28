"""Pin vendor repositories explicitly. Never ask a model to choose request URLs."""

import json
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import httpx

from intellim import analyst, public_web


def repository(domain):
    # An operator checks the vendor link before adding a mapping.
    for pair in analyst.setting("INTELLIM_RELEASE_REPOS").split(","):
        host, _, repo = pair.strip().partition("=")
        if host == domain and re.fullmatch(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}", repo):
            return repo
    return None


def get_json(path):
    with httpx.stream(
        "GET", "https://api.github.com/repos/" + path, timeout=12,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "PowerSI-monitor"},
        follow_redirects=False, trust_env=False,
    ) as response:
        response.raise_for_status()
        content = bytearray()
        for chunk in response.iter_bytes():
            content.extend(chunk)
            if len(content) > 2_000_000:
                raise ValueError("Release response too large")
        return json.loads(content)


def fetch(domain, repo, now, days):
    metadata = get_json(repo)
    if (metadata["full_name"].lower() != repo.lower() or metadata["fork"]
            or public_web.domain_of(metadata["homepage"]) != domain):
        raise ValueError("Repository does not match the pinned vendor")
    items = []
    releases = get_json(repo + "/releases?per_page=30")
    if not isinstance(releases, list):
        raise ValueError("Invalid release feed")
    for row in releases:
        if row["draft"] or row["prerelease"] or not row["published_at"]:
            continue
        stamp = datetime.fromisoformat(row["published_at"]).astimezone(UTC)
        if not timedelta(0) <= now - stamp < timedelta(days=days):
            continue
        tag = row["tag_name"]
        if not tag or len(tag) > 128 or tag in (".", ".."):
            continue
        url = "https://github.com/" + repo + "/releases/tag/" + quote(tag, safe="")
        if row["html_url"].casefold() != url.casefold():
            continue
        title = " ".join((row.get("name") or tag).split())
        items.append({
            "published": stamp.isoformat(), "title": f"{repo} released {title}"[:300],
            "url": url, "publisher": domain, "category": "Product", "channel": True,
            "source": "github", "observed": now.isoformat(),
        })
    return items
