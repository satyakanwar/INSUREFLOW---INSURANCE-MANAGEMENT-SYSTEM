"""Tool: the approved plan catalogue in product-service (public, active plans only).

Used to recognise plan names in a question and to return side-by-side comparisons built only from catalogue data,
never from the model's own knowledge.
"""

import re
import threading
import time
from dataclasses import dataclass
from typing import Any

from .http import StepLog, UserTokenCaller

# Fields copied from product-service PlanOut into a comparison (allow-list; nothing else is forwarded)
COMPARE_FIELDS = (
    "code",
    "name",
    "planType",
    "categoryName",
    "sumInsuredOptions",
    "minEntryAge",
    "maxEntryAge",
    "maxMembers",
    "policyTermYears",
    "startingPremiumHint",
)
COMPARE_WORDS = re.compile(r"\b(compare|comparison|versus|vs\.?|difference|differences|better)\b", re.IGNORECASE)


# Words that describe a kind of plan rather than name one: they never identify a plan on their own.
GENERIC_WORDS = frozenset(
    [
        "health",
        "care",
        "plans",
        "plan",
        "family",
        "floater",
        "individual",
        "senior",
        "citizen",
        "critical",
        "illness",
        "insurance",
        "cover",
        "secure",
        "policy",
        "basic",
        "super",
        "premium",
        "standard",
        "medical",
        "hospital",
        "lump",
        "top-up",
        "topup",
    ]
)


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


@dataclass(frozen=True)
class PlanRef:
    id: str
    code: str
    name: str


class ProductTool:
    def __init__(self, caller: UserTokenCaller, cache_seconds: float) -> None:
        self.caller = caller
        self.cache_seconds = cache_seconds
        self._plans: list[PlanRef] = []
        self._loaded_at: float | None = None
        self._lock = threading.Lock()

    def active_plans(self, token: str, steps: StepLog) -> list[PlanRef]:
        with self._lock:
            if self._loaded_at is not None and time.monotonic() - self._loaded_at < self.cache_seconds:
                return self._plans
        data = self.caller.call("GET", "/api/v1/plans", token, steps, tool="product.list_plans", params={"pageSize": 100})
        plans = [PlanRef(str(p["id"]), str(p["code"]), str(p["name"])) for p in (data or {}).get("items", []) if p.get("isActive", True)]
        with self._lock:
            self._plans, self._loaded_at = plans, time.monotonic()
        return plans

    @staticmethod
    def mentioned(question: str, plans: list[PlanRef]) -> list[PlanRef]:
        """Plans named in the question, in catalogue order, no duplicates. A plan matches by its code, its full name, or
        a distinctive word of its name that no other plan uses ("carefirst", "Critical Guard"); case, spaces and hyphens
        are ignored. Generic words ("health", "family", "senior" ...) never match on their own."""
        q = question.lower()
        squashed = _squash(question)
        words = {p.id: {w for w in re.findall(r"[a-z0-9]+", p.name.lower()) if len(w) >= 5 and w not in GENERIC_WORDS} for p in plans}
        found: list[PlanRef] = []
        for p in plans:
            by_code = re.search(rf"(?<![a-z0-9-]){re.escape(p.code.lower())}(?![a-z0-9-])", q)
            # names match ignoring spaces, hyphens and case: "Family Shield Floater" = "FamilyShield Floater"
            by_name = len(_squash(p.name)) >= 6 and _squash(p.name) in squashed
            others = set().union(*(w for pid, w in words.items() if pid != p.id)) if len(plans) > 1 else set()
            by_word = any(w in squashed for w in words[p.id] - others)
            if by_code or by_name or by_word:
                found.append(p)
        return found

    def compare(self, token: str, plans: list[PlanRef], steps: StepLog) -> list[dict[str, Any]]:
        ids = ",".join(p.id for p in plans[:4])
        rows = self.caller.call("GET", "/api/v1/plans/compare", token, steps, tool="product.compare", params={"ids": ids})
        out: list[dict[str, Any]] = []
        for row in rows or []:
            item = {k: row.get(k) for k in COMPARE_FIELDS}
            item["coverage"] = [str(c.get("name")) for c in row.get("coverage") or [] if isinstance(c, dict)]
            item["exclusions"] = [str(x) for x in row.get("exclusions") or []]
            item["waitingPeriods"] = [
                {"condition": str(w.get("condition")), "months": w.get("months")}
                for w in row.get("waitingPeriods") or []
                if isinstance(w, dict)
            ]
            out.append(item)
        return out
