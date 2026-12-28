"""Validate retention exports and retain only dated totals and review evidence."""

import calendar
import csv
import io
import json
import re
from bisect import bisect_left
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from app.feedback import ReviewIndex
from intellim import market
from intellim.config import settings

LIMIT = 10_000_000
DATES = ("date", "day", "month", "snapshot_date", "period")
TOTALS = (
    "active_customers",
    "customer_count",
    "customers",
    "active",
    "active_count",
    "active_users",
    "subscribers",
    "active_subscribers",
    "total_customers",
)
IDS = ("customer_id", "account_id", "subscriber_id", "user_id")


def rows(raw, kind):
    if len(raw) > LIMIT:
        raise ValueError(f"{kind} CSV exceeds 10 MB.")
    try:
        text = raw.decode("utf-8-sig")
        if "\0" in text:
            raise ValueError(f"Export the {kind.lower()} file as a UTF-8 CSV.")
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        fields = [re.sub(r"[\s-]+", "_", f.strip().lower()) for f in next(reader, [])]
        if not fields or "" in fields or len(set(fields)) != len(fields):
            raise ValueError(f"{kind} CSV needs a header with unique column names.")
        count = 0
        for values in reader:
            if not values or len(values) == 1 and not values[0].strip():
                continue
            if len(values) != len(fields):
                raise ValueError(
                    f"{kind} CSV line {reader.line_num} has the wrong number of columns."
                )
            count += 1
            if count > 50000:
                raise ValueError(f"Use at most 50,000 rows in the {kind.lower()} CSV.")
            yield (
                reader.line_num,
                dict(zip(fields, (v.strip() for v in values), strict=True)),
            )
        if not count:
            raise ValueError(f"{kind} CSV has no data rows.")
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValueError(
            f"Use a valid UTF-8 {kind.lower()} CSV. Check quotes and commas."
        ) from exc


def field(row, names):
    return next((k for k in names if k in row), None)


def day(value):
    if re.fullmatch(r"\d{4}-\d\d", value):
        year, month = map(int, value.split("-"))
        return date(year, month, calendar.monthrange(year, month)[1]).isoformat()
    if not re.match(r"^\d{4}-\d\d-\d\d", value):
        raise ValueError("Use YYYY-MM-DD or YYYY-MM for the date.")
    return datetime.fromisoformat(value).date().isoformat()


def active(row):
    flag = field(row, ("status", "is_active", "active", "active_flag"))
    if flag:
        value = row[flag].lower()
        if value in ("active", "paid", "true", "1", "current"):
            return True
        if value in (
            "inactive",
            "canceled",
            "cancelled",
            "churned",
            "false",
            "0",
            "expired",
        ):
            return False
        raise ValueError("Use active or inactive for customer status.")
    amount = field(row, ("mrr", "mrr_usd", "monthly_revenue"))
    if amount:
        value = Decimal(row[amount])
        if not value.is_finite() or value < 0:
            raise ValueError("Use a non-negative MRR.")
        return value > 0
    return True


