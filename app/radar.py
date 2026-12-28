"""Fixed-source USD price observations. Run python -m app.radar to refresh."""
import json
import os
import re
import sqlite3
from contextlib import closing
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path

import httpx

SEED = Path(__file__).resolve().parents[1] / "data" / "baseline.json"
DATA = Path(os.environ.get("ANALYTICS_DATA_DIR", SEED.parent))
DATABASE = DATA / "prices.sqlite3"
# The integrated workspace selects feed-only or page mode per request.
page_checks = ContextVar("page_checks", default=True)


@dataclass(frozen=True)
class Source:
    name: str
    url: str
    plan: str
    scope: str
    pattern: str


SOURCES = {
    "monetisation": Source(
        "Monetisation AI", "https://monetisation.ai/pricing", "Starter",
        "Stripe revenue audits and competitor pricing",
        r"on Starter,.{1,100}?when billed yearly \(([\d,]+), [\d,]+ and [\d,]+ USD month to month\)",
    ),
    "baremetrics": Source(
        "Baremetrics", "https://baremetrics.com/pricing", "Launch",
        "Subscription metrics up to $360K ARR",
        r"\bLaunch\b.{0,210}?\$\s*([\d,]+)\s*/\s*mo\b.{0,40}?\$0[-–]360K ARR",
    ),
    "chartmogul": Source(
        "ChartMogul", "https://chartmogul.com/pricing/", "Free",
        "Revenue analytics up to $10K MRR",
        r"\bFree\s*\$(0) Up to \$10K MRR",
    ),
    "competitors": Source(
        "Competitors", "https://competitors.io/pricing", "Team",
        "Market monitoring for 10 competitors",
        r"\bTeam\b.{1,220}?billed yearly \$([\d,]+) billed monthly 10 tracked competitors",
    ),
}


class PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.skip = None

    def handle_starttag(self, tag, attrs):
        if not self.skip and tag in {"script", "style", "svg"}:
            self.skip = tag

    def handle_endtag(self, tag):
        if tag == self.skip:
            self.skip = None

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def extract(source: Source, html: str) -> tuple[int, str]:
    parser = PageText()
    parser.feed(html)
    text = " ".join(" ".join(parser.parts).split())
    matches = list(re.finditer(source.pattern, text, re.I))
    if not matches or len({m[1] for m in matches}) != 1:
        raise ValueError(f"Check {source.plan} pricing markup")
    match = matches[0]
    dollars = Decimal(match[1].replace(",", ""))
    return int(dollars * 100), match[0]


def connect(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS observations (
        source TEXT, observed_at TEXT, cents INTEGER, evidence TEXT,
        PRIMARY KEY (source, observed_at))""")
    return db


def refresh(path: Path = DATABASE, keys=None) -> dict:
    failures = {}
    path.parent.mkdir(exist_ok=True)
    with closing(connect(path)) as db, httpx.Client(timeout=12, follow_redirects=False,
                                                     headers={"User-Agent": "PowerSI-Radar/1.0"}) as client:
        for key, source in SOURCES.items():
            if keys is not None and key not in keys:
                continue
            try:
                response = client.get(source.url)
                response.raise_for_status()
                if len(response.content) > 5_000_000:
                    raise ValueError("Pricing page exceeds 5 MB limit")
                cents, evidence = extract(source, response.text)
            except (httpx.HTTPError, ValueError) as exc:
                failures[key] = str(exc)
                continue
            timestamp = datetime.now(timezone.utc).isoformat(timespec="microseconds")
            with db:
                db.execute("INSERT INTO observations VALUES (?, ?, ?, ?)",
                           (key, timestamp, cents, evidence))
    return failures


def market(path: Path = DATABASE) -> list[dict]:
    seed = json.loads(SEED.read_text(encoding="utf-8")) if SEED.exists() else []
    with closing(connect(path)) as db:
        with db:
            db.executemany(
                "INSERT OR IGNORE INTO observations VALUES (:source,:observed_at,:cents,:evidence)",
                seed,
            )
        result = []
        for key, source in SOURCES.items():
            rows = db.execute(
                "SELECT * FROM observations WHERE source=? ORDER BY observed_at DESC LIMIT 2",
                (key,),
            ).fetchall()
            if rows:
                result.append({
                    "name": source.name, "url": source.url, "plan": source.plan,
                    "scope": source.scope, "currency": "USD", "interval": "month",
                    "pricing_model": "fixed_monthly",
                    "verification": "verified official page",
                    "source_kind": "official pricing page",
                    **dict(rows[0]), "previous": dict(rows[1]) if len(rows) > 1 else None,
                })
    return result


def named_prices(question: str, entries: list[dict]) -> list[dict]:
    """Resolve a vendor mention against the workspace's captured sources."""
    names = {"competitors": r"\bcompetitors\.io\b|\bcompetitors\s+(?:team|business)\b",
             "monetisation": r"\bmoneti[sz]ation(?:\s+ai|\.ai)?\b",
             "chartmogul": r"\bchart[\s-]?mogul\b", "baremetrics": r"\bbare[\s-]?metrics\b"}
    return [row for row in entries if "cents" in row and
            re.search(names.get(row["source"], r"\b" + re.escape(row["name"]) + r"\b"), question, re.I)]


if __name__ == "__main__":
    errors = refresh()
    for entry in market():
        print(entry["name"], entry["plan"], entry["cents"], entry["observed_at"])
    if errors:
        raise SystemExit(f"Refresh incomplete. Prior observations retained. {errors}")
