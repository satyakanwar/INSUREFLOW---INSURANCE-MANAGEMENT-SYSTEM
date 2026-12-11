"""API Gateway. Run: uvicorn api_gateway.main:create_application --factory --app-dir backend/api-gateway --port 8000"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.concurrency import run_in_threadpool

from insureflow_common.context import get_correlation_id
from insureflow_common.errors import AppError, ForbiddenError, UnauthorizedError, error_body, install_error_handlers
from insureflow_common.http import ServiceTokenProvider
from insureflow_common.logging_setup import configure_logging
from insureflow_common.middleware import CorrelationIdMiddleware
from insureflow_common.security import Principal, TokenVerifier

from .config import Settings
from .ratelimit import RateLimiter
from .routing import ASSISTANT, AUTH_SENSITIVE, is_blocked, is_public, is_staff_only, resolve

log = logging.getLogger("gateway")
HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
    "content-encoding",
}
STATS_SERVICES = ("auth", "customer", "product", "quotation", "policy", "payment", "claims", "document", "notification", "audit")


def create_application(
    settings: Settings | None = None,
    *,
    verifier: TokenVerifier | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    token_provider: Any = None,
) -> FastAPI:
    settings = settings or Settings()
    settings.assert_production_safe()
    upstreams = settings.upstreams()
    verifier = verifier or TokenVerifier(
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
        jwks_url=settings.auth_jwks_url,
        public_key_path=settings.jwt_public_key_path,
    )
    tokens = token_provider or ServiceTokenProvider(settings.auth_service_url, settings.service_client_id, settings.service_client_secret)
    limiter = RateLimiter()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(settings.service_name, settings.log_level, settings.log_json)
        app.state.http = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.upstream_timeout_seconds, connect=3.0), transport=transport, follow_redirects=False
        )
        log.info("Gateway started; upstreams: %s", upstreams)
        yield
        await app.state.http.aclose()

    app = FastAPI(
        title="InsureFlow API Gateway",
        version="1.0.0",
        lifespan=lifespan,
        description="Single entry point. Routes /api/v1/* to the owning service after authentication and coarse authorization.",
        docs_url="/docs" if settings.app_env != "prod" else None,
        redoc_url=None,
    )
    if settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["authorization", "content-type", "idempotency-key", "x-correlation-id"],
        )
    app.add_middleware(CorrelationIdMiddleware)
    install_error_handlers(app)

    def client_ip(request: Request) -> str:
        if settings.trust_forwarded_for:
            fwd = request.headers.get("x-forwarded-for")
            if fwd:
                return fwd.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    async def authenticate(request: Request) -> Principal | None:
        auth = request.headers.get("authorization", "")
        if not auth.lower().startswith("bearer "):
            return None
        return await run_in_threadpool(verifier.verify, auth[7:].strip())

    @app.get("/health", tags=["health"])
    @app.get("/health/live", tags=["health"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "api-gateway"}

    @app.get("/health/services", tags=["health"])
    async def health_services(request: Request) -> JSONResponse:
        async def ping(name: str, url: str) -> tuple[str, str]:
            try:
                r = await request.app.state.http.get(f"{url}/health/ready", timeout=3.0)
                return name, "up" if r.status_code == 200 else f"degraded ({r.status_code})"
            except httpx.HTTPError:
                return name, "down"

        results = dict(await asyncio.gather(*(ping(n, u) for n, u in upstreams.items())))
        ok = all(v == "up" for v in results.values())
        return JSONResponse({"status": "ok" if ok else "degraded", "services": results}, status_code=200 if ok else 503)

    @app.get("/api/v1/admin/dashboard", tags=["admin"])
    async def dashboard(request: Request) -> dict[str, Any]:
        """Read-only composition of each service's /internal/stats. No business rules here."""
        principal = await authenticate(request)
        if principal is None:
            raise UnauthorizedError("Authentication required")
        if not principal.is_staff or not principal.has("reports:read"):
            raise ForbiddenError("You do not have permission for this action")
        token = await run_in_threadpool(tokens)

        async def fetch(name: str) -> tuple[str, Any]:
            try:
                r = await request.app.state.http.get(
                    f"{upstreams[name]}/internal/stats",
                    headers={"authorization": f"Bearer {token}", "x-correlation-id": get_correlation_id() or ""},
                    timeout=5.0,
                )
                return name, r.json() if r.status_code == 200 else {"error": r.status_code}
            except httpx.HTTPError:
                return name, {"error": "unavailable"}

        return dict(await asyncio.gather(*(fetch(n) for n in STATS_SERVICES)))

    @app.get("/api-docs", response_class=HTMLResponse, include_in_schema=False)
    async def api_docs() -> str:
        links = "".join(f'<li><a href="{u}/docs">{n}-service</a> <code>{u}</code></li>' for n, u in upstreams.items())
        return (
            f"<html><head><title>InsureFlow API docs</title></head><body style='font-family:sans-serif;max-width:720px;margin:40px auto'>"
            f"<h1>InsureFlow API documentation</h1><p>Each service publishes OpenAPI docs (local/dev only):</p><ul>{links}</ul>"
            f"<p>Clients must call the gateway at <code>/api/v1/...</code>; service ports are private in production.</p></body></html>"
        )

    @app.api_route("/{full_path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    async def proxy(full_path: str, request: Request) -> Response:
        path = "/" + full_path
        method = request.method
        if is_blocked(path):
            raise AppError("Not found", code="NOT_FOUND", status_code=404)
        service = resolve(path)
        if service is None:
            raise AppError("Not found", code="NOT_FOUND", status_code=404)
        ip = client_ip(request)
        if method == "POST" and AUTH_SENSITIVE.match(path):
            bucket, limit = f"auth:{ip}", settings.auth_rate_limit_per_minute
        elif method == "POST" and ASSISTANT.match(path):
            bucket, limit = f"assistant:{ip}", settings.assistant_rate_limit_per_minute
        else:
            bucket, limit = f"all:{ip}", settings.rate_limit_per_minute
        retry = limiter.check(bucket, limit)
        if retry is not None:
            return JSONResponse(
                error_body("RATE_LIMITED", "Too many requests. Please slow down."), status_code=429, headers={"Retry-After": str(retry)}
            )
        if not is_public(method, path):
            principal = await authenticate(request)
            if principal is None:
                raise UnauthorizedError("Authentication required")
            if principal.is_service:
                raise ForbiddenError("Service tokens cannot be used through the gateway")
            if is_staff_only(path) and not principal.is_staff:
                raise ForbiddenError("Staff account required")
        headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP_BY_HOP}
        headers["x-correlation-id"] = get_correlation_id() or ""
        headers["x-forwarded-for"] = ip
        headers["x-forwarded-proto"] = request.url.scheme
        body = await request.body()
        try:
            upstream = await request.app.state.http.request(
                method,
                f"{upstreams[service]}{path}",
                params=request.query_params,
                content=body,
                headers=headers,
                timeout=(
                    settings.assistant_timeout_seconds
                    if service == "assistant"
                    else settings.agent_timeout_seconds
                    if service == "agent"
                    else httpx.USE_CLIENT_DEFAULT
                ),
            )
        except httpx.TimeoutException:
            return JSONResponse(error_body("UPSTREAM_TIMEOUT", f"{service} service timed out"), status_code=504)
        except httpx.HTTPError:
            log.warning("Upstream %s unavailable for %s %s", service, method, path)
            return JSONResponse(error_body("DEPENDENCY_UNAVAILABLE", f"{service} service is unavailable"), status_code=503)
        out = Response(content=upstream.content, status_code=upstream.status_code)
        for k, v in upstream.headers.multi_items():
            if k.lower() not in HOP_BY_HOP and k.lower() != "x-correlation-id":
                out.headers.append(k, v)
        return out

    return app
