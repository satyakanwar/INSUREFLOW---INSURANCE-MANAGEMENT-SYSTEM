"""Claims Analysis Agent: explainable assistance for claims officers (ADR-021, Phase 4).

Gathers everything an officer would open one by one: the claim, the existing AI claim assessment (claims-service,
ADR-019), the policy, the plan's coverage and exclusions, the claim's documents and their verification reports, and
the document checklist. Then it summarises, lists issues with their source, and recommends the NEXT STEP:

    request_additional_information | further_investigation | human_review

It never approves, rejects, assigns, pays or requests anything: the tools it has can only read. The officer decides in
the existing claim review, and the confidence shown is about how complete this analysis is, not proof of anything.
"""

import logging
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.orm import Session

from insureflow_common.errors import AppError
from insureflow_common.llm.base import ChatModel
from insureflow_common.security import Principal

from ..tools.http import StepLog, ToolUnavailableError
from ..tools.records import RecordTools
from ..verification.checks import requirements_status
from ..verification.service import DocumentVerifier

log = logging.getLogger("agent.claims")

RULES_VERSION = "claims-analysis-2026-12-a"
NEXT_STEPS = ("request_additional_information", "further_investigation", "human_review")
NEXT_STEP_TEXT = {
    "request_additional_information": "Request additional information from the customer before deciding.",
    "further_investigation": "Investigate further before deciding: some findings need to be explained.",
    "human_review": "Ready for the claims officer's review. Nothing blocking was found by the automated checks.",
}
DECISION_NOTE = "This analysis does not approve or reject the claim. The claims officer decides in the claim review."
CONFIDENCE_NOTE = "How complete this analysis is (data available, documents readable). It is not the probability that the claim is valid."

# Findings that call for an explanation rather than just more paperwork
INVESTIGATE = frozenset(
    {
        "EDITED_PDF",
        "SUSPICIOUS_INSTRUCTIONS",
        "PATIENT_MISMATCH",
        "PATIENT_NAME_MISMATCH",
        "DOCUMENT_REUSED",
        "BILL_TOTAL_MISMATCH",
        "HOSPITAL_MISMATCH",
        "DATE_BEFORE_INCIDENT",
        "AMOUNT_BELOW_CLAIM",
        "OUTSIDE_POLICY_PERIOD",
        "POLICY_NOT_ACTIVE",
        "MEMBER_NOT_COVERED",
    }
)
_STOP = frozenset({"with", "from", "that", "this", "treatment", "disease", "diseases", "related", "except", "other", "any", "and"})


@dataclass
class Issue:
    code: str
    message: str
    source: str  # policy | plan | documents | claim assessment
    severity: str = "medium"  # high | medium | low

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message, "source": self.source, "severity": self.severity}


@dataclass
class Gathered:
    claim: dict[str, Any]
    assessment: dict[str, Any] | None = None
    policy: dict[str, Any] | None = None
    plan: dict[str, Any] | None = None
    documents: list[dict[str, Any]] = field(default_factory=list)  # verification reports (staff view)
    checklist: dict[str, Any] | None = None
    notes: list[str] = field(default_factory=list)
    unchecked: list[str] = field(default_factory=list)  # claim files that exist but could not be read (storage, access ...)


def _d(v: Any) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def _money(v: Any) -> Decimal | None:
    try:
        return Decimal(str(v)) if v is not None else None
    except InvalidOperation:
        return None


