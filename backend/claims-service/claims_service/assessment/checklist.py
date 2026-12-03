"""Which documents each claim type needs (BR-CL-07). Shown to customers before they submit and checked by the assessment.

A requirement is met when at least one readable uploaded document is classified as one of its accepted types.
"""

from dataclasses import dataclass

# Document types the classifier can assign. UNKNOWN = readable but not recognised; UNREADABLE = no usable text.
DOC_TYPES: dict[str, str] = {
    "CLAIM_FORM": "Claim form",
    "DISCHARGE_SUMMARY": "Hospital discharge summary",
    "FINAL_BILL": "Final hospital bill",
    "ITEMISED_BILL": "Itemised bill / bill break-up",
    "PHARMACY_BILL": "Pharmacy bill",
    "PAYMENT_RECEIPT": "Payment receipt",
    "PRESCRIPTION": "Doctor's prescription",
    "INVESTIGATION_REPORT": "Investigation / lab / scan report",
    "DIAGNOSIS_CERTIFICATE": "Medical certificate confirming the diagnosis",
    "ID_PROOF": "Photo ID of the patient",
    "BANK_DETAILS": "Cancelled cheque / bank details",
    "OTHER_MEDICAL": "Other medical document",
    "UNKNOWN": "Unrecognised document",
    "UNREADABLE": "Unreadable document",
}
BILL_TYPES = frozenset({"FINAL_BILL", "ITEMISED_BILL", "PHARMACY_BILL"})


@dataclass(frozen=True)
class Requirement:
    key: str
    label: str
    accepts: frozenset[str]
    hint: str


def _req(key: str, label: str, accepts: set[str], hint: str) -> Requirement:
    return Requirement(key, label, frozenset(accepts), hint)


REQUIRED: dict[str, list[Requirement]] = {
    "HOSPITALISATION": [
        _req(
            "DISCHARGE_SUMMARY",
            "Hospital discharge summary",
            {"DISCHARGE_SUMMARY"},
            "Signed by the hospital, with admission and discharge dates",
        ),
        _req("FINAL_BILL", "Final hospital bill", {"FINAL_BILL", "ITEMISED_BILL"}, "The hospital's final bill for the stay"),
        _req("PAYMENT_RECEIPT", "Payment receipt", {"PAYMENT_RECEIPT"}, "Proof that the bill was paid"),
    ],
    "DAY_CARE": [
        _req("DISCHARGE_SUMMARY", "Day-care / discharge summary", {"DISCHARGE_SUMMARY"}, "Summary of the procedure from the hospital"),
        _req("FINAL_BILL", "Hospital bill", {"FINAL_BILL", "ITEMISED_BILL"}, "The bill for the procedure"),
        _req("PAYMENT_RECEIPT", "Payment receipt", {"PAYMENT_RECEIPT"}, "Proof that the bill was paid"),
    ],
    "CRITICAL_ILLNESS": [
        _req(
            "DIAGNOSIS_CERTIFICATE",
            "Medical certificate of diagnosis",
            {"DIAGNOSIS_CERTIFICATE", "DISCHARGE_SUMMARY"},
            "From the treating specialist, naming the illness and the date of diagnosis",
        ),
        _req(
            "INVESTIGATION_REPORT",
            "Supporting test reports",
            {"INVESTIGATION_REPORT"},
            "Biopsy, scan or lab reports that confirm the diagnosis",
        ),
    ],
    "OTHER": [
        _req("BILL", "Bill", {"FINAL_BILL", "ITEMISED_BILL", "PHARMACY_BILL"}, "The bill for the treatment"),
        _req("PAYMENT_RECEIPT", "Payment receipt", {"PAYMENT_RECEIPT"}, "Proof that the bill was paid"),
        _req(
            "PRESCRIPTION",
            "Doctor's prescription or report",
            {"PRESCRIPTION", "DISCHARGE_SUMMARY", "INVESTIGATION_REPORT", "OTHER_MEDICAL"},
            "Shows why the treatment was needed",
        ),
    ],
}

OPTIONAL: dict[str, list[str]] = {
    "HOSPITALISATION": ["ITEMISED_BILL", "PHARMACY_BILL", "PRESCRIPTION", "INVESTIGATION_REPORT", "CLAIM_FORM", "ID_PROOF", "BANK_DETAILS"],
    "DAY_CARE": ["ITEMISED_BILL", "PRESCRIPTION", "INVESTIGATION_REPORT", "CLAIM_FORM", "ID_PROOF", "BANK_DETAILS"],
    "CRITICAL_ILLNESS": ["DISCHARGE_SUMMARY", "CLAIM_FORM", "ID_PROOF", "BANK_DETAILS"],
    "OTHER": ["INVESTIGATION_REPORT", "CLAIM_FORM", "ID_PROOF", "BANK_DETAILS"],
}


def checklist_for(claim_type: str) -> dict[str, list[dict[str, str]]]:
    """The checklist as shown in the portals."""
    required = REQUIRED.get(claim_type, REQUIRED["OTHER"])
    optional = OPTIONAL.get(claim_type, OPTIONAL["OTHER"])
    return {
        "required": [{"key": r.key, "label": r.label, "hint": r.hint} for r in required],
        "optional": [{"key": t, "label": DOC_TYPES[t], "hint": ""} for t in optional],
    }


def evaluate(claim_type: str, doc_types: list[str]) -> dict[str, list[dict[str, str]]]:
    """Which requirements are met by the classified, readable documents."""
    present = set(doc_types)
    met: list[dict[str, str]] = []
    missing: list[dict[str, str]] = []
    for r in REQUIRED.get(claim_type, REQUIRED["OTHER"]):
        (met if present & r.accepts else missing).append({"key": r.key, "label": r.label, "hint": r.hint})
    return {"met": met, "missing": missing}
