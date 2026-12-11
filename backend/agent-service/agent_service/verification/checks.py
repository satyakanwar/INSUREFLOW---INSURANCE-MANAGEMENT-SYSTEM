"""Checks that turn an extraction into a verification report (Document Verification Agent, ADR-021).

Deterministic and explainable: every finding says what was compared with what. The report never says a document is
"verified"; that remains a staff decision in document-service. The best automated outcome is "no_issues_found".
"""

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from insureflow_common.docread import ReadResult, edited_hint

from .extract import DOC_TYPES, REQUIRED_FIELDS, Extraction

STATUS_NO_ISSUES = "no_issues_found"
STATUS_REVIEW = "review_required"
STATUS_UNREADABLE = "unreadable"

# Requirement key -> classified types that satisfy it. Mirrors the claims-service checklist (BR-CL-07); the claim
# assessment in claims-service stays the authoritative check, this is guidance for the customer and the officer.
ACCEPTS: dict[str, frozenset[str]] = {
    "FINAL_BILL": frozenset({"FINAL_BILL", "ITEMISED_BILL"}),
    "BILL": frozenset({"FINAL_BILL", "ITEMISED_BILL", "PHARMACY_BILL"}),
    "DIAGNOSIS_CERTIFICATE": frozenset({"DIAGNOSIS_CERTIFICATE", "DISCHARGE_SUMMARY"}),
    "PRESCRIPTION": frozenset({"PRESCRIPTION", "DISCHARGE_SUMMARY", "INVESTIGATION_REPORT"}),
}
FIELD_LABELS = {
    "patient_name": "patient name",
    "name": "name",
    "hospital_name": "hospital name",
    "bill_amount": "total amount",
    "bill_date": "bill date",
    "document_date": "date",
    "admission_date": "admission date",
    "discharge_date": "discharge date",
    "diagnosis": "diagnosis",
    "date_of_birth": "date of birth",
    "id_number": "ID number",
    "bill_number": "bill number",
}


@dataclass
class Context:
    """What the document is compared with. Everything here came from the other services' APIs."""

    customer: dict[str, Any] | None = None  # profile with familyMembers
    claim: dict[str, Any] | None = None
    today: date = field(default_factory=date.today)


@dataclass
class Finding:
    code: str
    message: str
    staff_only: bool = False  # hidden from the customer (fraud / tamper hints, internal reasoning)

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message}