def _keywords(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", text.lower()) if len(w) >= 5 and w not in _STOP}


class ClaimAnalyzer:
    def __init__(self, records: RecordTools, verifier: DocumentVerifier, summary_model: ChatModel | None) -> None:
        self.records = records
        self.verifier = verifier
        self.summary_model = summary_model

    # ---------------------------------------------------------------------------------------------------- gather

    def gather(self, s: Session, token: str, claim_id: str, steps: StepLog, prechecked: list[dict[str, Any]] | None = None) -> Gathered:
        """`prechecked`: document reports the Document Verification Agent produced earlier in the same workflow
        (passed on by the supervisor), so the claim's documents are not listed and checked twice."""
        g = Gathered(claim=self.records.claim(token, claim_id, steps))  # 404 / 403 / 503 propagate: nothing to analyse
        c = g.claim
        try:
            g.assessment = self.records.claim_assessment(token, claim_id, steps)
        except (ToolUnavailableError, AppError) as exc:
            g.notes.append(f"Claim assessment unavailable ({type(exc).__name__})")
        try:
            g.policy = self.records.policy(token, str(c["policyId"]), steps)
            if g.policy.get("planId"):
                g.plan = self.records.plan(token, str(g.policy["planId"]), steps)
        except (ToolUnavailableError, AppError) as exc:
            g.notes.append(f"Policy or plan details unavailable ({type(exc).__name__}); coverage checks limited")
        try:
            g.checklist = self.records.claim_checklist(token, str(c.get("claimType") or "OTHER"), steps)
            docs = [] if prechecked is not None else self.records.claim_documents(token, c, self.verifier.workflow_max_documents, steps)
        except (ToolUnavailableError, AppError) as exc:
            g.notes.append(f"Claim documents unavailable ({type(exc).__name__})")
            docs = []
        if prechecked is not None:
            g.documents.extend(prechecked)
        for doc in docs:  # Document Verification Agent (cached per file; runs now for documents not checked yet)
            try:
                row = self.verifier.verify(s, token, None, _uuid(doc["id"]), steps, with_workflow=False, claim_id=claim_id)
                g.documents.append(row.report)
            except (ToolUnavailableError, AppError) as exc:
                name = str(doc.get("originalFilename") or doc["id"])
                g.unchecked.append(name)
                g.notes.append(f"{name} could not be checked: {_reason(exc)}")
        return g

    # ---------------------------------------------------------------------------------------------------- analyse

    def analyse(self, g: Gathered, today: date | None = None) -> dict[str, Any]:
        today = today or date.today()
        c = g.claim
        coverage_issues, coverage_status, coverage_checks = self._coverage(g)
        doc_issues, docs_status, missing_docs = self._documents(g)
        assessment_issues = self._assessment(g)
        issues = _dedupe(coverage_issues + doc_issues + assessment_issues)

        codes = {i.code for i in issues}
        if coverage_status == "outside_policy_terms" or codes & INVESTIGATE:
            next_step = "further_investigation"
        elif missing_docs or docs_status in ("unreadable", "review_required", "missing_documents"):
            next_step = "request_additional_information"
        else:
            next_step = "human_review"

        confidence = 0.95
        confidence -= 0.15 * len(missing_docs)
        confidence -= 0.1 * sum(1 for d in g.documents if d["documentStatus"] == "unreadable")
        confidence -= 0.05 * sum(1 for d in g.documents if d["documentStatus"] == "review_required")
        confidence -= 0.1 if g.assessment is None or not (g.assessment.get("latestCompleted")) else 0
        confidence -= 0.15 if g.policy is None else 0
        confidence = round(max(0.2, min(0.95, confidence)), 2)

        summary = self._summary(c, g)
        latest = (g.assessment or {}).get("latestCompleted") or {}
        return {
            "claimId": str(c["id"]),
            "claimNo": c.get("claimNo"),
            "claimStatus": c.get("status"),
            "claimSummary": summary,
            "coverageStatus": coverage_status,
            "coverageChecks": coverage_checks,
            "documentsStatus": docs_status,
            "documents": [
                {
                    "documentId": d["documentId"],
                    "fileName": d.get("fileName"),
                    "documentType": d.get("documentTypeLabel"),
                    "status": d["documentStatus"],
                    "missingFields": d.get("missingFields", []),
                    "findings": [i["message"] for i in d.get("inconsistencies", [])] + [f["message"] for f in d.get("reviewFlags", [])],
                }
                for d in g.documents
            ],
            "missingDocuments": missing_docs,
            "identifiedIssues": [i.as_dict() for i in issues],
            "recommendation": next_step,
            "recommendationText": NEXT_STEP_TEXT[next_step],
            "confidence": confidence,
            "confidenceNote": CONFIDENCE_NOTE,
            "assessmentReference": (
                {
                    "recommendation": latest.get("recommendation"),
                    "recommendedAmount": latest.get("recommendedAmount"),
                    "confidence": latest.get("confidence"),
                    "officerOutcome": (g.assessment or {}).get("aiOutcome"),
                    "note": "From the existing claim assessment (claims-service). Advisory only.",
                }
                if latest
                else None
            ),
            "explanation": _explanation(g),
            "notes": g.notes,
            "decisionNote": DECISION_NOTE,
            "rulesVersion": RULES_VERSION,
        }

    def _coverage(self, g: Gathered) -> tuple[list[Issue], str, list[dict[str, str]]]:
        c, p, plan = g.claim, g.policy, g.plan
        issues: list[Issue] = []
        checks: list[dict[str, str]] = []

        def check(code: str, ok: bool | None, detail: str) -> None:
            checks.append({"code": code, "result": "pass" if ok else ("verify" if ok is None else "fail"), "detail": detail})

        if p is None:
            check("POLICY_DETAILS", None, "Policy details could not be loaded")
            return issues, "requires_verification", checks
        incident, start, end = _d(c.get("incidentDate")), _d(p.get("startDate")), _d(p.get("endDate"))
        active = p.get("status") == "ACTIVE"
        check("POLICY_ACTIVE", active, f"Policy {p.get('policyNo')} is {p.get('status')}")
        if not active:
            issues.append(Issue("POLICY_NOT_ACTIVE", f"Policy {p.get('policyNo')} is {p.get('status')}", "policy", "high"))
        if incident and start and end:
            inside = start <= incident <= end
            check("IN_POLICY_PERIOD", inside, f"Incident {incident}; policy period {start} to {end}")
            if not inside:
                issues.append(
                    Issue(
                        "OUTSIDE_POLICY_PERIOD", f"Incident date {incident} is outside the policy period {start} to {end}", "policy", "high"
                    )
                )
        member_ids = {str(m.get("memberId")) for m in p.get("members") or []}
        covered = str(c.get("memberId")) in member_ids if member_ids else None
        check("MEMBER_COVERED", covered, f"Patient {c.get('memberName')} ({c.get('memberRelationship', '').lower() or 'member'})")
        if covered is False:
            issues.append(Issue("MEMBER_NOT_COVERED", f"{c.get('memberName')} is not a member of this policy", "policy", "high"))
        claimed, remaining = _money(c.get("claimedAmount")), _money(p.get("remainingSumInsured"))
        if claimed is not None and remaining is not None:
            within = claimed <= remaining
            check("SUM_INSURED", within, f"Claimed {claimed}; remaining sum insured {remaining}")
            if not within:
                issues.append(
                    Issue("EXCEEDS_SUM_INSURED", f"Claimed {claimed} is more than the remaining sum insured {remaining}", "policy")
                )
        if plan:
            diagnosis = _keywords(str(c.get("diagnosisSummary") or ""))
            for excl in plan.get("exclusions") or []:
                if diagnosis & _keywords(str(excl)):
                    issues.append(Issue("POSSIBLE_EXCLUSION", f"Diagnosis may relate to the plan exclusion: {excl}", "plan"))
            for wp in plan.get("waitingPeriods") or []:
                cond, months = str(wp.get("condition") or ""), int(wp.get("months") or 0)
                general = re.search(r"\b(initial|first|any illness|all illness)", cond.lower()) is not None
                if incident and start and months and (general or diagnosis & _keywords(cond)):
                    ends = _add_months(start, months)
                    if incident < ends:
                        issues.append(Issue("WAITING_PERIOD", f"{cond}: {months}-month waiting period runs until {ends}", "plan"))
        hard = {"POLICY_NOT_ACTIVE", "OUTSIDE_POLICY_PERIOD", "MEMBER_NOT_COVERED"}
        if {i.code for i in issues} & hard:
            status = "outside_policy_terms"
        elif issues:
            status = "requires_verification"
        else:
            status = "within_policy_terms"
        return issues, status, checks

    def _documents(self, g: Gathered) -> tuple[list[Issue], str, list[dict[str, str]]]:
        issues: list[Issue] = []
        for d in g.documents:
            name = d.get("fileName") or "a document"
            if d["documentStatus"] == "unreadable":
                issues.append(Issue("UNREADABLE_DOCUMENT", f"{name} could not be read", "documents"))
            for i in d.get("inconsistencies", []):
                issues.append(Issue(i["code"], f"{name}: {i['message']}", "documents"))
            for f in d.get("reviewFlags", []):
                if f["code"] in ("EDITED_PDF", "SUSPICIOUS_INSTRUCTIONS", "LOW_SCAN_QUALITY"):
                    issues.append(
                        Issue(f["code"], f"{name}: {f['message']}", "documents", "high" if f["code"] != "LOW_SCAN_QUALITY" else "low")
                    )
            if d.get("missingFields"):
                issues.append(Issue("MISSING_FIELDS", f"{name} does not show: {', '.join(d['missingFields'])}", "documents", "low"))
        types = [str(d["documentType"]) for d in g.documents if d["documentStatus"] != "unreadable" and d["documentType"] != "UNKNOWN"]
        missing = requirements_status(g.checklist, types)["missing"] if g.checklist else []
        if g.unchecked:
            # Files that exist but could not be read may be exactly the "missing" ones: say so rather than claim they are absent.
            issues.append(
                Issue(
                    "DOCUMENTS_NOT_CHECKED",
                    f"{len(g.unchecked)} attached document(s) could not be read ({', '.join(g.unchecked[:5])}); "
                    "the missing-document list below may be incomplete. Open the files in Documents.",
                    "documents",
                )
            )
        for m in missing:
            label = f"Not found among the readable documents: {m['label']}" if g.unchecked else f"Missing: {m['label']}"
            issues.append(Issue("MISSING_DOCUMENT", label, "documents"))
        if (g.unchecked and not missing and all(d["documentStatus"] == "no_issues_found" for d in g.documents)) or (
            not g.documents and g.unchecked
        ):
            status = "requires_verification"
        elif not g.documents or missing:
            status = "missing_documents"
        elif any(d["documentStatus"] == "unreadable" for d in g.documents):
            status = "unreadable"
        elif any(d["documentStatus"] == "review_required" for d in g.documents):
            status = "review_required"
        else:
            status = "complete"
        return issues, status, missing

    def _assessment(self, g: Gathered) -> list[Issue]:
        latest = (g.assessment or {}).get("latestCompleted") or {}
        out: list[Issue] = []
        for chk in latest.get("checks") or []:
            if chk.get("status") in ("FAIL", "WARN") and chk.get("code") != "REQUIRED_DOCUMENTS":
                sev = "high" if chk.get("status") == "FAIL" else "medium"
                out.append(Issue(str(chk.get("code")), str(chk.get("detail") or chk.get("label")), "claim assessment", sev))
        for flag in latest.get("riskFlags") or []:
            out.append(
                Issue(str(flag.get("code")), str(flag.get("detail")), "claim assessment", str(flag.get("severity") or "medium").lower())
            )
        return out

    # ---------------------------------------------------------------------------------------------------- summary

    def _summary(self, c: dict[str, Any], g: Gathered) -> str:
        kind = str(c.get("claimType") or "OTHER").replace("_", " ").lower()
        dates = f"{c.get('admissionDate')} to {c.get('dischargeDate')}" if c.get("admissionDate") else f"on {c.get('incidentDate')}"
        policy = f" under policy {g.policy.get('policyNo')} ({g.policy.get('planName')})" if g.policy else ""
        text = (
            f"{kind.capitalize()} claim {c.get('claimNo')} for {c.get('memberName')} ({str(c.get('memberRelationship') or '').lower()}) "
            f"at {c.get('hospitalName')}, {dates}. Diagnosis: {c.get('diagnosisSummary')}. Claimed {c.get('claimedAmount')}{policy}. "
            f"{len(g.documents) + len(g.unchecked)} document(s) attached"
            + (f", {len(g.unchecked)} of them could not be read." if g.unchecked else ".")
        )
        if self.summary_model is None:
            return text
        return _llm_summary(self.summary_model, text) or text


def _reason(exc: Exception) -> str:
    """A short, safe reason for a file that could not be checked (no internal details)."""
    if isinstance(exc, ToolUnavailableError):
        return "the file could not be downloaded (document service or file storage unavailable)"
    if isinstance(exc, AppError):
        return {
            "DEPENDENCY_UNAVAILABLE": "file storage is unavailable",
            "FILE_MISSING": "the stored file is missing",
            "NOT_FOUND": "not found",
            "FORBIDDEN": "no access",
        }.get(exc.code, exc.code.lower().replace("_", " "))
    return type(exc).__name__


def _llm_summary(model: ChatModel, facts: str) -> str | None:
    """A smoother wording of the same facts. Rejected if it adds a decision or new numbers."""
    system = (
        "Rewrite the claim facts below as two plain sentences for an insurance claims officer. Use ONLY the facts given; add no "
        "new facts, numbers or opinions, and never say whether the claim should be approved, rejected or paid."
    )
    try:
        out = model.complete(system, [{"role": "user", "content": facts}])
    except Exception:  # noqa: BLE001 - fall back to the template
        return None
    text = (out.text or "").strip()
    if out.failed or out.declined or not text or len(text) > 600:
        return None
    if re.search(r"\b(approv|reject|deny|denied|pay out|payable|should be paid)", text, re.IGNORECASE):
        return None
    if set(re.findall(r"\d[\d,.]*", text)) - set(re.findall(r"\d[\d,.]*", facts)):
        return None  # a number that is not in the facts
    return text


def _explanation(g: Gathered) -> list[str]:
    steps = ["Read the claim (claims-service)."]
    steps.append("Read the existing claim assessment." if g.assessment else "Claim assessment not available.")
    steps.append(
        f"Checked policy {g.policy.get('policyNo')}: status, period, members, remaining sum insured."
        if g.policy
        else "Policy not available."
    )
    if g.plan:
        steps.append(f"Compared the diagnosis with the exclusions and waiting periods of {g.plan.get('name')}.")
    steps.append(f"Checked {len(g.documents)} document(s) with the Document Verification Agent and the claim checklist.")
    return steps


def _dedupe(issues: list[Issue]) -> list[Issue]:
    seen: set[tuple[str, str]] = set()
    out: list[Issue] = []
    for i in issues:
        key = (i.code, i.message)
        if key not in seen:
            seen.add(key)
            out.append(i)
    order = {"high": 0, "medium": 1, "low": 2}
    return sorted(out, key=lambda i: order.get(i.severity, 1))


def _add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    import calendar

    year, month = d.year + y, m + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def _uuid(v: Any) -> Any:
    import uuid

    return uuid.UUID(str(v))


def analysis_allowed(p: Principal) -> bool:
    """Claims staff only (claims:read): claims officers, admins. Customers never see internal analysis."""
    return p.is_staff and p.has("claims:read")
