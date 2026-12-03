"""Signed-in customers' own records, for questions like "what's the status of my claim?" (BR-AS-06).

The assistant never queries another service's database. It calls the policy, claims and payment APIs with the customer's
own bearer token, so those services apply their normal ownership rules and return only that customer's records. From each
record it keeps an allow-list of fields: numbers, plan, status, dates and amounts. Member names, health flags, claim types
and descriptions, nominees, KYC data and payment-provider details are dropped before anything reaches the model.
"""

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from .retrieval import tokenize

log = logging.getLogger("assistant.account")

# Allow-lists (camelCase, as the services return them). Anything not listed here is never forwarded.
POLICY_FIELDS = (
    "policyNo",
    "planName",
    "status",
    "startDate",
    "endDate",
    "sumInsured",
    "remainingSumInsured",
    "claimsApprovedTotal",
    "renewalOpen",
)
APPLICATION_FIELDS = ("applicationNo", "planName", "status", "sumInsured", "premiumTotal", "submittedAt", "createdAt")
CLAIM_FIELDS = ("claimNo", "policyNo", "incidentDate", "claimedAmount", "approvedAmount", "status", "createdAt")
PAYMENT_FIELDS = ("paymentNo", "purpose", "amount", "refundedAmount", "status", "createdAt")

SECTIONS: tuple[tuple[str, str, tuple[str, ...], str], ...] = (
    # (key, title, allowed fields, portal page)
    ("policies", "Your policies", POLICY_FIELDS, "/policies"),
    ("applications", "Your applications", APPLICATION_FIELDS, "/applications"),
    ("claims", "Your claims", CLAIM_FIELDS, "/claims"),
    ("payments", "Your payments", PAYMENT_FIELDS, "/payments"),
)

_RECORD_NO = re.compile(r"\b(POL|APP|CLM|PAY)[-/ ]?\d", re.IGNORECASE)
_PERSONAL = frozenset({"my", "mine", "i", "me", "i'm", "im"})
_TOPICS = {
    "policies": {"policy", "renew", "renewal", "expire", "expiry", "cover", "active", "activation", "sum", "insured"},
    "applications": {"application", "apply", "applied", "underwriting", "approved", "approval", "rejected", "submitted"},
    "claims": {"claim", "claimed", "settlement", "settled", "reimbursement"},
    "payments": {"payment", "pay", "paid", "refund", "refunded", "receipt", "premium", "owe", "due"},
}


def is_account_question(question: str) -> bool:
    """True when the question is about the asker's own records ("my claim", "did I pay", "POL-2026-0001")."""
    words = set(re.findall(r"[a-z']+", question.lower()))
    return bool(words & _PERSONAL) or bool(_RECORD_NO.search(question))


def topics_for(question: str) -> set[str]:
    words = set(tokenize(question)) | set(re.findall(r"[a-z]+", question.lower()))
    found = {k for k, vocab in _TOPICS.items() if words & vocab}
    return found or {k for k, *_ in SECTIONS}  # "what's my status?" -> everything


def allow(record: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    return {f: record[f] for f in fields if record.get(f) is not None}


@dataclass
class AccountSnapshot:
    records: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    unavailable: list[str] = field(default_factory=list)

    def render(self, topics: set[str] | None = None) -> str:
        lines: list[str] = []
        for key, title, _fields, _page in SECTIONS:
            if topics is not None and key not in topics:
                continue
            if key in self.unavailable:
                lines.append(f"{title}: not available right now.")
                continue
            rows = self.records.get(key, [])
            if not rows:
                lines.append(f"{title}: none.")
                continue
            lines.append(f"{title}:")
            lines += ["- " + "; ".join(f"{k}: {v}" for k, v in r.items()) for r in rows]
        return "\n".join(lines)

    def pages(self, topics: set[str]) -> list[tuple[str, str]]:
        return [(title, page) for key, title, _f, page in SECTIONS if key in topics]


AccountFetcher = Callable[[str], AccountSnapshot]


def http_account_fetcher(
    policy_url: str,
    claims_url: str,
    payment_url: str,
    timeout: float = 4.0,
    limit: int = 10,
    transport: httpx.BaseTransport | None = None,
) -> AccountFetcher:
    endpoints = {
        "policies": f"{policy_url.rstrip('/')}/api/v1/policies",
        "applications": f"{policy_url.rstrip('/')}/api/v1/applications",
        "claims": f"{claims_url.rstrip('/')}/api/v1/claims",
        "payments": f"{payment_url.rstrip('/')}/api/v1/payments",
    }
    allowed = {key: fields for key, _t, fields, _p in SECTIONS}

    def fetch(token: str) -> AccountSnapshot:
        snap = AccountSnapshot()
        headers = {"authorization": f"Bearer {token}"}
        with httpx.Client(timeout=timeout, transport=transport) as client:
            for key, url in endpoints.items():
                try:
                    r = client.get(url, headers=headers, params={"pageSize": limit})
                    r.raise_for_status()
                    items = r.json().get("items", [])
                except (httpx.HTTPError, ValueError) as exc:
                    log.warning("Could not read %s for the assistant (%s)", key, type(exc).__name__)
                    snap.unavailable.append(key)
                    continue
                snap.records[key] = [allow(i, allowed[key]) for i in items]
        return snap

    return fetch
