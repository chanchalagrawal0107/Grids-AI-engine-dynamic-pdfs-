import logging
import os
import re
import threading
import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .auth import current_tenant
from .config import VERSION, Settings
from .db import connect, get_db, migrate
from .documents.api import router as documents_router
from .documents.pipeline import make_ingest_handler
from .learning.api import router as learning_router
from .studio.api import router as studio_router
from .knowledge.api import router as knowledge_router
from .knowledge.pipeline import make_knowledge_handler
from .studio.pipeline import make_studio_handler
from .tutor.api import router as tutor_router
from .gateway.api import router as gateway_router
from .gateway.providers import build_providers
from .gateway.registry import Registry
from .gateway.schemas import GatewayError
from .gateway.service import Gateway
from .jobs import JobRunner
from .storage import Storage
from .webhooks import notify, router as webhooks_router

# No-op if the host already configured logging. Log lines carry ids/status/timings only, never payloads or keys.
logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("grids")
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


def error_body(category: str, message: str, request_id: str | None, **extra) -> dict:
    return {"error": {"category": category, "message": message, "request_id": request_id, **extra}}


def create_app(settings: Settings | None = None, gateway: Gateway | None = None) -> FastAPI:
    settings = settings or Settings()
    conn = connect(settings.db_path)
    migrate(conn)
    conn.close()

    app = FastAPI(title="Grids AI Engine", version=VERSION)
    app.state.settings = settings
    warm = gateway is None and os.environ.get("GATEWAY_WARMUP", "1") != "0"
    if gateway is None:
        registry = Registry.load()
        gateway = Gateway(registry, build_providers(list(registry.providers)), settings.db_path)
    app.state.gateway = gateway
    app.state.warmup = threading.Thread(target=gateway.warm_up, name="grids-warmup", daemon=True) if warm else None
    if app.state.warmup:  # first question after a restart should not wait for the model to load (README §T.4)
        app.state.warmup.start()
    app.state.storage = Storage(settings.data_dir)
    app.state.jobs = JobRunner(settings.db_path)
    app.state.jobs.register("ingest_document", make_ingest_handler(app.state))
    app.state.jobs.register("studio", make_studio_handler(app.state))
    app.state.jobs.register("knowledge", make_knowledge_handler(app.state))
    app.state.jobs.listeners.append(lambda job, status, error: notify(settings.db_path, job, status, error))
    app.state.jobs.start()
    app.include_router(gateway_router)
    app.include_router(documents_router)
    app.include_router(learning_router)
    app.include_router(tutor_router)
    app.include_router(studio_router)
    app.include_router(knowledge_router)
    app.include_router(webhooks_router)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-Id"],
    )

    @app.middleware("http")
    async def request_id(request: Request, call_next):
        rid = request.headers.get("x-request-id", "")
        if not _SAFE_REQUEST_ID.match(rid):  # caller-supplied ids end up in logs; accept only safe ones
            rid = str(uuid.uuid4())
        request.state.request_id = rid
        response = await call_next(request)
        response.headers["X-Request-Id"] = rid
        return response

    @app.exception_handler(GatewayError)
    async def gateway_error(request: Request, exc: GatewayError):
        rid = getattr(request.state, "request_id", None)
        return JSONResponse(error_body(exc.category.value, exc.message, rid, attempts=[a.model_dump() for a in exc.attempts]), status_code=exc.status)

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        # Runs outside the request-id middleware, so the header is set here; no stack trace leaves the server.
        rid = getattr(request.state, "request_id", None)
        log.exception("unhandled error request=%s", rid)
        return JSONResponse(error_body("internal", "Internal server error", rid), status_code=500, headers={"X-Request-Id": rid} if rid else None)

    @app.get("/v1/health")
    def health(conn=Depends(get_db)):
        conn.execute("SELECT 1")
        return {"status": "ok", "version": VERSION, "db": "ok"}

    @app.get("/v1/me")
    def me(tenant=Depends(current_tenant)):
        return {"tenant_id": tenant["id"], "name": tenant["name"]}

    static = os.environ.get("STATIC_DIR")  # production: serve the built frontend from the same origin (Dockerfile)
    if static and Path(static).is_dir():
        app.mount("/", StaticFiles(directory=static, html=True), name="web")

    return app


app = create_app()
