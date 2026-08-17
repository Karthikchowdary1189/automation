"""
main.py — FastAPI application entry point.

Lifespan:
  - startup: initialise DB, start background workers
  - shutdown: workers are cancelled gracefully

Why asyncio.create_task for workers?
  They run in the same event loop as FastAPI, share the same process,
  and restart automatically with the app. For production, a separate
  process (Celery, ARQ, etc.) would be more robust, but for this
  single-process deployment on Render, this is correct and simple.
"""
import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.database import init_db
from app.routes import rules, stats, webhook
from app.workers.dm_worker import run_dm_worker
from app.workers.reconciliation_worker import run_reconciliation_worker
from app.routes.webhook import recover_unprocessed_events

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

_background_tasks: list[asyncio.Task] = []


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown logic."""
    # ── Startup ───────────────────────────────────────────────────────────────
    logger.info("LinkPlease starting up…")
    await init_db()

    recovered = await recover_unprocessed_events()
    logger.info("Recovered %s unprocessed webhook event(s)", recovered)

    # Start background workers as asyncio tasks
    _background_tasks.append(asyncio.create_task(run_dm_worker(), name="dm_worker"))
    _background_tasks.append(
        asyncio.create_task(run_reconciliation_worker(), name="reconciliation_worker")
    )
    logger.info("Background workers started")

    yield  # ── App is running ─────────────────────────────────────────────────

    # ── Shutdown ──────────────────────────────────────────────────────────────
    logger.info("LinkPlease shutting down…")
    for task in _background_tasks:
        task.cancel()
    await asyncio.gather(*_background_tasks, return_exceptions=True)
    logger.info("Background workers stopped")


app = FastAPI(
    title="LinkPlease",
    description="Keyword-triggered DM automation for PseudoGram comments",
    version="1.0.0",
    lifespan=lifespan,
)

# Register routers
app.include_router(rules.router)
app.include_router(webhook.router)
app.include_router(stats.router)


@app.get("/health")
async def health():
    """Health check endpoint — useful for deployment platforms."""
    return {"status": "ok"}
