import csv
import io
import json
from datetime import date
from typing import Annotated, Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Body,
    Depends,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
)
from pydantic import Field, ValidationError
from app.feedback import ReviewIndex

from intellim import (
    activity,
    analyst,
    discovery,
    examples,
    investigation,
    market,
    offer_questions,
    offers,
    retention,
    retention_csv,
    saas,
    sentiment,
    workspace,
)
from intellim.connectors import monthly_retention, payment_signals
from intellim.quantiles import QuantileForecast
from intellim.unit_economics import Scenario
from intellim.upstream_agent import Ask, run


class Account(saas.Schema):
    customer_id: saas.Label
    signup_date: date


class Payment(saas.Schema):
    customer_id: saas.Label
    payment_date: date
    payment_status: Literal["paid", "failed"]
    amount: saas.Amount
    plan_change_type: str = ""


class PaymentBatch(saas.Schema):
    as_of: date
    accounts: list[Account] = Field(min_length=1)
    payments: list[Payment] = Field(min_length=1)


class AccountMonth(saas.Schema):
    customer_id: saas.Label
    month: date
    active_mrr: saas.Amount
    expansion_mrr: saas.Amount
    contraction_mrr: saas.Amount
    active_flag: Literal[0, 1]
    churn_flag: Literal[0, 1]


