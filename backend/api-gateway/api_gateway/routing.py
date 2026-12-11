"""Route table and access policy. Business authorization stays in the services; this is the coarse outer gate."""

import re

ROUTES: list[tuple[str, str]] = [
    ("/.well-known/", "auth"),
    ("/api/v1/auth/", "auth"),
    ("/api/v1/users", "auth"),
    ("/api/v1/roles", "auth"),
    ("/api/v1/customers", "customer"),
    ("/api/v1/categories", "product"),
    ("/api/v1/plans", "product"),
    ("/api/v1/tax-settings", "product"),
    ("/api/v1/quotes", "quotation"),
    ("/api/v1/applications", "policy"),
    ("/api/v1/policies", "policy"),
    ("/api/v1/payments", "payment"),
    ("/api/v1/refunds", "payment"),
    ("/api/v1/claims", "claims"),
    ("/api/v1/documents", "document"),
    ("/api/v1/notifications", "notification"),
    ("/api/v1/delivery-logs", "notification"),
    ("/api/v1/audit-records", "audit"),
    ("/api/v1/assistant", "assistant"),
    ("/api/v1/ai", "agent"),  # multi-agent AI (ADR-021)
]

PUBLIC: list[tuple[str, re.Pattern[str]]] = [
    ("GET", re.compile(r"^/\.well-known/jwks\.json$")),
    (
        "POST",
        re.compile(r"^/api/v1/auth/(register|verify-email|customer/login|staff/login|refresh|logout|password/forgot|password/reset)$"),
    ),
    ("GET", re.compile(r"^/api/v1/(categories|plans)(/.*)?$")),
    ("POST", re.compile(r"^/api/v1/quotes/estimate$")),
    ("GET", re.compile(r"^/api/v1/documents/download/[^/]+$")),
    ("POST", re.compile(r"^/api/v1/payments/webhooks/[a-z]+$")),
    ("POST", re.compile(r"^/api/v1/assistant/ask$")),
    ("GET", re.compile(r"^/api/v1/ai/health$")),
]

BLOCKED = [re.compile(r"(^|/)internal(/|$)"), re.compile(r"^/api/v1/auth/service-token$")]
STAFF_ONLY = (
    "/api/v1/users",
    "/api/v1/roles",
    "/api/v1/audit-records",
    "/api/v1/delivery-logs",
    "/api/v1/refunds",
    "/api/v1/tax-settings",
    "/api/v1/ai/claims",  # Claims Analysis Agent: claims staff only (checked again in agent-service)
)
# Assistant endpoints that may call an LLM get their own, stricter per-IP limit; the rest (conversations, documents) use the general one.
ASSISTANT = re.compile(r"^/api/v1/(assistant/(ask|chat)|ai/(chat|documents/verify|claims/analyze))$")
AUTH_SENSITIVE = re.compile(r"^/api/v1/auth/(register|customer/login|staff/login|password/forgot|password/reset|verify-email)$")


def resolve(path: str) -> str | None:
    for prefix, service in ROUTES:
        if path == prefix.rstrip("/") or path.startswith(prefix if prefix.endswith("/") else prefix + "/") or path == prefix:
            return service
    return None


def is_public(method: str, path: str) -> bool:
    return any(method == m and p.match(path) for m, p in PUBLIC)


def is_blocked(path: str) -> bool:
    return any(p.search(path) for p in BLOCKED)


def is_staff_only(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") for p in STAFF_ONLY)
