"""Monitor verified and operator-configured targets. The first scan is a baseline."""

import hashlib
import html
import json
import re
import subprocess
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup, NavigableString
from pydantic import BaseModel, ConfigDict, HttpUrl

from intellim import market, public_web
from intellim.connectors import bridge, diff, structural


class Watch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    kind: Literal["pricing", "changelog"]
    url: HttpUrl
    domain: str = ""
    heading: str = "h3"
    tiers: list[str] = []
    terms: str = "per user/month"
    billing: str = "Billed yearly"
    cohort_map: dict[str, str] = {}


def fetch(url):
    with httpx.stream(
        "GET",
        url,
        follow_redirects=False,
        timeout=15,
        trust_env=False,
        headers={"User-Agent": "IntelliM-Radar/1.0"},
    ) as response:
        response.raise_for_status()
        buf = bytearray()
        for chunk in response.iter_bytes():
            buf.extend(chunk)
            if len(buf) > 5_000_000:
                raise ValueError("Page too large")
        return buf.decode("utf8", errors="replace")


PRICE = re.compile(r"([$€£₹]|USD|EUR|GBP|INR)\s*(\d{1,7}(?:\.\d{1,4})?)(?![\d.,])")
PERIOD = re.compile(
    r"\s*(?:(USD|EUR|GBP|INR)\s*)?((?:(?:per|/)\s*(?:user|seat|member|person|workspace)\s*)?(?:per|/|a)\s*(?:month|mo|year|yr|week)\b)",
    re.IGNORECASE,
)


BILLING = re.compile(
    r"(?:billed|paid|pay|charged)\s+(?:annually|monthly|yearly|quarterly)|(?:monthly|yearly|annual|quarterly) billing",
    re.IGNORECASE,
)


def structured_prices(soup):
    """Read explicit subscription periods from embedded Schema.org offers."""

    def objects(value):
        items = value if isinstance(value, list) else [value]
        return [v for v in items if isinstance(v, dict)]

    prices = {}
    for tag in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(tag.get_text())
        except (ValueError, RecursionError):
            continue
        for root in objects(data):
            for product in objects(root.get("@graph", root)):
                if product.get("@type") not in (
                    "SoftwareApplication",
                    "WebApplication",
                    "Product",
                    "Service",
                ):
                    continue
                for group in objects(product.get("offers")):
                    for offer in objects(group.get("offers", group)):
                        name = offer.get("name")
                        if not isinstance(name, str) or not 1 <= len(name) <= 80:
                            continue
                        for spec in objects(offer.get("priceSpecification")):
                            amount = str(spec.get("price", ""))
                            currency = str(
                                spec.get(
                                    "priceCurrency", offer.get("priceCurrency", "")
                                )
                            )
                            basis = BILLING.search(str(spec.get("name", "")))
                            if (
                                spec.get("unitCode") != "MON"
                                or not basis
                                or not re.fullmatch(r"[A-Z]{3}", currency)
                                or not re.fullmatch(r"\d{1,9}(?:\.\d{1,4})?", amount)
                            ):
                                continue
                            billing = basis[0].capitalize()
                            prices[f"{name} · {billing}"] = {
                                "symbol": currency + " ",
                                "amount": float(amount),
                                "terms": "per month",
                                "billing": billing,
                            }
    return prices