def checked(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ValidationError as exc:
        raise HTTPException(
            422, exc.errors(include_input=False, include_context=False)
        ) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def router(guest):
    api = APIRouter(prefix="/api", tags=["SaaS decisions"])

    def resolve(profile: Annotated[dict | None, Depends(workspace.accounts.active)]):
        return workspace.state_for(profile, guest)

    scope = Depends(resolve)

    @api.post("/analysis/retention/import")
    def retention_files(
        customers: UploadFile | None = None,
        reviews: UploadFile | None = None,
        product: str | None = Form(None, max_length=8000),
        preview: bool = False,
        state=scope,
    ):
        # Validate both uploads before changing the workspace.
        current = retention_csv.saved(state)
        details = (
            checked(saas.Product.model_validate_json, product) if product else None
        )
        if details and not customers and market.context(state):
            if market.identity(details.model_dump()) != market.identity(market.context(state)):
                raise HTTPException(422, "Choose a customer CSV for the new product.")
        snapshots = {}
        review_index = ReviewIndex()
        if customers:
            history = checked(
                retention_csv.customers, customers.file.read(retention_csv.LIMIT + 1),
                snapshots=snapshots,
            )
        else:
            history = current.get("history", [])
        if reviews:
            comments = checked(
                retention_csv.reviews, reviews.file.read(retention_csv.LIMIT + 1),
                snapshots=snapshots, index=review_index,
            )
        else:
            comments = [] if customers else current.get("reviews", [])
        counts = (
            retention_csv.comparison(history)
            if history
            else retention.balances(state, retention.Request())
        )
        if not counts:
            raise HTTPException(422, "Choose a customer CSV with at least two dates.")
        duplicates = review_index.duplicates if reviews or customers else current.get("duplicates", 0)
        if not preview:
            if details:
                if state.get_state("saas_profile"):
                    prior = saas.profile(state)
                    checked(
                        saas.set_profile,
                        state,
                        prior.model_copy(update=details.model_dump()),
                    )
                else:
                    state.set_state("saas_product", details.model_dump_json())
            state.set_state(
                retention_csv.key(state),
                json.dumps({"history": history, "reviews": comments, "duplicates": duplicates}),
            )
        return {
            "snapshots": len(history),
            "counts": counts,
            "reviews": len(comments),
            "duplicates": duplicates,
            "linked": sum("outcome" in row for row in comments),
            "matched": len(retention_csv.in_period(comments, counts)),
            "dated": bool(comments and "day" in comments[0]),
        }

    @api.post("/analysis/retention")
    def retention_story(
        query: retention.Request,
        tasks: BackgroundTasks,
        profile: Annotated[dict | None, Depends(workspace.accounts.active)],
        state=scope,
    ):
        product = market.context(state) or {}
        same_company = profile and product.get("company", "").casefold() == profile["company"].casefold()
        imports = workspace.review_labels(profile) if same_company and query.mode == "auto" else []
        result = checked(retention.build, state, query, imports)
        if result["status"] == "pending":
            if analyst.configured():
                tasks.add_task(discovery.discover, state)
            else:
                result["status"] = "offline"
        return result

    @api.post("/analysis/diagnose")
    def explain(query: investigation.Investigation, state=scope):
        return checked(investigation.investigate, state, query)

    @api.post("/analysis/compare")
    def compare_offers(data: offers.Offer):
        return checked(offers.compare, data)

    @api.post("/analysis/interpret")
    def interpret_offer(edit: offer_questions.Edit):
        return checked(offer_questions.apply, edit)

    @api.post("/analysis/reviews")
    def review(data: investigation.Review, state=scope):
        return checked(investigation.add_review, state, data)

    @api.get("/analysis/example.csv")
    def sample_subscriptions():
        return Response(
            investigation.sample_csv(),
            media_type="text/csv",
            headers={
                "Content-Disposition": "attachment; filename=example-subscriptions.csv"
            },
        )

    @api.post("/analysis/ledger")
    def subscriptions(
        file: UploadFile, currency: str = Query(pattern="^[A-Z]{3}$"), state=scope
    ):
        return checked(
            investigation.import_csv, state, file.file.read(10_000_001), currency
        )

    def calibration(state):
        active = state.get_state("saas_active")
        with state._conn() as db:
            row = db.execute(
                "SELECT metadata FROM saas_models WHERE version=?", (active,)
            ).fetchone()
        return {
            "version": active,
            "horizons": json.loads(row[0]).get("calibration", {}) if row else {},
        }

    @api.get("/saas/calibration")
    def calibration_report(state=scope):
        return calibration(state)

    @api.post("/saas/demo")
    def demo(request: examples.Replay, state=scope):
        return checked(examples.replay, state.db_path, request)

    @api.get("/saas/sentiment")
    def feedback(days: int = 90, state=scope):
        if not 1 <= days <= 730:
            raise HTTPException(422, "Select 1 to 730 days")
        return sentiment.report(state, days=days)

    @api.post("/saas/sentiment/refresh")
    def refresh_feedback(state=scope):
        return sentiment.refresh_feedback(state)

    @api.post("/saas/sentiment/import")
    def review_import(batch: sentiment.ImportReviews, state=scope):
        return {
            "processed": checked(
                sentiment.save, state, batch.company, batch.source, batch.reviews
            )
        }

    @api.put("/saas/product")
    def save_product(value: saas.Product, tasks: BackgroundTasks, state=scope):
        if state.get_state("saas_profile"):
            current = saas.profile(state)
            checked(
                saas.set_profile, state, current.model_copy(update=value.model_dump())
            )
        else:
            state.set_state("saas_product", value.model_dump_json())
        if market.current(state)["status"] in ("pending", "failed"):
            tasks.add_task(discovery.discover, state)
        return value

    @api.put("/saas/profile")
    def save_profile(value: saas.Profile, tasks: BackgroundTasks, state=scope):
        prior = json.loads(
            state.get_state("saas_profile") or state.get_state("saas_product", "{}")
        )
        value = value.model_copy(
            update={
                k: prior[k]
                for k in saas.Product.model_fields
                if k in prior and k not in value.model_fields_set
            }
        )
        saved = checked(saas.set_profile, state, value)
        if market.current(state)["status"] in ("pending", "failed"):
            tasks.add_task(discovery.discover, state)
        return saved

    @api.get("/saas/discovery")
    def progress(state=scope):
        return market.current(state)

    @api.get("/saas/activity")
    def recent_activity(state=scope):
        return activity.report(state)

    @api.post("/saas/activity")
    def refresh_activity(state=scope):
        return activity.refresh(state, force=True)

    @api.post("/saas/research")
    def check_citations(state=scope):
        return checked(discovery.research_now, state)

    @api.post("/saas/discovery", status_code=202)
    def rediscover(tasks: BackgroundTasks, state=scope):
        if not market.context(state):
            raise HTTPException(422, "Save a product description or website first.")
        record = market.current(state)
        if record["status"] in ("ready", "partial", "failed"):
            discovery.save(state, market.context(state), record | {"status": "pending"})
        tasks.add_task(discovery.discover, state)
        return progress(state)

    @api.get("/saas")
    def overview(state=scope):
        urls, _ = market.scope(state)
        checks = {
            r["url"]: r["status"]
            for r in json.loads(state.get_state("radar_refresh", "[]"))
        }
        with state._conn() as db:
            has_ledger = (
                db.execute(
                    "SELECT 1 FROM runtime_state WHERE state_key=?", (investigation.ledger_key(state),)
                ).fetchone()
                is not None
            )
            pages = [
                {
                    "url": r["url"],
                    "checked": r["checked"],
                    "last_failed": checks.get(r["url"]) == "failed",
                    "observed": json.loads(r["payload"]),
                }
                for r in db.execute("SELECT * FROM radar_pages")
                if urls is None or r["url"] in urls
            ]
        return {
            "discovery": progress(state),
            "activity": activity.report(state),
            "page_monitor": discovery.page_monitor(),
            "has_ledger": has_ledger,
            "legacy_ledger": not has_ledger and bool(state.get_state("analysis_ledger")),
            "llm_configured": analyst.configured(),
            "analyst_provider": analyst.provider()
            if analyst.provider() in ("gemini", "local", "freellmapi")
            else "off",
            "sentiment": sentiment.report(state),
            "calibration": calibration(state),
            "profile": json.loads(state.get_state("saas_profile", "null")),
            "product": market.context(state),
            "pages": pages,
            "events": saas.events(state),
            "rows": saas.metrics(state),
            "active": state.get_state("saas_active"),
            "previous": state.get_state("saas_previous"),
            "drift": json.loads(state.get_state("saas_drift", "null")),
        }

    @api.post("/saas/metrics")
    def snapshots(
        rows: Annotated[list[dict], Body(min_length=1, max_length=50000)], state=scope
    ):
        return checked(saas.ingest, state, rows)

    @api.post("/saas/csv")
    def csv_file(file: UploadFile, state=scope):
        raw = file.file.read(10_000_001)
        if len(raw) > 10_000_000:
            raise HTTPException(413, "CSV exceeds 10 MB")
        try:
            rows = list(
                csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
            )
        except (UnicodeError, csv.Error) as exc:
            raise HTTPException(422, "Expected a UTF-8 CSV") from exc
        return checked(saas.ingest, state, rows)

    @api.post("/saas/payments")
    def payments(batch: PaymentBatch, state=scope):
        data = batch.model_dump(mode="json")
        ids = {a.customer_id for a in batch.accounts}
        if len(ids) != len(batch.accounts) or any(
            p.customer_id not in ids for p in batch.payments
        ):
            raise HTTPException(422, "Duplicate or missing account")
        result = checked(
            payment_signals, data["accounts"], data["payments"], batch.as_of
        )
        summary = {
            "as_of": data["as_of"],
            "accounts": len(ids),
            "failures_90d": sum(r["payment_failures_90d"] for r in result),
        }
        state.set_state("saas_payment_signals", json.dumps(summary))
        return {"summary": summary, "accounts": result}

    @api.post("/saas/retention")
    def save_retention(
        rows: Annotated[list[AccountMonth], Body(min_length=1)], state=scope
    ):
        results = checked(monthly_retention, [r.model_dump(mode="json") for r in rows])
        state.set_state("saas_monthly_retention", json.dumps(results))
        return results

    @api.post("/saas/events")
    def record(event: saas.Event, state=scope):
        with state._conn() as db:
            cur = db.execute(
                "INSERT OR IGNORE INTO saas_events(day,tier,kind,source,evidence) VALUES(?,?,?,?,?)",
                (
                    str(event.day),
                    event.tier,
                    event.kind,
                    event.source,
                    json.dumps(event.description),
                ),
            )
            return {"inserted": bool(cur.rowcount)}

    @api.post("/saas/radar")
    def radar(state=scope):
        return discovery.monitor(state, pages_only=True)

    @api.post("/saas/ask")
    def ask(request: Ask, state=scope):
        return checked(run, QuantileForecast(state), request)

    @api.post("/saas/simulate")
    def simulate(scenario: Scenario, state=scope):
        return ask(
            Ask(question="Simulate", mode="simulate", scenario=scenario, use_llm=False),
            state,
        )

    @api.post("/saas/models/train")
    def train(state=scope):
        trace = []
        forecast = QuantileForecast(state)
        checked(forecast.project, 1, lambda k, v: trace.append({k: v}), retrain=True)
        return {"active": state.get_state("saas_active"), "trace": trace}

    @api.post("/saas/models/rollback")
    def rollback(state=scope):
        previous = state.get_state("saas_previous")
        if not previous:
            raise HTTPException(409, "No earlier model")
        state.set_state("saas_active", previous)
        state.set_state("saas_previous", "")
        return {"active": previous}

    return api
