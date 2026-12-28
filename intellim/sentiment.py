"""A bounded sample of dated, deduplicated product mentions, separate from price events."""

import json
import re
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from typing import Literal

import httpx
from bs4 import BeautifulSoup
from pydantic import Field, HttpUrl
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

from intellim import market
from intellim.saas import Label, Schema


class Feed(Schema):
    company: Label
    query: Label
    source: Literal["hackernews", "reddit"]
    context: str = ""


class Review(Schema):
    id: Label
    day: date
    url: HttpUrl
    text: str = Field(min_length=1, max_length=10000)


class ImportReviews(Schema):
    company: Label
    source: Literal["g2", "reddit", "survey"]
    reviews: list[Review] = Field(min_length=1, max_length=500)


@lru_cache(1)
def scorer():
    return SentimentIntensityAnalyzer()


def clean(text):
    return " ".join(BeautifulSoup(text or "", "html.parser").stripped_strings).strip()


def relevant_name(feed, text):
    # A capitalized name alone can be an ordinary word. Require local product context.
    keywords = set(re.findall(r"[a-z]{5,}", feed.context.lower()))
    keywords.difference_update(
        "their about platform software small medium companies company tools provides brand product teams businesses growing service using through powered designed large specializes offers help which other solutions across".split()
    )
    keywords.difference_update(feed.company.lower().split())
    for match in re.finditer(
        r"(?<![\w.-])" + re.escape(feed.company) + r"(?![\w-])", text
    ):
        around = text[max(0, match.start() - 150) : match.end() + 150].lower()
        if re.search(
            r"\b(?:signup|login|subscription|dashboard|switched|onboarding|integrations?|pricing|helpdesk|saas|chatbot)\b",
            around,
        ) or keywords.intersection(re.findall(r"[a-z]{5,}", around)):
            return True
    return False


def collect(feed):
    if feed.source != "hackernews" or not feed.context:
        yield from search(feed, feed.query)
        return
    results = {}
    errors = []
    for query in dict.fromkeys([feed.query, feed.company]):
        try:
            for review in search(feed, query):
                if (
                    query != feed.company
                    and re.search(
                        r"(?<![\w-])" + re.escape(feed.query) + r"(?![\w-]|\.\w)",
                        review.text,
                        re.IGNORECASE,
                    )
                ) or relevant_name(feed, review.text):
                    results[review.id] = review
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            errors.append(exc)
    if errors and not results:
        raise errors[0]
    yield from results.values()


def search(feed, query):
    if feed.source == "hackernews":
        url = "https://hn.algolia.com/api/v1/search_by_date"
        params = {"query": query, "tags": "comment", "hitsPerPage": 100}
    else:
        url = "https://www.reddit.com/search.json"
        params = {
            "q": feed.query,
            "sort": "new",
            "limit": 100,
            "type": "link",
            "raw_json": 1,
        }
    with httpx.Client(
        timeout=12,
        trust_env=False,
        transport=httpx.HTTPTransport(retries=2, trust_env=False),
    ) as client:
        response = client.get(
            url, params=params, headers={"User-Agent": "IntelliM-Radar/1.0"}
        )
    response.raise_for_status()
    data = response.json()
    for item in (
        data["hits"] if feed.source == "hackernews" else data["data"]["children"]
    ):
        try:
            if feed.source == "hackernews":
                text = clean(item["comment_text"])
                key = item["objectID"]
                day = datetime.fromisoformat(item["created_at"]).date()
                link = "https://news.ycombinator.com/item?id=" + key
            else:
                post = item["data"]
                text = clean(post["title"] + " " + post.get("selftext", ""))
                key = post["id"]
                day = datetime.fromtimestamp(post["created_utc"], UTC).date()
                link = "https://www.reddit.com" + post["permalink"]
            if query.casefold() not in text.casefold():
                continue
            yield Review(id=key, day=day, url=link, text=text[:10000])
        except (KeyError, ValueError, TypeError, OverflowError):
            continue


def save(state, company, source, reviews):
    rows = []
    for item in reviews:
        if item.url.scheme != "https" or item.day > datetime.now(UTC).date():
            raise ValueError(
                "Reviews must use HTTPS and a publication date no later than today"
            )
        score = scorer().polarity_scores(item.text)["compound"]
        label = (
            "positive" if score >= 0.05 else "negative" if score <= -0.05 else "neutral"
        )
        rows.append(
            (
                company,
                source,
                item.id,
                str(item.day),
                str(item.url),
                item.text[:220],
                score,
                label,
            )
        )
    with state._conn() as db:
        db.executemany("INSERT OR REPLACE INTO feedback VALUES(?,?,?,?,?,?,?,?)", rows)
    return len(rows)


def refresh_feedback(state):
    statuses = []
    for spec in market.feeds(market.current(state)):
        feed = Feed.model_validate(spec)
        status = {
            "company": feed.company,
            "source": feed.source,
            "checked": datetime.now(UTC).isoformat(),
        }
        try:
            count = save(state, feed.company, feed.source, list(collect(feed)))
            status.update(status="ok" if count else "empty", processed=count)
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as e:
            status.update(status="failed", reason=type(e).__name__)
        statuses.append(status)
    state.set_state("feedback_refresh", json.dumps(statuses))
    return statuses


def report(state, end=None, days=90):
    _, companies = market.scope(state)
    end = end or datetime.now(UTC).date()
    start = end - timedelta(days=days - 1)
    previous = start - timedelta(days=days)
    with state._conn() as db:
        latest = {
            (r["company"], r["source"]): r["latest"]
            for r in db.execute(
                "SELECT company,source,max(published) AS latest FROM feedback WHERE published<=? GROUP BY company,source",
                (str(end),),
            )
        }
        rows = [
            dict(r)
            for r in db.execute(
                "SELECT * FROM feedback WHERE published BETWEEN ? AND ? ORDER BY published DESC,external_id",
                (str(previous), str(end)),
            )
            if companies is None
            or r["company"] in companies
            or r["source"] != "hackernews"
        ]

    def group(items):
        counts = {
            k: sum(r["label"] == k for r in items)
            for k in ("negative", "neutral", "positive")
        }
        return dict(
            n=len(items),
            **counts,
            mean=round(sum(r["score"] for r in items) / len(items), 4)
            if items
            else None,
        )

    results = []
    for company, source in sorted({(r["company"], r["source"]) for r in rows}):
        sample = [r for r in rows if (r["company"], r["source"]) == (company, source)]
        recent = [r for r in sample if r["published"] >= str(start)]
        now, prior = (
            group(recent),
            group([r for r in sample if r["published"] < str(start)]),
        )
        change = (
            round(now["mean"] - prior["mean"], 4)
            if min(now["n"], prior["n"]) >= 5
            else None
        )
        results.append(
            {
                "company": company,
                "source": source,
                "current": now,
                "prior": prior,
                "delta": change,
                "alert": change is not None and change <= -0.2,
                "examples": recent[:5],
            }
        )
    return {
        "start": str(start),
        "end": str(end),
        "days": days,
        "groups": results,
        "refresh": [
            item | {"latest": latest.get((item["company"], item["source"]))}
            for item in json.loads(state.get_state("feedback_refresh", "[]"))
            if companies is None or item["company"] in companies
        ],
    }
