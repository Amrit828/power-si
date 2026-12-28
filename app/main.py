from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from app.demo import DEMO_INPUT, demo_context
from app.gemini import GeminiError, GeminiInterpreter, Interpretation, get_interpreter
from app.scenarios import SimulationInput, SimulationResult, simulate

app = FastAPI(title="SaaS What-If API", version="0.1.0")
STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
def dashboard() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class AskResult(BaseModel):
    source: str = "synthetic_demo"
    model: str
    interpretation: Interpretation
    validation_error: str | None = None
    simulation: SimulationResult | None = None


@app.exception_handler(GeminiError)
async def gemini_error_handler(_request: Request, error: GeminiError) -> JSONResponse:
    return JSONResponse(status_code=error.status_code, content={"detail": str(error)})


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/demo")
def get_demo() -> dict:
    return {"context": demo_context(), "simulation": simulate(DEMO_INPUT)}


@app.post("/api/simulate")
def run_simulation(data: SimulationInput) -> SimulationResult:
    return simulate(data)


@app.post("/api/ask")
def ask(
    request: AskRequest,
    interpreter: Annotated[GeminiInterpreter, Depends(get_interpreter)],
) -> AskResult:
    interpretation = interpreter.interpret(request.question)
    if interpretation.status == "needs_clarification":
        return AskResult(model=interpreter.model, interpretation=interpretation)

    try:
        data = SimulationInput.model_validate(
            {**DEMO_INPUT.model_dump(), **interpretation.overrides()}
        )
    except ValidationError as exc:
        detail = exc.errors(include_context=False, include_input=False, include_url=False)[0]["msg"]
        return AskResult(
            model=interpreter.model,
            interpretation=interpretation,
            validation_error=detail.removeprefix("Value error, "),
        )

    return AskResult(
        model=interpreter.model,
        interpretation=interpretation,
        simulation=simulate(data),
    )
