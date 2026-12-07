"""Deterministic KYC checks, fraud signals and the rule-based recommendation (ADR-020, BR-C-05..BR-C-12).

These are code, not AI. A failed hard check means the recommendation can never be VERIFY; a fraud flag means at best
NEEDS_REVIEW. Only an underwriter verifies or rejects KYC.
"""

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from .extract import ID_TYPES, LABELS, KycExtracted, clean_id, last4

PASS, WARN, FAIL, NA = "PASS", "WARN", "FAIL", "NA"
HARD_FAIL = frozenset({"DOCUMENT_TYPE", "LAST4_MATCH", "NOT_EXPIRED", "ID_FORMAT", "AGE", "DOB_MATCH", "NAME_MATCH", "AADHAAR_MASKED"})
OFFICER_ISSUES = frozenset({"NOT_MACHINE_READABLE", "FETCH_FAILED"})
NAME_STOP = {"mr", "mrs", "ms", "miss", "dr", "shri", "sri", "smt", "kumari", "master", "late"}

# Verhoeff tables (Aadhaar check digit)
_D = [
    list(map(int, r))
    for r in [
        "0123456789",
        "1234067895",
        "2340178956",
        "3401289567",
        "4012395678",
        "5987604321",
        "6598710432",
        "7659821043",
        "8765932104",
        "9876543210",
    ]
]
_P = [
    list(map(int, r))
    for r in ["0123456789", "1576283094", "5803796142", "8916043527", "9453126870", "4286573901", "2793806415", "7046913258"]
]


def verhoeff_ok(number: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(number)):
        c = _D[c][_P[i % 8][int(ch)]]
    return c == 0


def id_format_problem(id_type: str, number: str | None) -> str | None:
    """None when the number looks valid for its type (or there is nothing to check)."""
    n = clean_id(number)
    if not n:
        return None
    if id_type == "PAN":
        if not re.fullmatch(r"[A-Z]{5}[0-9]{4}[A-Z]", n):
            return "PAN must be 5 letters, 4 digits and 1 letter"
        if n[3] != "P":
            return "This PAN does not belong to an individual (4th character is not P)"
    elif id_type == "AADHAAR":
        if "X" in n:
            return None if re.fullmatch(r"X{8}[0-9]{4}", n) else "Aadhaar number is not in the 12-digit format"
        if not re.fullmatch(r"[2-9][0-9]{11}", n):
            return "Aadhaar must be 12 digits and cannot start with 0 or 1"
        if not verhoeff_ok(n):
            return "Aadhaar check digit is not valid"
    elif id_type == "PASSPORT" and not re.fullmatch(r"[A-Z][0-9]{7}", n):
        return "Passport number must be a letter followed by 7 digits"
    elif id_type == "VOTER_ID" and not re.fullmatch(r"[A-Z]{3}[0-9]{7}", n):
        return "Voter ID must be 3 letters followed by 7 digits"
    elif id_type == "DRIVING_LICENCE" and not re.fullmatch(r"[A-Z]{2}[0-9]{13}", n):
        return "Driving licence number must be 2 letters followed by 13 digits"
    return None


def _tokens(name: str | None) -> list[str]:
    return [t for t in re.split(r"[^a-z]+", (name or "").lower()) if t and t not in NAME_STOP]


def name_score(profile: str | None, document: str | None) -> float:
    """0..1. Order-insensitive; an initial matches a word that starts with it (scores half)."""
    a, b = _tokens(profile), _tokens(document)
    if not a or not b:
        return 0.0
    remaining, score = list(b), 0.0
    for t in a:
        if t in remaining:
            remaining.remove(t)
            score += 1
            continue
        hit = next((r for r in remaining if (len(r) == 1 and t.startswith(r)) or (len(t) == 1 and r.startswith(t))), None)
        if hit:
            remaining.remove(hit)
            score += 0.5
    return round(score / max(len(a), len(b)), 2)


def age_on(dob: date, today: date) -> int:
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