def compact_prices(root):
    """Plan cards that use text labels instead of heading tags."""
    cards = {}
    for text in root.find_all(string=PRICE, limit=50):
        if not PRICE.fullmatch(text.strip()):
            continue
        for parent in list(text.parents)[:4]:
            block = " ".join(parent.stripped_strings)
            if len(block) > 100:
                break
            hit = PRICE.search(block)
            if not hit or hit.start() == 0:
                continue
            name = re.sub(
                r"\s+most popular$",
                "",
                " ".join(block[: hit.start()].split()),
                flags=re.IGNORECASE,
            )
            period = PERIOD.match(block[hit.end() :])
            if (
                not period
                or not re.fullmatch(r"[\w +\-]{2,32}", name)
                or len(PRICE.findall(block)) != 1
            ):
                break
            group = parent.parent.parent
            labels = (
                set(BILLING.findall(group.get_text(" ", strip=True)))
                if group
                else set()
            )
            cards[name] = {
                "symbol": hit[1],
                "amount": float(hit[2]),
                "terms": period[2].strip(),
                "billing": labels.pop()
                if len(labels) == 1
                else "Billing frequency unspecified",
            }
            break
    return cards if len(cards) >= 2 else {}


def public_prices(soup):
    offers = structured_prices(soup)
    if offers:
        return offers
    for node in soup.select(
        "script, style, noscript, nav, footer, svg, del, s, strike"
    ):
        node.decompose()
    root = soup.find("main") or soup
    cards = {}
    ambiguous = set()
    for heading in root.select("h1,h2,h3,h4,h5,h6,[role=heading]")[:150]:
        name = " ".join(heading.stripped_strings)
        if (
            not name
            or len(name) > 60
            or PRICE.search(name)
            or re.search(
                r"\?|\b(?:estimat\w*|calculator|subtotal|total)\b", name, re.IGNORECASE
            )
        ):
            continue
        text = []
        for node in heading.next_elements:
            if getattr(node, "name", None) in ("h1", "h2", "h3", "h4", "h5", "h6"):
                break
            if isinstance(node, NavigableString) and node.strip():
                text.append(node.strip())
                if len(text) >= 30:
                    break
        block = " ".join(" ".join(text).split())[:240]
        hits = list(PRICE.finditer(block))
        if not hits or hits[0].start() > 110:
            continue
        amount = hits[0]
        period = PERIOD.match(block[amount.end() :])
        if not period:
            continue
        billing = BILLING.search(block)
        if len(hits) > 1 and (
            not billing
            or hits[1].start() < billing.end()
            or PERIOD.match(block[hits[1].end() :])
            or not re.match(
                r"\s*(?:per|/)\s*(?:outcome|resolution|interaction|ticket)\b",
                block[hits[1].end() :],
                re.IGNORECASE,
            )
            and hits[1].start() - amount.end() < 50
        ):
            continue
        card = {
            "symbol": period[1] or amount[1],
            "amount": float(amount[2]),
            "terms": period[2].strip(),
            "billing": (billing[0] if billing else "Billing frequency unspecified")
            + (
                " · introductory offer"
                if re.search("new customers|introductory", block, re.IGNORECASE)
                else ""
            ),
        }
        if name in cards and cards[name] != card:
            ambiguous.add(name)
        cards[name] = card
    verified = {name: card for name, card in cards.items() if name not in ambiguous}
    if verified:
        return verified
    compact = compact_prices(root)
    if compact:
        return compact
    # No unambiguous tier/period pairs. Track visible excerpts as text edits.
    text = " ".join(" ".join(soup.stripped_strings).split())
    excerpts = list(
        dict.fromkeys(
            text[max(0, m.start() - 35) : m.end() + 45].strip()
            for m in PRICE.finditer(text)
        )
    )[:12]
    if not excerpts:
        raise ValueError("No public prices found")
    return {"Pricing text": {"excerpts": excerpts}}


