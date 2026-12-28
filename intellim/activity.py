"""Read structured Google News RSS. Never follow an article or visit a publisher."""

import json
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from threading import Lock
from urllib.parse import urlsplit

import httpx

from intellim import market, public_web, releases

FEED = "https://news.google.com/rss/search"
LOCK = Lock()
DAYS = 90
RULES = [
    (
        "Retirement",
        r"\b(sunset(?:ting)?|retir(?:es?|ing|ement)|discontinu\w+|deprecat\w+|end of support)\b",
    ),
    (
        "Pricing",
        r"\b(pricing|prices?|billing|plan limits?|free tier|subscription fees?)\b",
    ),
    (
        "Partnership",
        r"\b(partners? with|partnership|joins forces|collaborat\w+ with)\b",
    ),
    ("Acquisition", r"\b(acquires?|acquisition|merges? with|merger)\b"),
    ("Funding", r"\b(raises?|funding round|series [a-f])\b"),
    ("Integration", r"\b(integrat(?:ion|es? with)|connectors? for)\b"),
    (
        "Product",
        r"\b(introducing|launch(?:es|ed|ing)?|unveil\w+|announc\w+|now available|release notes|rolls? out|what.s new|product updates?)\b",
    ),
]


def rivals(state):
    record = market.current(state)
    if record["status"] != "manual":
        return record["competitors"]
    items = {}
    for page in market.watches(record):
        domain = public_web.domain_of(page["url"])
        rival = items.setdefault(page["name"], {"name": page["name"], "domain": domain})
        if page["kind"] == "changelog":
            rival["changelog"] = page["url"]
    return list(items.values())


def targets(rival):
    domain = rival["domain"]
    channel = rival.get("changelog") or rival.get("news_channel")
    if channel:
        try:
            parts = urlsplit(public_web.public_url(channel, domain))
            path = parts.path.rstrip("/")
            if parts.hostname == "www." + domain:
                path = re.sub(r"/[a-z]{2}(-[a-z]{2})?$", "", path)
            if re.fullmatch(r"[/a-zA-Z0-9_.-]*", path) and (
                path or parts.hostname not in (domain, "www." + domain)
            ):
                yield parts.hostname.removeprefix("www.") + path, True
        except ValueError:
            pass
    yield domain, False


def fetch(target):
    with httpx.stream(
        "GET",
        FEED,
        params={
            "q": f"site:{target} when:{DAYS}d",
            "hl": "en-US",
            "gl": "US",
            "ceid": "US:en",
        },
        headers={"Accept": "application/rss+xml, application/xml"},
        timeout=12,
        follow_redirects=False,
        trust_env=False,
    ) as response:
        response.raise_for_status()
        if "xml" not in response.headers.get("content-type", "").lower():
            raise ValueError("Expected an RSS feed")
        content = bytearray()
        for block in response.iter_bytes():
            content.extend(block)
            if len(content) > 2_000_000:
                raise ValueError("Feed too large")
        return bytes(content)


def parse(content, target, channel, now):
    if b"<!DOCTYPE" in content.upper() or b"\x00" in content:
        raise ValueError("Unsupported XML")
    root = ET.fromstring(content)
    if root.tag != "rss" or root.find("channel") is None:
        raise ValueError("Invalid feed")
    host = target.split("/")[0]
    for item in root.findall("channel/item")[:150]:
        publisher = item.find("source")
        if publisher is None:
            continue
        try:
            domain = public_web.domain_of(publisher.get("url", ""))
            if domain != host and (
                channel
                or domain
                not in {
                    "news." + host,
                    "blog." + host,
                    "press." + host,
                    "updates." + host,
                    "changelog." + host,
                }
            ):
                continue
            stamp = parsedate_to_datetime(item.findtext("pubDate") or "").astimezone(
                UTC
            )
            if not timedelta(0) <= now - stamp < timedelta(days=DAYS):
                continue
            link = item.findtext("link") or ""
            if not re.fullmatch(
                r"https://news\.google\.com/rss/articles/[\w=-]{5,2500}(?:\?[\w=&%-]+)?",
                link,
            ):
                continue
        except (ValueError, TypeError, OverflowError, httpx.InvalidURL):
            continue
        title = " ".join((item.findtext("title") or "").split())
        if publisher.text:
            title = title.removesuffix(" - " + publisher.text.strip()).strip()
        if not 6 <= len(title) <= 300 or title.startswith("- "):
            continue
        kind = next(
            (
                label
                for label, pattern in RULES
                if re.search(pattern, title, re.IGNORECASE)
            ),
            None,
        )
        if not channel:
            if not kind or re.search(
                r"(^how to|best practices|guide to| vs\.? |alternatives to|^what is|^install |^integrate with |^set up |\?$)",
                title,
                re.IGNORECASE,
            ):
                continue
            if kind == "Pricing" and not re.search(
                r"\b(new|changes?|updates?|increas\w+|reduc\w+|cuts?|introduc\w+)\b",
                title,
                re.IGNORECASE,
            ):
                continue
        yield {
            "published": stamp.isoformat(),
            "observed": now.isoformat(),
            "source": "google_news",
            "title": title,
            "url": link,
            "publisher": domain,
            "category": kind or "Product",
            "channel": channel,
        }


