from __future__ import annotations

import re
import uuid

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse

from app.api import (
    accounting,
    agent_files,
    auth,
    catalog,
    dashboard,
    devices,
    health,
    integrations,
    invoice_notes,
    invoices,
    market,
    partners,
    project,
    reports,
    salad,
    undo,
    users,
)
from app.api.deps import SAFE_METHODS
from app.core.config import Settings, get_settings
from app.core.security import HashingBusyError

REQUEST_ID_RE = re.compile(r"[A-Za-z0-9-]{8,64}")

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    docs = settings.enable_api_docs
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        docs_url="/api/docs" if docs else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if docs else None,
    )

    if settings.is_production:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Content-Type", "X-CSRF-Token"],
        )

    app.state.settings = settings

    @app.middleware("http")
    async def origin_guard(request: Request, call_next) -> Response:  # noqa: ANN001
        """Reject state-changing API calls from other sites (defence in depth on top of the
        SameSite=Strict cookie and the CSRF header)."""
        if request.method not in SAFE_METHODS and request.url.path.startswith("/api/"):
            origin = request.headers.get("origin")
            if origin is not None and origin.rstrip("/") not in settings.trusted_origins:
                return JSONResponse(status_code=403, content={"detail": "origin_not_allowed"})
            if request.headers.get("sec-fetch-site") == "cross-site":
                return JSONResponse(status_code=403, content={"detail": "origin_not_allowed"})
        return await call_next(request)

    @app.middleware("http")
    async def request_id(request: Request, call_next) -> Response:  # noqa: ANN001
        """The request id is always made here: it goes into the audit log and is the key "undo"
        groups an action's rows by, so a client must never choose it. An id the client sent is
        kept apart (`client_request_id`, echoed as X-Client-Request-ID) for matching up logs."""
        rid = uuid.uuid4().hex
        request.state.request_id = rid
        incoming = request.headers.get("x-request-id", "")
        client_rid = incoming if REQUEST_ID_RE.fullmatch(incoming) else None
        request.state.client_request_id = client_rid
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        if client_rid:
            response.headers["X-Client-Request-ID"] = client_rid
        return response

    @app.exception_handler(HashingBusyError)
    async def hashing_busy(_request: Request, _exc: HashingBusyError) -> Response:
        return JSONResponse(status_code=503, content={"detail": "busy"},
                            headers={"Retry-After": "5"})

    @app.middleware("http")
    async def security_headers(request: Request, call_next) -> Response:  # noqa: ANN001
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        if settings.is_production:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(users.router)
    app.include_router(partners.router)
    app.include_router(invoices.router)
    app.include_router(invoice_notes.router)
    app.include_router(undo.router)
    app.include_router(accounting.router)
    app.include_router(devices.router)
    app.include_router(catalog.router)
    app.include_router(reports.router)
    app.include_router(dashboard.router)
    app.include_router(integrations.router)
    app.include_router(project.router)
    app.include_router(market.router)
    app.include_router(agent_files.router)
    app.include_router(salad.router)
    return app


app = create_app()