def extract(watch, content):
    if watch.kind == "changelog":
        items = bridge("changelog", url=str(watch.url), html=content)
        entries = {}
        for item in items:
            try:
                public_web.public_url(item["url"], watch.domain or None)
            except ValueError:
                continue
            if watch.domain and (
                urlsplit(item["url"]).path in ("", "/")
                or item["url"] == str(watch.url)
                or item["title"].startswith("http")
            ):
                continue
            entries[item["title"][:240]] = item["url"]
        if watch.domain and not entries:
            soup = BeautifulSoup(content, "html.parser")
            # Release cards often wrap the whole article in one link.
            for heading in soup.select("a[href] :is(h1,h2,h3,h4)"):
                anchor = heading.find_parent("a")
                if not anchor or anchor.find_parent(["header", "footer", "nav"]):
                    continue
                title = heading.get_text(" ", strip=True)
                href = urljoin(str(watch.url), anchor["href"])
                try:
                    href = public_web.public_url(href, watch.domain)
                except ValueError:
                    continue
                path = urlsplit(href).path
                child = (
                    path.startswith(watch.url.path.rstrip("/") + "/")
                    and watch.url.path != "/"
                )
                if (
                    len(title) < 4
                    or href == str(watch.url)
                    or path == "/"
                    or not (child or anchor.find("article"))
                ):
                    continue
                entries[title[:240]] = href
                if len(entries) >= 20:
                    break
            # Other feeds have prose and a bare permalink instead of a linked heading.
            for anchor in soup.select("a[href]"):
                if len(entries) >= 20:
                    break
                href = anchor["href"]
                if anchor.get_text(strip=True) != href or not href.startswith(
                    "https://"
                ):
                    continue
                try:
                    public_web.public_url(href, watch.domain)
                except ValueError:
                    continue
                paragraph = (
                    anchor.parent.get_text(" ", strip=True).split(href)[0].strip()
                )
                if not 25 <= len(paragraph) <= 700 or not re.search(
                    r"\b(releas\w+|new|launch\w+|improv\w+|updat\w+|introduc\w+)\b",
                    paragraph,
                    re.IGNORECASE,
                ):
                    continue
                entries[paragraph.split(". ")[0][:165]] = href
                if len(entries) >= 20:
                    break
        if not entries:
            raise ValueError("No release headings recognized. Keeping last snapshot.")
        return entries
    soup = BeautifulSoup(content, "html.parser")
    if watch.domain and not watch.tiers:
        return public_prices(soup)
    headings = soup.select(watch.heading)
    prices = {}
    for tier in watch.tiers:
        header = next((h for h in headings if h.get_text(strip=True) == tier), None)
        if not header:
            raise ValueError(f"Missing price heading for {tier}")
        # Stop at the next tier. Reject ambiguous prices, currencies or billing bases.
        pieces = []
        for node in header.next_elements:
            if getattr(node, "name", None) == header.name:
                break
            if isinstance(node, str):
                pieces.append(str(node).strip())
        block = " ".join(" ".join(pieces).split())
        hits = set(
            re.findall(r"([$€£₹])\s*(\d+(?:\.\d+)?)\s*" + re.escape(watch.terms), block)
        )
        if len(hits) != 1 or watch.billing not in block:
            raise ValueError(f"Unverified pricing or billing basis for {tier}")
        currency, price = hits.pop()
        prices[tier] = {
            "symbol": currency,
            "amount": float(price),
            "terms": watch.terms,
            "billing": watch.billing,
        }
    if not prices:
        raise ValueError("Configure pricing tiers")
    return prices


def changed(old, new):
    def lines(items):
        return [
            f"{k} {json.dumps(v, ensure_ascii=False, sort_keys=True)}"
            for k, v in sorted(items.items())
        ]

    def sections(items):
        return "".join(
            f"<section>{html.escape(line)}</section>" for line in lines(items)
        )

    delta = diff.render_diff("\n".join(lines(old)), "\n".join(lines(new)))
    engine = structural.StructuralDiffer()
    engine.SIMILARITY_THRESHOLD = 1.0  # preserve even a one-digit price change
    return {
        "removed": diff.extract_changed_from(delta),
        "added": diff.extract_changed_to(delta),
        "sections": engine.diff(sections(old), sections(new)),
    }