def collect(job):
    target, channel, now = job
    try:
        items = list(parse(fetch(target), target, channel, now))
    except (httpx.HTTPError, OSError, ValueError, ET.ParseError):
        return None
    return items


def collect_releases(domain, repo, now):
    try:
        return releases.fetch(domain, repo, now, DAYS)
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def cache_key(state):
    return "activity:v1:" + market.key(market.context(state))


def report(state):
    saved = json.loads(state.get_state(cache_key(state), "{}"))
    return {
        "as_of": datetime.now(UTC).isoformat(),
        "checked": saved.get("checked"),
        "companies": [
            {
                "name": r["name"],
                "domain": r["domain"],
                **saved.get("entries", {}).get(
                    r["domain"],
                    {"status": "pending", "items": [], "last_success": None},
                ),
            }
            for r in rivals(state)
        ],
    }


def refresh(state, *, force=False):
    with LOCK:
        now = datetime.now(UTC)
        key = cache_key(state)
        old = json.loads(state.get_state(key, "{}"))
        companies = rivals(state)
        pinned = {r["domain"]: repo for r in companies if (repo := releases.repository(r["domain"]))}
        if (
            old.get("checked")
            and not force
            and now - datetime.fromisoformat(old["checked"]) < timedelta(hours=1)
            and set(old["entries"]) == {r["domain"] for r in companies}
            and old.get("repos", {}) == pinned
        ):
            return report(state)
        jobs = {r["domain"]: list(targets(r)) for r in companies}
        entries = {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            tasks = {
                domain: [pool.submit(collect, (t, c, now)) for t, c in sources]
                for domain, sources in jobs.items()
            }
            for domain, repo in pinned.items():
                tasks[domain].append(pool.submit(collect_releases, domain, repo, now))
            for domain, results in tasks.items():
                prior = old.get("entries", {}).get(domain, {})
                # A short feed or a provider outage must not erase earlier observations.
                items = {}
                responses = [future.result() for future in results]
                success = sum(batch is not None for batch in responses)
                prior_items = prior.get("items", [])
                if old.get("repos", {}).get(domain) != pinned.get(domain):
                    prior_items = [row for row in prior_items if row.get("source") != "github"]
                for batch in [prior_items, *responses]:
                    for item in batch or []:
                        if now - datetime.fromisoformat(item["published"]) >= timedelta(
                            days=DAYS
                        ):
                            continue
                        normalized = re.sub(
                            r"\W+", " ", item["title"].casefold()
                        ).strip()
                        if item.get("source") == "github":
                            normalized = item["url"]
                        if normalized not in items or (item["channel"] and not items[normalized]["channel"]):
                            items[normalized] = item
                entries[domain] = {
                    "release_status": ("failed" if responses[-1] is None else "ok") if domain in pinned else "unconfigured",
                    "status": "ok"
                    if success == len(results)
                    else "partial"
                    if success
                    else "failed",
                    "last_success": now.isoformat()
                    if success
                    else prior.get("last_success"),
                    "items": sorted(
                        items.values(), key=lambda i: i["published"], reverse=True
                    )[:100],
                }
        if companies and key == cache_key(state):
            state.set_state(
                key, json.dumps({"checked": now.isoformat(), "entries": entries, "repos": pinned})
            )
        return report(state)
