"""Optional FastAPI HTTP wrapper around `c_retrieval.pipeline.retrieve()`.

Requires `fastapi` (and `uvicorn` to serve) from `requirements-optional.txt`.
Core `c_retrieval` remains pure Python standard library and never imports this module.

Trust boundary rule:
- `Identity` is constructed EXCLUSIVELY by `identity_provider` from trusted upstream
  platform/API-gateway context (default: `X-Platform-User-Id`, `X-Platform-Tenant-Id`,
  `X-Platform-Subjects` headers injected by the platform gateway).
- The JSON request body strictly forbids `identity`, `user_id`, `tenant_id`, `roles`,
  or `subjects` (`extra="forbid"`), preventing caller role spoofing.
"""
from __future__ import annotations

import os
import uuid
from typing import Callable, Optional

from fastapi import FastAPI, Request
from pydantic import BaseModel, ConfigDict, Field

from .config import Config
from .kb import MockKB, SearchableKB, load_chunks
from .models import Budget, Identity, Refinement, RetrievalRequest
from .pipeline import retrieve


class BudgetPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deadline_ms: int = 1500
    max_chunks: int = 30


class RefinementPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attempt: int
    missing_information: list[str] = Field(default_factory=list)
    seen_chunk_ids: list[str] = Field(default_factory=list)


class RetrieveHTTPBody(BaseModel):
    """Caller request payload. Never accepts identity, tenant, or role fields."""

    model_config = ConfigDict(extra="forbid")

    request_id: Optional[str] = None
    trace_id: Optional[str] = None
    query: str
    budget: Optional[BudgetPayload] = None
    refinement: Optional[RefinementPayload] = None


def header_identity_provider(http_request: Request) -> Optional[Identity]:
    """Extracts platform-authenticated `Identity` from upstream API gateway headers.

    In production, the API Gateway strips incoming `X-Platform-*` headers from untrusted
    clients and injects verified identity headers after AuthN/AuthZ.
    """
    user_id = (http_request.headers.get("X-Platform-User-Id") or "").strip()
    tenant_id = (http_request.headers.get("X-Platform-Tenant-Id") or "").strip()
    raw_subjects = http_request.headers.get("X-Platform-Subjects") or ""
    subjects = frozenset(s.strip() for s in raw_subjects.split(",") if s.strip())
    if not user_id or not tenant_id or not subjects:
        return None
    return Identity(user_id=user_id, tenant_id=tenant_id, subjects=subjects)


def create_app(
    kb: SearchableKB,
    config: Config = Config(),
    identity_provider: Callable[[Request], Optional[Identity]] = header_identity_provider,
) -> FastAPI:
    """Creates a thin FastAPI application wrapping `retrieve(request, kb, config)`."""
    app = FastAPI(title="Grounded RAG Harness — Component C Retrieval Service", version="0.1.0")

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/retrieve")
    def retrieve_endpoint(body: RetrieveHTTPBody, http_request: Request) -> dict:
        identity = identity_provider(http_request)
        req_id = body.request_id or f"req-{uuid.uuid4().hex[:8]}"
        trc_id = body.trace_id or http_request.headers.get("X-Trace-Id") or f"trace-{uuid.uuid4().hex[:8]}"
        budget = (
            Budget(deadline_ms=body.budget.deadline_ms, max_chunks=body.budget.max_chunks)
            if body.budget is not None
            else Budget()
        )
        refinement = (
            Refinement(
                attempt=body.refinement.attempt,
                missing_information=tuple(body.refinement.missing_information),
                seen_chunk_ids=frozenset(body.refinement.seen_chunk_ids),
            )
            if body.refinement is not None
            else None
        )
        req = RetrievalRequest(
            request_id=req_id,
            trace_id=trc_id,
            query=body.query,
            identity=identity,
            budget=budget,
            refinement=refinement,
        )
        return retrieve(req, kb, config).to_dict()

    return app


def build_demo_app() -> FastAPI:
    """ASGI factory over `mocks/mock_kb.json` (`uvicorn c_retrieval.http_app:build_demo_app --factory`)."""
    mock_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "mocks", "mock_kb.json"))
    return create_app(MockKB(load_chunks(mock_path)))
