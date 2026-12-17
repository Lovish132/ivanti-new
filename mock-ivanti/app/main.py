"""Mock Ivanti Neurons for ITSM - ITSM Demo Console (Mock).

Serves:
  * the mock tenant's OData REST API     /api/odata/businessobject/...  (+ /HEAT prefix)
  * the agent console / mailbox UI       /ui/...
  * console, admin, quick-action and email-form APIs /api/ui, /api/admin, /api/actions, /api/email
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .api import actions, admin, email, notes, ui
from .config import BASE_DIR, get_settings
from .db import init_db
from .ivanti_client.base import IvantiError
from .odata.router import build_router
from .runtime import get_runtime
from .seed import seed_if_empty
from .tenant import store
from .workflow.engine import workflow_engine
from .workflow.triggers import register_triggers
from .wsc.connection import WscError

settings = get_settings()
logging.basicConfig(level=settings.app.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("mock-ivanti")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db(reset=settings.app.reset_db_on_start)
    if seed_if_empty():
        log.info("Mock tenant seeded from %s", settings.app.seed_file)
    rt = get_runtime()
    store.clear_hooks()
    store.add_create_hook(workflow_engine.on_create)
    store.add_update_hook(workflow_engine.on_update)
    register_triggers()
    await workflow_engine.start()
    log.info("Active env=%s ivanti_mode=%s wsc=%s", rt.active_env, rt.env.ivanti.mode, rt.env.wsc.base_url)
    yield
    await workflow_engine.stop()


app = FastAPI(title=settings.app.title, version="1.0.0", lifespan=lifespan,
              description="Mock of an ITSM tenant (business objects, OData REST API, Email Listener, "
                          "workflows) used to demonstrate the dynamic translation integration.")

for prefix in settings.mock_odata.serve_prefixes:
    app.include_router(build_router(prefix.rstrip("/")))
app.include_router(ui.router)
app.include_router(admin.router)
app.include_router(admin.demo_router)
app.include_router(actions.router)
app.include_router(email.router)
app.include_router(notes.router)

STATIC_DIR = Path(BASE_DIR) / "ui" / "static"
app.mount("/ui", StaticFiles(directory=STATIC_DIR, html=True), name="ui")


@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse("/ui/console.html")


@app.get("/health", tags=["ops"])
async def health():
    rt = get_runtime()
    return {"status": "ok", "active_env": rt.active_env, "ivanti_mode": rt.env.ivanti.mode}


@app.exception_handler(IvantiError)
async def ivanti_error(_: Request, exc: IvantiError):
    return JSONResponse(status_code=502, content={"detail": exc.message, "ivanti": exc.to_dict()})


@app.exception_handler(WscError)
async def wsc_error(_: Request, exc: WscError):
    return JSONResponse(status_code=502, content={"detail": f"{exc.code}: {exc.message}"})