@dataclass
class Profile:
    full_name: str
    date_of_birth: date | None
    id_type: str
    id_last4: str


@dataclass
class KycDoc:
    document_id: str
    filename: str
    category: str = "KYC"
    sha256: str | None = None
    read_method: str = "NONE"
    issue: str | None = None
    issue_detail: str | None = None
    pages: int = 0
    ocr_confidence: float | None = None
    edited_hint: str | None = None
    extracted: KycExtracted | None = None
    extract_method: str | None = None
    ignored: str | None = None

    @property
    def usable(self) -> bool:
        return self.ignored is None and self.extracted is not None

    @property
    def doc_type(self) -> str:
        if self.ignored:
            return "IGNORED"
        return self.extracted.doc_type if self.extracted else "UNREADABLE"

    def summary(self) -> dict[str, Any]:
        """Stored with the check: structured results only, never the ID number, address or text."""
        return {
            "documentId": self.document_id,
            "filename": self.filename[:120],
            "docType": self.doc_type,
            "readMethod": self.read_method,
            "extractMethod": self.extract_method,
            "pages": self.pages,
            "ocrConfidence": round(self.ocr_confidence, 2) if self.ocr_confidence is not None else None,
            "issue": self.issue,
            "issueDetail": self.issue_detail,
            "ignored": self.ignored,
            "editedHint": self.edited_hint,
            "fields": self.extracted.public() if self.extracted else {},
        }


@dataclass
class Outcome:
    checks: list[dict[str, str]] = field(default_factory=list)
    risk_flags: list[dict[str, str]] = field(default_factory=list)
    customer_issues: list[str] = field(default_factory=list)
    reasons: list[dict[str, str]] = field(default_factory=list)
    recommendation: str = "NEEDS_REVIEW"
    confidence: str = "LOW"
    fast_track: bool = False

    def add(self, code: str, label: str, status: str, detail: str) -> None:
        self.checks.append({"code": code, "label": label, "status": status, "detail": detail})

    def flag(self, code: str, detail: str, severity: str = "HIGH") -> None:
        self.risk_flags.append({"code": code, "severity": severity, "detail": detail})

    def status_of(self, code: str) -> str | None:
        return next((c["status"] for c in self.checks if c["code"] == code), None)

    @property
    def hard_fail(self) -> bool:
        return any(c["status"] == FAIL and c["code"] in HARD_FAIL for c in self.checks)


