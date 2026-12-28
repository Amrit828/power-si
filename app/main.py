import re
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from app.demo import ACCOUNTS, DEMO_INPUT, demo_context
from app.accounts import active, router, tracked
from app.assistant_analysis import router as analysis_router
from app.diagnosis import investigate
from app.evidence import (benchmark_rows, price_trace, pricing_report, route_question,
                          router as evidence_router, tool)
from app.gemini import GeminiError, GeminiInterpreter, Interpretation, get_interpreter
from app.radar import SOURCES, named_prices
from app.scenarios import SimulationInput, SimulationResult, simulate

app = FastAPI(title="SaaS What-If API", version="0.1.0")
STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.include_router(router)
app.include_router(evidence_router)
app.include_router(analysis_router)


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    if request.url.path == "/api/provider-keys":
        return JSONResponse({"detail": "Check the format of the provider keys."}, status_code=422)
    if request.url.path in ("/api/register", "/api/login"):
        return JSONResponse({"detail": "Check your email, password length and company details."}, status_code=422)
    return await request_validation_exception_handler(request, exc)


@app.middleware("http")
async def private_api(request: Request, call_next):
    if request.method == "POST" and request.headers.get("sec-fetch-site") == "cross-site":
        return JSONResponse({"detail": "Cross-site submission rejected."}, status_code=403)
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/", include_in_schema=False)
def dashboard() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    benchmark: str | None = None
    observed_at: str | None = None
    extra_cancellations: int = Field(default=0, ge=0, le=20, strict=True)
    mode: Literal["diagnose", "auto", "infer"] = "auto"


class AskResult(BaseModel):
    source: str = "synthetic_demo"
    model: str
    interpretation: Interpretation
    validation_error: str | None = None
    simulation: SimulationResult | None = None
    trace: list[dict] = Field(default_factory=list)
    benchmark: dict | None = None


@app.exception_handler(GeminiError)
async def gemini_error_handler(_request: Request, error: GeminiError) -> JSONResponse:
    return JSONResponse(status_code=error.status_code,
                        content={"detail": str(error), "trace": error.attempts})


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


def defaults(profile):
    if not profile:
        return DEMO_INPUT
    price = profile["monthly_cents"]
    return DEMO_INPUT.model_copy(update={"monthly_price_cents": price,
                                         "rival_price_cents": round(price * 0.8)})


@app.get("/api/demo")
def get_demo(profile=Depends(active)) -> dict:
    data = defaults(profile)
    context = demo_context()
    if profile:
        context["company"] = profile["company"]
        context["history"] = [{**row, "mrr_cents": row["customers"] * data.monthly_price_cents}
                              for row in context["history"]]
        context["previous_mrr_cents"] = context["history"][-2]["mrr_cents"]
        context["current_mrr_cents"] = context["history"][-1]["mrr_cents"]
        context["competitor_evidence"].update(previous_price_cents=data.monthly_price_cents,
                                              current_price_cents=data.rival_price_cents)
    return {"context": context, "simulation": simulate(data), "profile": profile}


@app.get("/api/subscriptions")
def get_subscriptions(profile=Depends(active)) -> dict:
    price = defaults(profile).monthly_price_cents
    return {"company": profile["company"] if profile else "Power SI", "source": "synthetic_demo",
            "year": 2026, "accounts": [{**row, "monthly_cents": price} for row in ACCOUNTS]}


@app.get("/api/competitors")
def competitors(profile=Depends(active)) -> list[dict]:
    return [{**entry, "refreshable": True, "curated": entry["source"] in SOURCES}
            for entry in tracked(profile)]


@app.post("/api/simulate")
def run_simulation(data: SimulationInput) -> SimulationResult:
    return simulate(data)


@app.post("/api/ask")
def ask(
    request: AskRequest,
    interpreter: Annotated[GeminiInterpreter, Depends(get_interpreter)],
    profile=Depends(active),
) -> AskResult | dict:
    retrospective = re.search(
        r"\b(what happened|why did|why is|what caused|diagnose|how did|explain the drop)\b",
        request.question, re.I,
    )
    plan = None
    entries = tracked(profile) if request.mode == "infer" or request.benchmark else []
    routing = []
    if request.mode == "infer":
        try:
            plan = route_question(request.question, interpreter, demo=True)
        except GeminiError:
            if not retrospective:
                raise
            routing.append(tool("Question routing", "Recognized a retrospective question locally."))
        else:
            routing.append(tool("Question routing", f"{interpreter.model} · {plan.intent}"))
    if plan and plan.intent == "clarify":
        return {"error": plan.clarification or "Ask about the demo activity, a pricing benchmark, or a scenario.",
                "trace": routing + interpreter.attempts}
    if plan and plan.intent == "competitors":
        prices = benchmark_rows(request.question, entries, request.benchmark)
        if not prices:
            return {"error": "No captured prices for this competitor selection.", "trace": routing + interpreter.attempts}
        return {"pricing": {**pricing_report(prices, defaults(profile).monthly_price_cents),
                            "trace": routing + interpreter.attempts + price_trace(prices)}}
    if request.mode == "diagnose" or (plan.intent == "historical" if plan else retrospective):
        diagnosis = investigate(profile, request.question, interpreter, request.extra_cancellations)
        prices = named_prices(request.question, entries)
        if entries and not prices and re.search(r"\b(rival|competitors?)\b", request.question, re.I):
            prices = benchmark_rows(request.question, entries, request.benchmark)
        return {"diagnosis": diagnosis, "trace": [
            *routing,
            tool("Synthetic subscription ledger", "Counted cancellations and lost MRR."),
            tool("Review sentiment", "Compared sample and submitted demo reviews by month."),
            *interpreter.attempts,
            *price_trace(prices),
        ], "competitors": prices}
    assumptions = defaults(profile).model_dump()
    reference = "fictional rival"
    named = named_prices(request.question, entries) if plan else []
    if len(named) > 1:
        return {"error": "Name one benchmark to use for the match scenario.",
                "trace": routing + interpreter.attempts}
    entry = named[0] if named else None
    if entry is None and request.benchmark is not None:
        entry = next((item for item in entries if item["source"] == request.benchmark), None)
        if not entry or "cents" not in entry or entry["observed_at"] != request.observed_at:
            raise HTTPException(409, "Reload the dashboard to select a current benchmark.")
    if entry:
        assumptions["rival_price_cents"] = entry["cents"]
        reference = f"{entry['name']} {entry['plan']}"
    interpretation = interpreter.interpret(request.question, reference, assumptions["rival_price_cents"],
                                           assumptions["monthly_price_cents"])
    if interpretation.status == "needs_clarification":
        return AskResult(model=interpreter.model, interpretation=interpretation, trace=routing + interpreter.attempts)

    try:
        data = SimulationInput.model_validate(
            {**assumptions, **interpretation.overrides()}
        )
    except ValidationError as exc:
        detail = exc.errors(include_context=False, include_input=False, include_url=False)[0]["msg"]
        return AskResult(
            model=interpreter.model,
            interpretation=interpretation,
            validation_error=detail.removeprefix("Value error, "),
            trace=routing + interpreter.attempts,
        )

    return AskResult(
        model=interpreter.model,
        interpretation=interpretation,
        simulation=simulate(data),
        benchmark=entry,
        trace=[
            *routing,
            tool("Demo assumptions", "Used synthetic Power SI subscriptions and retention assumptions."),
            *([tool("Competitor price observation", f"{entry['url']} · {entry['observed_at']}")]
              if entry else []),
            *interpreter.attempts,
            tool("Decimal scenario calculator", "Computed retained customers, MRR and cash."),
        ],
    )