def observe(state, watch, content, *, observed_at=None):
    url = str(watch.url)
    new = extract(watch, content)
    payload = json.dumps(new, sort_keys=True)
    digest = hashlib.sha256(payload.encode()).hexdigest()
    now = (observed_at or datetime.now(UTC)).isoformat()
    events = []
    with state._conn() as db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute(
            "SELECT * FROM radar_pages WHERE url=?", (url,)
        ).fetchone()
        status = "baseline" if not previous else "unchanged"
        if previous and previous["digest"] != digest:
            old = json.loads(previous["payload"])
            if watch.domain and watch.kind == "pricing":
                if "Pricing text" in new and "Pricing text" not in old:
                    raise ValueError("Could no longer verify pricing tiers")
                if "Pricing text" not in new and all(
                    k == "Pricing text" or "?" in k for k in old
                ):
                    # Newly recognized plans cannot be compared to excerpts or FAQ headings.
                    status = "baseline"
                    previous = None
        if previous and previous["digest"] != digest:
            status = "changed"
            evidence = changed(old, new)
            for key in sorted(set(new) | set(old)):
                a, b = old.get(key), new.get(key)
                if a == b:
                    continue
                kind = "page_edit"
                delta = None
                if (
                    watch.kind == "pricing"
                    and a
                    and b
                    and a.get("amount", 0) > 0
                    and "amount" in b
                    and a["amount"] != b["amount"]
                    and not a["billing"].startswith("Billing frequency unspecified")
                    and all(a[k] == b[k] for k in ("symbol", "terms", "billing"))
                ):
                    delta = round(100 * (b["amount"] / a["amount"] - 1), 4)
                    kind = "price_cut" if delta < 0 else "price_increase"
                if watch.kind == "changelog":
                    if (
                        not b
                    ):  # an item rolling off the page is not a product withdrawal
                        continue
                    kind = "release" if not a else "release_edit"
                event = {
                    "competitor": watch.name,
                    "label": key,
                    "before": a,
                    "after": b,
                    "delta_pct": delta,
                    "last_seen": previous["checked"],
                    "detected_at": now,
                    "diff": evidence,
                }
                db.execute(
                    "INSERT OR IGNORE INTO saas_events(day,tier,kind,source,evidence) VALUES(?,?,?,?,?)",
                    (
                        now[:10],
                        watch.cohort_map.get(key, "ALL"),
                        kind,
                        url,
                        json.dumps(event),
                    ),
                )
                events.append(event)
        db.execute(
            "INSERT OR REPLACE INTO radar_pages VALUES(?,?,?,?)",
            (url, now, digest, payload),
        )
    return {
        "url": url,
        "status": status,
        "checked": now,
        "observed": new,
        "changes": events,
    }


def watch_for(spec):
    if spec.get("domain"):
        # Reuse an operator's exact extractor for the same verified page.
        for manual in market.manual("radar.json"):
            if (manual["url"], manual["kind"]) == (spec["url"], spec["kind"]):
                spec = manual | spec
                break
    return Watch.model_validate(spec)


def refresh(state, *, check_source=None):
    results = []
    for spec in market.watches(market.current(state)):
        watch = watch_for(spec)
        try:
            url = str(watch.url)
            if watch.domain:
                final, content = public_web.read_page(url, watch.domain)
                if final != url:
                    raise ValueError("Source moved. Rediscover to verify the new page.")
            else:
                content = fetch(url)
            results.append(observe(state, watch, content))
            if check_source:
                check_source(url, content)
        except (
            httpx.HTTPError,
            ValueError,
            OSError,
            subprocess.TimeoutExpired,
        ) as error:
            if check_source:
                check_source(url, None)
            results.append(
                {
                    "url": str(watch.url),
                    "status": "failed",
                    "reason": "Connection interrupted. Saved snapshot kept."
                    if isinstance(error, (httpx.NetworkError, httpx.TimeoutException))
                    else "Source unavailable. Saved snapshot kept.",
                }
            )
    state.set_state(
        "radar_refresh",
        json.dumps([{k: r[k] for k in ("url", "status")} for r in results]),
    )
    return results