def run_checks(
    profile: Profile, docs: list[KycDoc], duplicates: dict[str, list[str]], *, min_ocr_confidence: float, today: date | None = None
) -> Outcome:
    today = today or date.today()
    out = Outcome()
    wanted = profile.id_type
    usable = [d for d in docs if d.usable]
    matching = [d for d in usable if d.doc_type == wanted]
    primary = matching[0].extracted if matching else None

    # 1. Readability (customer can fix blurred / damaged files; scans without OCR go to the underwriter)
    for d in docs:
        if d.ignored:
            out.flag("DOCUMENT_IGNORED", f"{d.filename}: {d.ignored}", "HIGH" if "another customer" in d.ignored else "MEDIUM")
    unreadable = [d for d in docs if not d.ignored and d.extracted is None]
    blurred = [d for d in usable if d.ocr_confidence is not None and d.ocr_confidence < min_ocr_confidence]
    for d in unreadable:
        if d.issue not in OFFICER_ISSUES:
            out.customer_issues.append(f"{d.filename} could not be read ({d.issue_detail or 'unreadable'}). Please upload a clear copy.")
    for d in blurred:
        out.customer_issues.append(f"{d.filename} looks blurred. Please upload a sharper photo or scan.")
    if unreadable or blurred:
        out.add(
            "READABLE",
            "Documents are clear and readable",
            WARN,
            "; ".join([f"{d.filename} ({d.issue_detail or d.issue})" for d in unreadable] + [f"{d.filename} (blurred)" for d in blurred]),
        )
    else:
        out.add("READABLE", "Documents are clear and readable", PASS, f"{len(usable)} document(s) read")
    scans_only = bool(not usable and unreadable and all(d.issue in OFFICER_ISSUES for d in unreadable))

    # 2. Right document type
    label = LABELS[wanted]
    if matching:
        out.add("DOCUMENT_TYPE", f"Document is a {label}", PASS, ", ".join(d.filename for d in matching))
    elif usable:
        seen = ", ".join(sorted({LABELS.get(d.doc_type, d.doc_type) for d in usable}))
        out.add("DOCUMENT_TYPE", f"Document is a {label}", FAIL, f"Uploaded: {seen}")
        out.customer_issues.append(
            f"You selected {label}, but the upload looks like a {seen}. Upload your {label} or choose the matching ID type."
        )
    else:
        out.add(
            "DOCUMENT_TYPE",
            f"Document is a {label}",
            WARN if scans_only else NA,
            "The underwriter must read the scanned document" if scans_only else "No readable document",
        )

    # 3. Quality issues the model saw in a matching document (one side only, cropped)
    if primary and primary.quality_issues:
        nice = {
            "CROPPED": "the edges are cut off",
            "ONE_SIDE_ONLY": "only one side is shown",
            "PARTIAL_TEXT": "part of the text is missing",
            "SCREENSHOT": "it is a screenshot",
        }
        detail = ", ".join(nice[q] for q in primary.quality_issues)
        out.add("QUALITY", "Whole document visible", WARN, detail)
        if any(q in primary.quality_issues for q in ("CROPPED", "ONE_SIDE_ONLY", "PARTIAL_TEXT")):
            out.customer_issues.append(f"In your {label}, {detail}. Please upload a complete copy (both sides where printed).")

    # 4. Expiry (passport, driving licence)
    if primary and wanted in ("PASSPORT", "DRIVING_LICENCE"):
        if primary.expiry_date is None:
            out.add("NOT_EXPIRED", "Document has not expired", NA, "No expiry date found")
        elif primary.expiry_date < today:
            out.add("NOT_EXPIRED", "Document has not expired", FAIL, f"Expired {primary.expiry_date.strftime('%m/%Y')}")
            out.customer_issues.append(f"Your {label} expired in {primary.expiry_date.strftime('%B %Y')}. Please upload a valid one.")
        else:
            out.add("NOT_EXPIRED", "Document has not expired", PASS, f"Valid until {primary.expiry_date.strftime('%m/%Y')}")

    # 5. ID number: masked Aadhaar, format, last 4
    number = primary.id_number if primary else None
    if primary and wanted == "AADHAAR":
        digits = clean_id(number)
        unmasked = bool(re.fullmatch(r"[0-9]{12}", digits)) or primary.aadhaar_masked is False
        if unmasked:
            out.add("AADHAAR_MASKED", "Aadhaar is masked", FAIL, "All 12 digits are visible")
            out.customer_issues.append(
                "Please upload a masked Aadhaar (only the last 4 digits visible). You can download one from the UIDAI website."
            )
        elif primary.aadhaar_masked or digits.startswith("XXXXXXXX"):
            out.add("AADHAAR_MASKED", "Aadhaar is masked", PASS, "Only the last 4 digits are visible")
    problem = id_format_problem(wanted, number) if primary else None
    if primary and number:
        out.add("ID_FORMAT", "ID number format is valid", FAIL if problem else PASS, problem or "Format is valid")
        doc_last4 = last4(number)
        if doc_last4 and doc_last4 != profile.id_last4.upper():
            out.add("LAST4_MATCH", "Last 4 characters match", FAIL, f"Entered {profile.id_last4.upper()}, document shows ****{doc_last4}")
        elif doc_last4:
            out.add("LAST4_MATCH", "Last 4 characters match", PASS, f"****{doc_last4}")
    elif primary:
        out.add("LAST4_MATCH", "Last 4 characters match", NA, "No ID number found on the document")

    # 6. Same person: name, date of birth, age
    if primary and primary.name:
        score = name_score(profile.full_name, primary.name)
        status = PASS if score >= 0.67 else WARN if score >= 0.34 else FAIL
        out.add("NAME_MATCH", "Name matches the profile", status, f"{int(score * 100)}% match")
    elif primary:
        out.add("NAME_MATCH", "Name matches the profile", NA, "No name found on the document")
    if primary and profile.date_of_birth:
        if primary.date_of_birth:
            ok = primary.date_of_birth == profile.date_of_birth
            out.add(
                "DOB_MATCH",
                "Date of birth matches the profile",
                PASS if ok else FAIL,
                "Same date" if ok else "The document shows a different date of birth",
            )
        elif primary.year_of_birth:
            ok = primary.year_of_birth == profile.date_of_birth.year
            out.add(
                "DOB_MATCH",
                "Date of birth matches the profile",
                PASS if ok else FAIL,
                "Same year of birth" if ok else "The document shows a different year of birth",
            )
    dob = (primary.date_of_birth if primary else None) or profile.date_of_birth
    if dob:
        age = age_on(dob, today)
        out.add("AGE", "Age 18-100", PASS if 18 <= age <= 100 else FAIL, f"{age} years")

    # 7. Fraud signals (phase 2): flags for the underwriter, never automatic rejections
    if duplicates.get("ID_NUMBER") or duplicates.get("IDENTITY"):
        out.flag(
            "SAME_ID_OTHER_ACCOUNT",
            f"The same ID is on {len(set(duplicates.get('ID_NUMBER', []) + duplicates.get('IDENTITY', [])))} other account(s)",
        )
    if duplicates.get("FILE"):
        out.flag("SAME_FILE_OTHER_ACCOUNT", f"The same file was uploaded by {len(duplicates['FILE'])} other account(s)")
    for d in usable:
        if d.edited_hint:
            out.flag("EDITED_PDF", f"{d.filename}: {d.edited_hint}", "MEDIUM")
        if d.extracted and d.extracted.tamper_signs:
            out.flag("TAMPER_SIGNS", f"{d.filename}: " + ", ".join(s.replace("_", " ").lower() for s in d.extracted.tamper_signs), "HIGH")

    _recommend(out, scans_only, any(d.extract_method == "RULES" for d in usable))
    return out