def customers(raw, *, snapshots=None):
    totals = defaultdict(dict)
    accounts = defaultdict(dict)
    for line, row in rows(raw, "Customer"):
        stamp = field(row, DATES)
        identifier = field(row, IDS)
        total = field(row, TOTALS)
        if not stamp or not (identifier or total):
            raise ValueError(
                "Customer CSV needs date and active_customers, or date and customer_id. Revenue alone cannot show how many customers you have."
            )
        if identifier and any(k in row for k in TOTALS if k != "active"):
            raise ValueError(
                "Use either customer totals or individual accounts in the customer CSV."
            )
        try:
            when = day(row[stamp])
            if identifier:
                key = row[identifier]
                if not key or key in accounts[when]:
                    raise ValueError(
                        "Use one nonempty customer ID per date and account."
                    )
                accounts[when][key] = active(row)
            else:
                group = field(row, ("tier", "plan", "segment"))
                key = row[group] if group else "all"
                if not key or key in totals[when]:
                    raise ValueError(
                        "Duplicate date or missing tier. Use one count per date and tier."
                    )
                if (
                    not re.fullmatch(r"\d{1,13}", row[total])
                    or int(row[total]) > 10**12
                ):
                    raise ValueError(
                        "Active customers must be a non-negative whole number."
                    )
                totals[when][key] = int(row[total])
        except (ValueError, InvalidOperation, OverflowError) as exc:
            detail = (
                str(exc) if isinstance(exc, ValueError) else "Check numeric values."
            )
            raise ValueError(f"Customer CSV line {line}. {detail}") from exc
    dates = sorted(accounts or totals)
    if len(dates) < 2:
        raise ValueError(
            "Include at least two different snapshot dates in the customer CSV."
        )
    history = []
    previous = None
    for stamp in dates:
        if accounts:
            current = {k for k, v in accounts[stamp].items() if v}
            if snapshots is not None:
                snapshots[stamp] = current
            point = {"day": stamp, "active": len(current)}
            if previous is not None:
                point.update(
                    lost=len(previous - current), joined=len(current - previous)
                )
            previous = current
        else:
            if totals[stamp].keys() != totals[dates[0]].keys():
                raise ValueError(
                    f"Customer CSV has different tiers on {stamp}. Include every tier on each date, with zero for empty tiers."
                )
            point = {"day": stamp, "active": sum(totals[stamp].values())}
        history.append(point)
    return history


def reviews(raw, *, snapshots=None, index=None):
    result = []
    index = index or ReviewIndex()
    dates = sorted(snapshots or {})
    for line, row in rows(raw, "Review"):
        body = field(
            row,
            (
                "body",
                "review",
                "text",
                "comment",
                "feedback",
                "review_text",
                "review_body",
                "content",
            ),
        )
        stamp = field(row, (*DATES, "review_date", "created_at", "published"))
        rating = field(row, ("stars", "rating", "score", "star_rating"))
        if not body:
            raise ValueError("Review CSV needs a body, review or text column.")
        if not 1 <= len(row[body]) <= 4000:
            raise ValueError(
                f"Review CSV line {line} needs a comment of 1 to 4,000 characters."
            )
        item = {"text": row[body]}
        if stamp:
            try:
                item["day"] = day(row[stamp])
            except (ValueError, OverflowError) as exc:
                raise ValueError(
                    f"Review CSV line {line} needs a date like 2026-03-31."
                ) from exc
        if rating and row[rating]:
            if not re.fullmatch(r"[1-5](?:\.0+)?", row[rating]):
                raise ValueError(
                    f"Review CSV line {line} needs a rating of 1 to 5 stars."
                )
            item["stars"] = int(float(row[rating]))
        reviewer = row.get(field(row, IDS), "")
        when = item.get("day", "")
        if not index.include(item["text"], when, item.get("stars"), reviewer, row.get("review_id")):
            continue
        # Match only dated reviews from the opening population. Never persist IDs.
        pos = bisect_left(dates, when)
        if reviewer and 0 < pos < len(dates) and reviewer in snapshots[dates[pos - 1]]:
            item["outcome"] = "stayed" if reviewer in snapshots[dates[pos]] else "left"
        result.append(item)
    return result


def example():
    folder = settings.BASE_DIR / "web"
    return {
        "history": customers((folder / "customers.csv").read_bytes()),
        "reviews": reviews((folder / "reviews.csv").read_bytes()),
        "sample": True,
    }


def key(state):
    return "retention_csv:" + market.identity(market.context(state))


def saved(state):
    return json.loads(state.get_state(key(state), "{}"))


def comparison(history, end=None):
    if not history:
        return {}
    index = (
        next((i for i, p in enumerate(history) if p["day"] == end), 0)
        if end
        else len(history) - 1
    )
    if not index:
        raise ValueError("Select an ending date with an earlier snapshot.")
    a, b = history[index - 1 : index + 1]
    return {
        "source": "csv",
        "start": a["day"],
        "end": b["day"],
        "before": a["active"],
        "after": b["active"],
        **{k: b[k] for k in ("lost", "joined") if k in b},
    }


def in_period(items, counts):
    return [
        r
        for r in items
        if "day" not in r or counts["start"] < r["day"] <= counts["end"]
    ]
