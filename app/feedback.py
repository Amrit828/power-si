"""Shared local review store and deterministic analysis for the simulated months."""
from collections import Counter
import re

from app.accounts import database

SAMPLES = [
    ("November", 5, "Love the clean revenue dashboard."),
    ("November", 4, "The reports are easy to share."),
    ("November", 3, "I check the chart every Friday."),
    ("November", 2, "The price is too expensive for us."),
    ("December", 2, "Our exports are slow after the update."),
    ("December", 1, "The dashboard crashes when I export a report."),
    ("December", 2, "The new pricing is expensive for a small agency."),
    ("December", 4, "I still love the MRR charts."),
]
TOPICS = {
    "reliability": {"slow", "broken", "crash", "crashes", "bug", "bugs", "error", "down", "outage"},
    "pricing": {"expensive", "price", "pricing", "cost", "costly", "overpriced", "discount"},
    "support": {"help", "support", "response", "replies"},
}


class ReviewIndex:
    """Discard import-local identities once the batch has been checked."""

    def __init__(self):
        self.entries = {}
        self.duplicates = 0

    def include(self, text, date="", stars=None, reviewer="", review_id=""):
        normalized = " ".join(text.casefold().split())
        key = ("id", review_id) if review_id else ("text", date, reviewer, normalized)
        value = (date, reviewer, normalized, stars)
        if key in self.entries:
            if self.entries[key] != value:
                raise ValueError("Conflicting copies of one review. Check dates, ratings and review IDs.")
            self.duplicates += 1
            return False
        self.entries[key] = value
        return True


def cancellation_complaint(body):
    return bool(re.search(
        r"\b(?:we|i|our team)\s+(?:(?:have|just|already|recently)\s+)?"
        r"(?:cancell?ed|quit|switched away|left because|stopped using)\b"
        r"|\b(?:cancel(?:l?ed|ling|ing)?|left)\s+(?:because|due to)\b",
        body, re.I,
    ))


def classify(stars, body):
    words = set(re.findall("[a-z]+", body.lower()))
    good = words & {"love", "great", "easy", "fast", "helpful", "excellent", "good", "amazing"}
    bad = words & (TOPICS["reliability"] | {"expensive", "overpriced", "bad", "poor", "hate", "terrible"})
    score = stars - 3 + len(good) - len(bad)
    mood = "negative" if score < 0 or cancellation_complaint(body) else "positive" if score > 0 else "neutral"
    topic = next((name for name, tags in TOPICS.items() if tags & words), "other")
    return mood, topic


def reviews(company, new=None):
    with database() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS reviews (
            id INTEGER PRIMARY KEY, company TEXT, stars INTEGER, body TEXT)""")
        if new:
            db.execute("INSERT INTO reviews(company,stars,body) VALUES (?,?,?)",
                       (company, new.stars, new.body))
        rows = db.execute("SELECT stars,body FROM reviews WHERE company=? ORDER BY id", (company,))
        items = SAMPLES + [("December", row["stars"], row["body"]) for row in rows]
    result = []
    for month, stars, body in items:
        mood, topic = classify(stars, body)
        result.append(dict(month=month, stars=stars, body=body, sentiment=mood, topic=topic))
    return result


def trend(company):
    items = reviews(company)
    periods = []
    for month in ("November", "December"):
        group = [row for row in items if row["month"] == month]
        negative = [row for row in group if row["sentiment"] == "negative"]
        topics = Counter(row["topic"] for row in negative)
        periods.append(dict(month=month, total=len(group), negative=len(negative),
                            negative_percent=round(100 * len(negative) / len(group)),
                            complaints=dict(topics.most_common())))
    return periods