def _recommend(out: Outcome, scans_only: bool, rules_used: bool) -> None:
    fails = [c for c in out.checks if c["status"] == FAIL]
    warns = [c for c in out.checks if c["status"] == WARN]
    if out.customer_issues:
        out.recommendation = "RESUBMIT"
        out.reasons.append({"code": "CUSTOMER_FIX", "text": "The customer needs to upload a better or different document"})
    elif out.hard_fail:
        out.recommendation = "REJECT"
        out.reasons.extend({"code": c["code"], "text": f"{c['label']}: {c['detail']}"} for c in fails if c["code"] in HARD_FAIL)
    elif out.risk_flags or warns or scans_only or out.status_of("DOCUMENT_TYPE") != PASS:
        out.recommendation = "NEEDS_REVIEW"
        out.reasons.append(
            {"code": "REVIEW", "text": "Some checks need a person to look" + (" (scanned document not read)" if scans_only else "")}
        )
    else:
        out.recommendation = "VERIFY"
        out.reasons.append({"code": "ALL_CHECKS", "text": "Document type, number, name and date of birth all match"})
    na_core = any(out.status_of(c) in (None, NA) for c in ("LAST4_MATCH", "NAME_MATCH"))
    if fails or rules_used or scans_only or out.customer_issues:
        out.confidence = "LOW"
    elif warns or out.risk_flags or na_core:
        out.confidence = "MEDIUM"
    else:
        out.confidence = "HIGH"
    out.fast_track = out.recommendation == "VERIFY" and out.confidence == "HIGH" and not out.risk_flags


__all__ = ["ID_TYPES", "KycDoc", "Outcome", "Profile", "id_format_problem", "name_score", "run_checks", "verhoeff_ok"]
