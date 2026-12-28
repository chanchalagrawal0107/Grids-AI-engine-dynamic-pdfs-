import uuid

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from .auth import current_tenant
from .config import VERSION, Settings
from .db import connect, get_db, migrate


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    conn = connect(settings.db_path)
    migrate(conn)
    conn.close()

    app = FastAPI(title="Grids AI Engine", version=VERSION)
    app.state.settings = settings
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-Id"],
    )

    @app.middleware("http")
    async def request_id(request: Request, call_next):
        rid = request.headers.get("x-request-id") or str(uuid.uuid4())
        request.state.request_id = rid
        response = await call_next(request)
        response.headers["X-Request-Id"] = rid
        return response

    @app.get("/v1/health")
    def health(conn=Depends(get_db)):
        conn.execute("SELECT 1")
        return {"status": "ok", "version": VERSION, "db": "ok"}

    @app.get("/v1/me")
    def me(tenant=Depends(current_tenant)):
        return {"tenant_id": tenant["id"], "name": tenant["name"]}

    return app


app = create_app()