def _words(name: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", name.lower()) if len(w) > 1}


TITLES = frozenset({"mr", "mrs", "ms", "miss", "dr", "shri", "smt", "kumari", "master", "late"})


def _name_parts(name: str) -> list[str]:
    return [w for w in re.findall(r"[a-z]+", name.lower()) if w not in TITLES]


def same_person(a: str, b: str) -> bool:
    """Lenient name match for documents vs records. Case, titles, middle names and initials are fine
    ("Dr. R. Kumar" = "Ravi Kumar", "Ravi Shankar Kumar" = "Ravi Kumar", "KUMAR RAVI" = "Ravi Kumar").
    A different first name or a different surname is a different person ("Anita Desai" != "Anita Kumar" != "Ravi Kumar")."""
    pa, pb = _name_parts(a), _name_parts(b)
    if not pa or not pb:
        return False
    if set(pa) == set(pb):  # same words in another order
        return True
    if len(pa) == 1 or len(pb) == 1:  # a single name: it must be one of the other's names
        one, other = (pa, pb) if len(pa) == 1 else (pb, pa)
        return len(one[0]) > 1 and one[0] in other
    if pa[-1] != pb[-1]:  # surname
        return False
    fa, fb = pa[0], pb[0]
    return fa == fb or (len(fa) == 1 and fb.startswith(fa)) or (len(fb) == 1 and fa.startswith(fb))


def _similar(a: str, b: str) -> bool:
    wa, wb = _words(a) - {"hospital", "the", "and", "pvt", "ltd", "clinic"}, _words(b) - {"hospital", "the", "and", "pvt", "ltd", "clinic"}
    return bool(wa & wb) or not wa or not wb


def _date(v: Any) -> date | None:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def consistency(ex: Extraction, ctx: Context) -> list[Finding]:
    f = ex.fields
    out: list[Finding] = []
    patient = f.get("patient_name")
    claim = ctx.claim
    if claim:
        if patient and claim.get("memberName") and not same_person(str(patient.value), str(claim["memberName"])):
            out.append(
                Finding("PATIENT_MISMATCH", f"Patient on the document ({patient.value}) is not the claim's member ({claim['memberName']})")
            )
        hosp = f.get("hospital_name")
        if hosp and claim.get("hospitalName") and not _similar(str(hosp.value), str(claim["hospitalName"])):
            out.append(
                Finding("HOSPITAL_MISMATCH", f"Hospital on the document ({hosp.value}) differs from the claim ({claim['hospitalName']})")
            )
        amount, claimed = f.get("bill_amount"), claim.get("claimedAmount")
        is_total = ex.document_type in ("FINAL_BILL", "ITEMISED_BILL", "PAYMENT_RECEIPT")
        if amount and claimed and is_total and Decimal(str(claimed)) > Decimal(str(amount.value)) * Decimal("1.01"):
            out.append(Finding("AMOUNT_BELOW_CLAIM", f"Claimed amount {claimed} is higher than this document's total {amount.value}"))
        for name, key in (("admission_date", "admissionDate"), ("discharge_date", "dischargeDate")):
            doc_d, claim_d = _date(f[name].value) if name in f else None, _date(claim.get(key))
            if doc_d and claim_d and doc_d != claim_d:
                label = FIELD_LABELS[name]
                out.append(Finding("DATE_MISMATCH", f"The {label} on the document ({doc_d}) differs from the claim ({claim_d})"))
        incident = _date(claim.get("incidentDate"))
        for name in ("bill_date", "discharge_date", "document_date"):
            d = _date(f[name].value) if name in f else None
            if d and incident and (incident - d).days > 30:
                out.append(
                    Finding("DATE_BEFORE_INCIDENT", f"The {FIELD_LABELS[name]} ({d}) is more than 30 days before the incident ({incident})")
                )
                break
    customer = ctx.customer
    if customer:
        people = [str(customer.get("fullName") or "")] + [str(m.get("fullName") or "") for m in customer.get("familyMembers") or []]
        people = [p for p in people if p]
        holder = f.get("name") if ex.document_type in ("ID_PROOF", "APPLICATION_FORM") else None
        if holder and people and not any(same_person(str(holder.value), p) for p in people):
            out.append(Finding("NAME_MISMATCH", f"Name on the document ({holder.value}) does not match the customer or a family member"))
        if patient and not claim and people and not any(same_person(str(patient.value), p) for p in people):
            out.append(
                Finding("PATIENT_NOT_INSURED_PERSON", f"Patient ({patient.value}) is not the customer or a registered family member")
            )
        dob, profile_dob = f.get("date_of_birth"), _date(customer.get("dateOfBirth"))
        is_customer = holder is not None and same_person(str(holder.value), str(customer.get("fullName") or ""))
        if dob and profile_dob and is_customer and _date(dob.value) != profile_dob:
            out.append(Finding("DOB_MISMATCH", "Date of birth on the document differs from the customer's profile"))
    for name, fld in f.items():
        d = _date(fld.value) if name.endswith("_date") and name != "date_of_birth" else None
        if d and d > ctx.today:
            out.append(Finding("FUTURE_DATE", f"The {FIELD_LABELS.get(name, name)} ({d}) is in the future"))
    return out


def review_flags(ex: Extraction, read: ReadResult, min_ocr_confidence: float) -> list[Finding]:
    flags: list[Finding] = []
    hint = edited_hint(read.pdf_info)
    if hint:
        flags.append(Finding("EDITED_PDF", f"{hint}. A hint, not proof: compare with the original.", staff_only=True))
    if ex.suspicious_instructions:
        flags.append(
            Finding(
                "SUSPICIOUS_INSTRUCTIONS",
                "The document contains text addressed to an AI system (e.g. asking to approve or ignore rules); it was ignored.",
                staff_only=True,
            )
        )
    if read.ocr_confidence is not None and read.ocr_confidence < min_ocr_confidence:
        flags.append(Finding("LOW_SCAN_QUALITY", f"Scan quality is low (OCR confidence {read.ocr_confidence:.2f}); values may be misread"))
    if ex.type_source == "ai" or ex.type_confidence == "low":
        flags.append(Finding("TYPE_UNCERTAIN", "The document type could not be determined reliably", staff_only=True))
    if any(fl.source == "ai" for fl in ex.fields.values()):
        flags.append(
            Finding("AI_EXTRACTED_FIELDS", "Some values were read by the AI model; check them against the document", staff_only=True)
        )
    return flags


def missing_fields(ex: Extraction) -> list[str]:
    return [FIELD_LABELS[n] for n in REQUIRED_FIELDS.get(ex.document_type, ()) if n not in ex.fields]


def decide(ex: Extraction | None, read: ReadResult, findings: list[Finding], flags: list[Finding], missing: list[str]) -> tuple[str, str]:
    if ex is None or not read.readable:
        return STATUS_UNREADABLE, "Ask the customer for a clearer copy (a PDF or a sharp photo of the whole page)."
    if ex.document_type == "UNKNOWN":
        return STATUS_REVIEW, "Manual review required: the document type was not recognised."
    if findings or flags or missing:
        return STATUS_REVIEW, "Manual review required: see the findings below."
    return STATUS_NO_ISSUES, "No issues found by the automated checks. A staff member still verifies the document."


def requirements_status(checklist: dict[str, Any], doc_types: list[str]) -> dict[str, list[dict[str, str]]]:
    present = set(doc_types)
    met: list[dict[str, str]] = []
    missing: list[dict[str, str]] = []
    for item in checklist.get("required") or []:
        key = str(item.get("key"))
        accepts = ACCEPTS.get(key, frozenset({key}))
        entry = {"key": key, "label": str(item.get("label") or DOC_TYPES.get(key, key)), "hint": str(item.get("hint") or "")}
        (met if present & accepts else missing).append(entry)
    return {"met": met, "missing": missing}
