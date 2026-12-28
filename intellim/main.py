"""Run the Power SI dashboard and retention analysis on one local server."""

import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import main as power, gemini, radar, storefront
from intellim import activity, discovery, market, workspace
from intellim.config import settings
from intellim.saas_api import router
from intellim.state_manager import StateManager

state_manager = StateManager()


async def monitor_market(minutes):
    if market.context(state_manager):
        try:
            await asyncio.to_thread(discovery.discover, state_manager)
            if not discovery.page_monitor():
                await asyncio.to_thread(activity.refresh, state_manager)
        except Exception:
            logging.exception(
                "Initial market update failed. The scheduled refresh will retry."
            )
    loop = asyncio.get_running_loop()
    next_scan = loop.time() + minutes * 60
    while True:
        await asyncio.sleep(min(60, max(0, next_scan - loop.time())))
        try:
            due = loop.time() >= next_scan
            if due:
                next_scan = loop.time() + minutes * 60
            for state in (state_manager, *workspace.company_stores()):
                try:
                    await asyncio.to_thread(
                        discovery.monitor if due else discovery.retry_search, state
                    )
                except Exception:
                    logging.exception("Market refresh failed for one workspace.")
        except Exception:
            logging.exception("Market refresh failed. Retrying at the next interval.")


@asynccontextmanager
async def lifespan(application):
    minutes = int(os.getenv("INTELLIM_FEEDBACK_MINUTES", "60"))
    task = (
        asyncio.create_task(monitor_market(max(minutes, 15))) if minutes > 0 else None
    )
    try:
        yield
    finally:
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


app = FastAPI(title="Power SI", lifespan=lifespan)
app.include_router(router(state_manager))
app.mount("/assets", StaticFiles(directory=settings.BASE_DIR / "web"), name="assets")


@app.middleware("http")
async def privacy(request: Request, call_next):
    if (
        request.method not in ("GET", "HEAD", "OPTIONS")
        and request.headers.get("sec-fetch-site") == "cross-site"
    ):
        return JSONResponse(
            {"detail": "Cross-site submission rejected."}, status_code=403
        )
    if (
        request.url.path.rstrip("/")
        in ("/api/competitors/fetch", "/api/competitors/refresh")
        and not discovery.page_monitor()
    ):
        return JSONResponse(
            {
                "detail": "Publisher page checks are disabled. Open Market radar for updates."
            },
            status_code=422,
        )
    token = radar.page_checks.set(discovery.page_monitor())
    try:
        response = await call_next(request)
    finally:
        radar.page_checks.reset(token)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/health")
def health():
    return {
        "status": "ok",
        "db_path": state_manager.db_path,
        "page_monitor": discovery.page_monitor(),
    }


@app.get("/", include_in_schema=False)
def story():
    return FileResponse(settings.BASE_DIR / "web/story.html")


@app.get("/tools", include_in_schema=False)
def tools():
    return FileResponse(settings.BASE_DIR / "web/index.html")


@app.get("/revenue.css", include_in_schema=False)
def theme():
    return FileResponse(
        settings.BASE_DIR / ".bridge/revenue.css", media_type="text/css"
    )


app.get("/desk", include_in_schema=False)(power.dashboard)
power.app.dependency_overrides[gemini.get_interpreter] = workspace.interpreter
app.mount("/storefront", storefront.app)
app.mount("/", power.app)
