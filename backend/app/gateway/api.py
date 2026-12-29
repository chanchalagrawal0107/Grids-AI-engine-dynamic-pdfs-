"""/v1/ai/* — tenant-authenticated gateway endpoints."""
import json
import sqlite3
from collections.abc import Iterator

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from ..auth import current_tenant
from ..db import get_db
from . import usage
from .router import TenantPolicy
from .schemas import IMPLEMENTED_CAPABILITIES, EmbedRequest, EmbedResponse, GenerateRequest, GenerateResponse
from .service import Gateway


def sse(events: Iterator[dict]) -> StreamingResponse:
    """Server-Sent Events: one `event:` + `data:` (JSON) block per gateway event."""
    def body():
        for e in events:
            data = {k: (v.model_dump(mode="json") if hasattr(v, "model_dump") else v) for k, v in e.items() if k != "type"}
            yield f"event: {e['type']}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
    return StreamingResponse(body(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

router = APIRouter(prefix="/v1/ai", tags=["ai-gateway"])


def gateway(request: Request) -> Gateway:
    return request.app.state.gateway


def policy_of(tenant: sqlite3.Row) -> TenantPolicy:
    providers = tenant["ai_providers"]
    return TenantPolicy(
        tenant_id=tenant["id"],
        allow_override=bool(tenant["ai_allow_override"]),
        providers={p.strip() for p in providers.split(",") if p.strip()} if providers else None,
        budget_usd=tenant["monthly_budget_usd"] if "monthly_budget_usd" in tenant.keys() else None,
        token_quota=tenant["monthly_token_quota"] if "monthly_token_quota" in tenant.keys() else None,
    )


@router.get("/providers")
def list_providers(tenant=Depends(current_tenant), gw: Gateway = Depends(gateway)):
    policy = policy_of(tenant)
    return {"providers": [{**p, "allowed": policy.providers is None or p["name"] in policy.providers} for p in gw.provider_status()]}


@router.get("/models")
def list_models(tenant=Depends(current_tenant), gw: Gateway = Depends(gateway)):
    policy, live = policy_of(tenant), gw.live_state()
    models = []
    for m in gw.registry.models:
        allowed = policy.providers is None or m.provider in policy.providers
        models.append({
            **m.model_dump(include={"id", "provider", "model", "context_tokens", "status", "default", "notes"}),
            "capabilities": sorted(m.capabilities),
            "languages": sorted(m.languages),
            "preferred_languages": sorted(m.preferred_languages),
            "pricing": None if m.price_input_per_mtok is None else {"input_per_mtok": m.price_input_per_mtok, "output_per_mtok": m.price_output_per_mtok, "effective": m.price_effective, "currency": "USD"},
            "allowed": allowed,
            "routable": allowed and m.status == "available" and m.provider in live.configured and m.provider not in live.open_circuits and m.id not in live.unavailable_models,
        })
    return {"implemented_capabilities": sorted(IMPLEMENTED_CAPABILITIES), "models": models}


@router.get("/health")
def ai_health(_tenant=Depends(current_tenant), gw: Gateway = Depends(gateway)):
    return gw.health()


@router.post("/generate", response_model=GenerateResponse)
def generate(body: GenerateRequest, request: Request, tenant=Depends(current_tenant), gw: Gateway = Depends(gateway)):
    # Sync endpoint: FastAPI runs it in the threadpool, so a slow model doesn't block the event loop.
    if body.stream:
        events = gw.stream(body, policy_of(tenant), request.state.request_id)
        first = next(events)  # routing errors surface here as normal HTTP errors, before the stream starts
        return sse(_prepend(first, events))
    return gw.generate(body, policy_of(tenant), request.state.request_id)


def _prepend(first: dict, rest: Iterator[dict]) -> Iterator[dict]:
    yield first
    yield from rest


@router.post("/embeddings", response_model=EmbedResponse)
def embeddings(body: EmbedRequest, request: Request, tenant=Depends(current_tenant), gw: Gateway = Depends(gateway)):
    return gw.embed(body, policy_of(tenant), request.state.request_id)


@router.get("/usage")
def get_usage(
    since: str | None = Query(None, description="ISO timestamp (UTC), e.g. 2026-12-01 or 2026-12-01T00:00:00"),
    limit: int = Query(50, ge=1, le=500),
    tenant=Depends(current_tenant),
    conn: sqlite3.Connection = Depends(get_db),
):
    return {"tenant_id": tenant["id"], **usage.summary(conn, tenant["id"], since.replace("T", " ") if since else None, limit),
            "budget": usage.budget(conn, policy_of(tenant))}
