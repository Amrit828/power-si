"""Workspace imports and analysis of historical, user-supplied data."""
import csv
import io
import json
import os
import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import PurePosixPath
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints

from app.accounts import SESSION, active, database, tracked
from app.feedback import classify
from app.gemini import GeminiError, GeminiInterpreter, get_interpreter
from app.pricing_fetch import fetch_and_save, refresh_discovered
from app.provider_keys import overrides
from app.radar import SOURCES, named_prices, refresh
from app.scenarios import rounded_cents

router = APIRouter(prefix="/api")
Source = Literal["revenue", "reviews"]
UPLOAD_LIMIT = 1_000_000


def signed_in(profile=Depends(active)):
    if not profile:
        raise HTTPException(401, "Sign in to manage workspace sources and API keys.")
    return profile


class SourceInput(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    csv: str = Field(min_length=1, max_length=UPLOAD_LIMIT)
    url: str | None = Field(default=None, max_length=2000)


class KeyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    gemini: SecretStr | None = Field(default=None, max_length=500)
    openai: SecretStr | None = Field(default=None, max_length=500)


class AnalysisQuestion(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    mode: Literal["historical", "scenario"] | None = None
    benchmark: str | None = None
    previous_question: Annotated[str, StringConstraints(max_length=2000)] | None = None


class HistoricalChart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chart: Literal["mrr_history", "review_sentiment"]


class ScenarioChart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chart: Literal["mrr", "cash", "retained"]


@router.post("/scenario-chart")
def suggest_scenario_chart(query: AnalysisQuestion,
                           interpreter: GeminiInterpreter = Depends(get_interpreter)):
    try:
        plan = interpreter.structured(
            "Choose one metric to plot for a pricing simulation. Use cash for near-term payments "
            "or annual prepayment questions, retained for customer retention, and mrr for recurring "
            "revenue. Output only the chart identifier from the schema.",
            query.question, ScenarioChart)
    except GeminiError as exc:
        return {"error": str(exc), "trace": interpreter.attempts}
    return {"chart": plan.chart, "trace": interpreter.attempts + [
        tool("Chart selection", f"Selected {plan.chart} from computed simulation metrics.")]}


class ChangeAssumption(BaseModel):
    model_config = ConfigDict(extra="forbid")
    change_basis_points: int | None
    clarification: str | None


class AnalysisPlan(ChangeAssumption):
    intent: Literal["historical", "scenario", "competitors", "clarify"]
    chart: Literal["mrr_history", "review_sentiment"] | None


def route_question(question, interpreter, *, demo=False):
    scope = (
        "In the demo, scenario also includes pricing, discounts, retention and annual offers. "
        "Historical means examining the simulated revenue drop, cancellations or reviews. "
        if demo else
        "Historical means asking about uploaded values or changes in the past. Scenario means "
        "exploring a hypothetical change to overall MRR, including by matching a rival. "
    )
    return interpreter.structured(
        "Classify a founder's question." + " " + scope +
        "Choose competitors for questions about rival plan prices, price changes or comparisons "
        "with our listed plan price. When the question asks about our performance and competitor "
        "context together, choose historical. When it asks about hypothetical outcomes if we match "
        "a rival, choose scenario. "
        "For a scenario, extract only an explicit percentage change to overall MRR as signed "
        "basis points. A 10% increase is 1000 and a 10% decline is -1000. Leave it null if the "
        "percentage is missing or refers to pricing, churn, cash, or something other than overall "
        "MRR. Ask for an explicit MRR percentage in that case. For historical intent, choose "
        "review_sentiment if the focus is reviews or customer feedback and mrr_history if the "
        "focus is revenue, or both topics are equally important. For mixed intents, unclear or "
        "unrelated requests, choose clarify and ask one short clarifying question. Set fields "
        "that don't apply to null. Return routing fields only, without answering the question.",
        question, AnalysisPlan,
    )


def month_value(raw: str) -> str:
    raw = raw.strip()
    parsed = date.fromisoformat(raw + "-01" if len(raw) == 7 else raw)
    return parsed.isoformat()[:7]


def parse_rows(kind: Source, content: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff")), strict=True)
    required = {"month", "mrr_usd"} if kind == "revenue" else {"date", "stars", "body"}
    seen = set()
    rows = []
    try:
        headers = reader.fieldnames or []
        if not required.issubset(headers):
            raise HTTPException(422, "Required CSV columns: " + ", ".join(sorted(required)) + ".")
        if len(headers) != len(set(headers)):
            raise ValueError("Duplicate headers")
        for row in reader:
            if None in row or any(row[key] is None for key in required):
                raise ValueError("Missing or extra columns")
            if kind == "revenue":
                month = month_value(row["month"])
                dollars = Decimal(row["mrr_usd"].strip())
                if not dollars.is_finite() or not 0 <= dollars <= 1_000_000_000_000:
                    raise ValueError("MRR out of range")
                if month in seen:
                    raise ValueError("Duplicate month")
                seen.add(month)
                rows.append({"month": month, "mrr_cents": rounded_cents(dollars * 100)})
            else:
                month = month_value(row["date"])
                stars = int(row["stars"])
                body = row["body"].strip()
                if not 1 <= stars <= 5 or not body or len(body) > 4000:
                    raise ValueError("Invalid rating or review")
                mood, topic = classify(stars, body)
                rows.append({"month": month, "sentiment": mood, "topic": topic})
            if len(rows) > 5000:
                raise ValueError("Too many rows")
    except (ValueError, csv.Error, InvalidOperation) as exc:
        raise HTTPException(422, f"Check the values on CSV line {reader.line_num}. "
                            "Use valid dates, one MRR value per month, or ratings from 1 to 5.") from exc
    if len(rows) < (2 if kind == "revenue" else 1):
        raise HTTPException(422, "Import at least two months of MRR or one review.")
    return sorted(rows, key=lambda row: row["month"])


def read_indexes(profile):
    with database() as db:
        records = db.execute("SELECT kind, payload FROM evidence WHERE company=?",
                             (profile["id"],)).fetchall()
    return {row["kind"]: json.loads(row["payload"]) for row in records}


@router.get("/evidence")
def source_index(profile=Depends(signed_in)):
    return {kind: record["source"] for kind, record in read_indexes(profile).items()}


@router.post("/evidence/{kind}")
def save_source(kind: Source, data: SourceInput, profile=Depends(signed_in)):
    if data.url:
        try:
            link = urlsplit(data.url)
            if kind != "reviews" or link.scheme != "https" or not link.hostname or link.username or link.password:
                raise ValueError("Invalid URL")
        except ValueError as exc:
            raise HTTPException(422, "Link a public HTTPS review feed.") from exc
    rows = parse_rows(kind, data.csv)
    source = {"name": PurePosixPath(data.name.replace("\\", "/")).name,
              "url": data.url, "kind": kind, "rows": len(rows),
              "processing": "Validated monthly CSV" if kind == "revenue" else
              "Validated review rows, then scored stars and keywords",
              "imported_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    with database() as db:
        db.execute("""INSERT INTO evidence(company,kind,payload) VALUES (?,?,?)
                      ON CONFLICT(company,kind) DO UPDATE SET payload=excluded.payload""",
                   (profile["id"], kind, json.dumps({"source": source, "rows": rows})))
    return source


@router.get("/provider-keys")
def key_index(request: Request, _profile=Depends(signed_in)):
    configured = overrides(request.cookies.get(SESSION, ""))
    return {provider: "Session key" if provider in configured else
            "Server key" if os.getenv(f"{provider.upper()}_API_KEY", "").strip() else "No key"
            for provider in ("gemini", "openai")}


@router.post("/provider-keys")
def save_keys(data: KeyUpdate, request: Request, profile=Depends(signed_in)):
    changes = {key: val.get_secret_value().strip() if val else ""
               for key, val in data if key in data.model_fields_set}
    if any(key and (not key.isascii() or not key.isprintable() or any(c.isspace() for c in key))
           for key in changes.values()):
        raise HTTPException(422, "Paste a provider key without spaces.")
    overrides(request.cookies.get(SESSION, ""), changes)
    return key_index(request, profile)


def tool(name: str, detail: str, status: str = "completed") -> dict:
    return {"tool": name, "detail": detail, "status": status}


def benchmark_rows(question, entries, selected=None):
    named = named_prices(question, entries)
    if named:
        return named
    if re.search(r"\b(all|every)\b", question, re.I):
        selected = None
    return [entry for entry in entries if "cents" in entry and
            (selected is None or entry["source"] == selected)]


def pricing_report(entries, monthly_cents):
    chart_data = {
        "id": "competitor_prices", "label": "Published monthly plan prices (USD)",
        "unit": "usd_cents", "kind": "bar",
        "points": [{"label": "Our listed plan", "value": monthly_cents}] + [
            {"label": f"{entry['name']} · {entry['plan']}", "value": entry["cents"]}
            for entry in entries
        ],
    }
    return {"competitors": entries, "charts": {chart_data["id"]: chart_data},
            "selected_chart": chart_data["id"], "monthly_cents": monthly_cents}


def price_trace(entries):
    traces = []
    for row in entries:
        verification = row.get("verification")
        if verification == "user reported":
            label = "User-reported price"
        elif verification == "verified web source":
            label = f"Verified web source ({row.get('source_kind') or 'web'})"
        else:
            label = "Official pricing page"
        traces.append(tool(label, f"{row['name']} · {row['url']} · captured {row['observed_at']}"))
    return traces


@router.post("/competitors/refresh")
def refresh_competitors(profile=Depends(signed_in),
                        interpreter: GeminiInterpreter = Depends(get_interpreter)):
    entries = tracked(profile)
    if not entries:
        raise HTTPException(422, "Scan for competitors before refreshing prices.")
    curated = {entry["source"] for entry in entries if entry["source"] in SOURCES}
    discovered = [entry for entry in entries if entry["source"] not in SOURCES]
    curated_failures = refresh(keys=curated) if curated else {}
    curated_updated = len(curated - curated_failures.keys())
    online = refresh_discovered(discovered, interpreter=interpreter)
    return {
        "updated": curated_updated + online["updated"],
        "failed": sorted(list(curated_failures.keys()) + online["failed"]),
        "models": {**{key: "fixed_monthly" for key in (curated - curated_failures.keys())},
                   **online["models"]},
    }


class FetchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(min_length=1, max_length=253)


@router.post("/competitors/fetch")
def fetch_competitor_price(data: FetchRequest, profile=Depends(signed_in),
                           interpreter: GeminiInterpreter = Depends(get_interpreter)):
    if data.source in SOURCES:
        failures = refresh(keys={data.source})
        if failures:
            return {"source": data.source, "status": "unavailable", "detail": failures[data.source]}
        entry = next((e for e in tracked(profile) if e["source"] == data.source), None)
        return {"source": data.source, "status": "updated", "observation": entry}
    entry = next((e for e in tracked(profile) if e["source"] == data.source), None)
    if not entry:
        raise HTTPException(404, "Track the competitor before fetching pricing.")
    return fetch_and_save(entry, interpreter=interpreter)


class PriceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(min_length=1, max_length=253)
    plan: str = Field(min_length=1, max_length=100)
    monthly_cents: int = Field(strict=True, ge=0, le=100_000_000)
    url: str = Field(max_length=2000)


@router.post("/competitors/price")
def save_competitor_price(data: PriceInput, profile=Depends(signed_in)):
    if data.source in SOURCES:
        raise HTTPException(422, "Refresh curated prices from their official pages.")
    entry = next((e for e in tracked(profile) if e["source"] == data.source), None)
    if not entry:
        raise HTTPException(404, "Track the competitor before adding a price.")
    try:
        link = urlsplit(data.url)
        domain = urlsplit("https://" + data.source).hostname
        host = link.hostname or ""
        if (link.scheme != "https" or link.username or link.password or not domain or
                not (host == domain or host.endswith("." + domain)) or not data.plan.strip()):
            raise ValueError("Invalid source")
    except ValueError as exc:
        raise HTTPException(422, "Use an HTTPS page on the tracked company's domain.") from exc
    previous = ({key: entry[key] for key in ("observed_at", "cents")} if "cents" in entry and entry.get("plan") == data.plan.strip() else None)
    updated = {**entry, "url": data.url, "plan": data.plan.strip(), "cents": data.monthly_cents,
               "observed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "previous": previous, "verification": "user reported"}
    with database() as db:
        rows = db.execute("SELECT domain,details FROM tracked WHERE company=?", (profile["id"],)).fetchall()
        for row in rows:
            if json.loads(row["details"])["source"] == data.source:
                db.execute("UPDATE tracked SET details=? WHERE company=? AND domain=?",
                           (json.dumps(updated), profile["id"], row["domain"]))
                break
    return updated


def review_periods(rows):
    counts = {}
    for row in rows:
        month = row["month"]
        bucket = counts.setdefault(month, {"month": month, "total": 0, "negative": 0, "topics": {}})
        bucket["total"] += 1
        if row["sentiment"] == "negative":
            bucket["negative"] += 1
            topic = row["topic"]
            bucket["topics"][topic] = bucket["topics"].get(topic, 0) + 1
    for bucket in counts.values():
        bucket["negative_percent"] = round(100 * bucket["negative"] / bucket["total"], 1)
    return list(counts.values())


def chart(chart_id, rows, label, unit, field):
    return {"id": chart_id, "label": label, "unit": unit, "kind": "bar" if unit == "percent" else "line",
            "points": [{"label": row["month"], "value": row[field]} for row in rows]}
