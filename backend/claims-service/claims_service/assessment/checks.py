"""Deterministic claim checks and the rule-based proposal (ADR-019, BR-CL-07..BR-CL-14).

These checks are code, not AI: they decide which documents are missing, the waiting periods, the bill arithmetic, the
non-payable items and the maximum amount that can be proposed. The AI's proposal can never exceed `max_payable` and
cannot recommend APPROVE when a hard check fails. A claims officer makes the final decision either way.
"""

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .checklist import evaluate
from .extract import Extracted, parse_money

CENT = Decimal("0.01")
PASS, WARN, FAIL, NA = "PASS", "WARN", "FAIL", "NA"
HARD_FAIL_CODES = frozenset({"POLICY_ELIGIBLE", "WAITING_PERIOD"})
OFFICER_ISSUES = frozenset({"NOT_MACHINE_READABLE", "FETCH_FAILED"})

# Commonly non-payable items in Indian health insurance (IRDAI list of non-medical items, simplified).
NON_PAYABLE = re.compile(
    r"(?i)registration|admission\s+(?:kit|charges?)|toiletr|attendant|visitor|food\s+(?:for|charges?\s+for)\s+attendant|telephone|"
    r"\btv\b|television|laundry|cosmetic|documentation|medical\s+records?|file\s+charges?|diaper|sanitary\s+pad|baby\s+food|"
    r"slipper|comb|tooth\s*(?:brush|paste)|soap|shampoo|towel|extra\s+bed|birth\s+certificate|courier"
)
ACCIDENT = re.compile(r"(?i)accident|\brta\b|road\s+traffic|fracture|injur|trauma|fall\s+from|burns?\b|dog\s+bite|snake\s+bite")
SPECIFIED = re.compile(
    r"(?i)cataract|hernia|hydrocele|hysterectomy|fibroid|gall\s*(?:stone|bladder)|cholecystectomy|kidney\s+stone|"
    r"renal\s+calcul|ureteric\s+calcul|lithotripsy|piles|haemorrhoid|hemorrhoid|fistula|fissure|sinusitis|septoplasty|"
    r"tonsil|adenoid|knee\s+replacement|hip\s+replacement|joint\s+replacement|varicose|benign\s+prostat|\bbph\b|turp"
)
MATERNITY = re.compile(r"(?i)deliver(?:y|ed)|caesarean|cesarean|\blscs\b|pregnan|obstetric|labou?r\s+room|antenatal")
EXCLUSION_HINTS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)cosmetic|aesthetic|rhinoplasty|liposuction|hair\s+transplant"), "Cosmetic or aesthetic treatment"),
    (re.compile(r"(?i)self[\s-]*inflicted|intentional\s+self"), "Self-inflicted injury"),
    (re.compile(r"(?i)experimental|clinical\s+trial|unproven"), "Experimental or unproven treatment"),
    (re.compile(r"(?i)alcohol\s+(?:intoxication|abuse|withdrawal)|drug\s+abuse|substance\s+abuse"), "Alcohol or drug abuse"),
    (re.compile(r"(?i)\bivf\b|infertility|assisted\s+reproduct"), "Infertility treatment"),
    (re.compile(r"(?i)bariatric|obesity\s+surgery"), "Obesity / weight-control treatment"),
]
NAME_STOP = {"mr", "mrs", "ms", "miss", "dr", "master", "baby", "smt", "shri", "sri", "kumari", "late"}
HOSPITAL_STOP = {
    "hospital",
    "hospitals",
    "clinic",
    "the",
    "and",
    "multi",
    "multispeciality",
    "speciality",
    "specialty",
    "super",
    "medical",
    "centre",
    "center",
    "pvt",
    "ltd",
    "limited",
    "private",
    "nursing",
    "home",
    "healthcare",
    "institute",
    "of",
    "sciences",
    "research",
    "trust",
    "memorial",
    "general",
    "&",
}
DEFAULT_WAITING = [
    {"condition": "Initial waiting period (illness)", "months": 1},
    {"condition": "Specified illnesses (e.g. cataract, hernia)", "months": 24},
    {"condition": "Pre-existing diseases", "months": 36},
]


@dataclass
class ClaimFacts:
    claim_type: str
    incident_date: date
    admission_date: date | None
    discharge_date: date | None
    claimed_amount: Decimal
    member_name: str
    hospital_name: str
    diagnosis_summary: str


@dataclass
class DocResult:
    document_id: str
    filename: str
    category: str
    sha256: str | None = None
    read_method: str = "NONE"  # PDF_TEXT | OCR | NONE
    issue: str | None = None  # NOT_MACHINE_READABLE | UNREADABLE | TOO_LARGE | UNSUPPORTED_TYPE | FETCH_FAILED
    issue_detail: str | None = None
    pages: int = 0
    extracted: Extracted | None = None
    extract_method: str | None = None  # AI | RULES
    ignored: str | None = None  # why the document was not used
    duplicate_of: list[str] = field(default_factory=list)  # claim numbers that used the same file / bill

    @property
    def usable(self) -> bool:
        return self.ignored is None and self.extracted is not None

    @property
    def doc_type(self) -> str:
        if self.ignored:
            return "IGNORED"
        return self.extracted.doc_type if self.extracted else "UNREADABLE"

    def summary(self) -> dict[str, Any]:
        """Stored with the assessment and shown to officers. Structured fields only; never the document text."""
        e = self.extracted
        return {
            "documentId": self.document_id,
            "filename": self.filename[:120],
            "category": self.category,
            "docType": self.doc_type,
            "typeConfidence": e.type_confidence if e else None,
            "readMethod": self.read_method,
            "extractMethod": self.extract_method,
            "pages": self.pages,
            "issue": self.issue,
            "issueDetail": self.issue_detail,
            "ignored": self.ignored,
            "duplicateOf": self.duplicate_of,
            "fields": e.model_dump(mode="json", by_alias=False, exclude_none=True, exclude={"doc_type", "type_confidence"}) if e else {},
        }


@dataclass
class Outcome:
    checks: list[dict[str, Any]] = field(default_factory=list)
    deductions: list[dict[str, Any]] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)
    risk_flags: list[dict[str, Any]] = field(default_factory=list)
    missing: list[dict[str, str]] = field(default_factory=list)
    customer_issues: list[str] = field(default_factory=list)  # what the customer can fix (missing / unreadable docs)
    recommendation: str = "NEED_INFO"
    max_payable: Decimal = Decimal("0")
    confidence: str = "LOW"
    reasons: list[dict[str, str]] = field(default_factory=list)

    def add(self, code: str, label: str, status: str, detail: str) -> None:
        self.checks.append({"code": code, "label": label, "status": status, "detail": detail})

    def flag(self, code: str, detail: str, severity: str = "MEDIUM") -> None:
        self.risk_flags.append({"code": code, "severity": severity, "detail": detail})

    def deduct(self, label: str, amount: Decimal, reason: str) -> None:
        if amount > 0:
            self.deductions.append({"label": label[:120], "amount": str(q(amount)), "reason": reason})

    def status_of(self, code: str) -> str | None:
        return next((c["status"] for c in self.checks if c["code"] == code), None)

    @property
    def hard_fail(self) -> bool:
        return any(c["status"] == FAIL and c["code"] in HARD_FAIL_CODES for c in self.checks)


def q(v: Decimal) -> Decimal:
    return v.quantize(CENT, rounding=ROUND_HALF_UP)


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    for day in (d.day, 30, 29, 28):
        try:
            return date(year, month, day)
        except ValueError:
            continue
    return date(year, month, 28)


def _tokens(name: str | None, stop: set[str]) -> set[str]:
    return {t for t in re.split(r"[^a-z]+", (name or "").lower()) if len(t) > 1 and t not in stop}


def names_match(a: str | None, b: str | None) -> bool:
    ta, tb = _tokens(a, NAME_STOP), _tokens(b, NAME_STOP)
    if not ta or not tb:
        return True  # nothing to compare
    common = ta & tb
    return len(common) >= min(2, len(ta), len(tb)) or (len(common) == 1 and (min(len(ta), len(tb)) == 1))


def hospitals_match(a: str | None, b: str | None) -> bool:
    ta, tb = _tokens(a, HOSPITAL_STOP), _tokens(b, HOSPITAL_STOP)
    return not ta or not tb or bool(ta & tb)


def _money(v: Any) -> Decimal:
    return v if isinstance(v, Decimal) else (parse_money(str(v)) or Decimal("0"))


def _limit_amount(limit: str | None) -> Decimal | None:
    """'Rs 2,000 per admission' -> 2000; 'Up to sum insured' -> None."""
    m = re.search(r"(?i)(?:rs\.?|inr|₹)\s*([0-9][0-9,]*)", limit or "")
    return parse_money(m.group(1)) if m else None


def run_checks(
    claim: ClaimFacts,
    eligibility: dict[str, Any],
    plan: dict[str, Any] | None,
    docs: list[DocResult],
) -> Outcome:
    out = Outcome()
    usable = [d for d in docs if d.usable]
    by_type: dict[str, list[DocResult]] = {}
    for d in usable:
        by_type.setdefault(d.doc_type, []).append(d)
    remaining = _money(eligibility.get("remainingSumInsured"))
    claimed = q(Decimal(claim.claimed_amount))
    is_ci = claim.claim_type == "CRITICAL_ILLNESS"

    # 1. Documents: ownership, readability, checklist (BR-CL-07)
    for d in docs:
        if d.ignored:
            out.flag("DOCUMENT_IGNORED", f"{d.filename}: {d.ignored}", "HIGH" if "another customer" in d.ignored else "MEDIUM")
    unreadable = [d for d in docs if not d.ignored and d.extracted is None]
    # Scans without OCR and download failures are not the customer's fault: the officer looks at those files.
    scans = [d for d in unreadable if d.issue in OFFICER_ISSUES]
    fixable = [d for d in unreadable if d.issue not in OFFICER_ISSUES]
    if not unreadable:
        out.add("DOCUMENTS_READABLE", "Documents could be read", PASS, f"{len(usable)} document(s) read")
    else:
        parts = [f"{d.filename} ({d.issue_detail or d.issue})" for d in unreadable]
        out.add("DOCUMENTS_READABLE", "Documents could be read", WARN, "; ".join(parts))
        for d in fixable:
            out.customer_issues.append(f"{d.filename} could not be read ({d.issue_detail or 'unreadable'}). Please upload a clear copy.")
    ev = evaluate(claim.claim_type, [d.doc_type for d in usable])
    out.missing = ev["missing"]
    if not ev["missing"]:
        out.add("REQUIRED_DOCUMENTS", "Required documents present", PASS, ", ".join(r["label"] for r in ev["met"]))
    elif scans:
        out.add(
            "REQUIRED_DOCUMENTS",
            "Required documents present",
            WARN,
            "Not found in the readable documents: "
            + ", ".join(r["label"] for r in ev["missing"])
            + f". {len(scans)} scanned document(s) need to be read by the officer.",
        )
    else:
        out.add("REQUIRED_DOCUMENTS", "Required documents present", FAIL, "Missing: " + ", ".join(r["label"] for r in ev["missing"]))
        out.customer_issues.extend(f"{r['label']} ({r['hint']})" for r in ev["missing"])

    # 2. Policy in force for this member on the incident date
    if eligibility.get("eligible"):
        out.add(
            "POLICY_ELIGIBLE",
            "Policy active and member covered on the incident date",
            PASS,
            f"{eligibility.get('startDate')} to {eligibility.get('endDate')}",
        )
    else:
        out.add(
            "POLICY_ELIGIBLE",
            "Policy active and member covered on the incident date",
            FAIL,
            "; ".join(eligibility.get("reasons") or ["Not eligible"]),
        )

    # 3. Patient and hospital match the claim
    mismatched = [
        d for d in usable if d.extracted and d.extracted.patient_name and not names_match(claim.member_name, d.extracted.patient_name)
    ]
    named = [d for d in usable if d.extracted and d.extracted.patient_name]
    if not named:
        out.add("PATIENT_MATCH", "Patient name matches the insured member", NA, "No patient name found in the documents")
    elif mismatched:
        out.add(
            "PATIENT_MATCH",
            "Patient name matches the insured member",
            WARN,
            "Different patient name in: " + ", ".join(d.filename for d in mismatched),
        )
        out.flag("PATIENT_NAME_MISMATCH", f"{len(mismatched)} document(s) name a different patient", "HIGH")
    else:
        out.add("PATIENT_MATCH", "Patient name matches the insured member", PASS, f"Matched in {len(named)} document(s)")
    hosp_docs = [d for d in usable if d.extracted and d.extracted.hospital_name]
    hosp_bad = [d for d in hosp_docs if not hospitals_match(claim.hospital_name, d.extracted.hospital_name if d.extracted else None)]
    if hosp_docs:
        out.add(
            "HOSPITAL_MATCH",
            "Hospital matches the claim",
            WARN if hosp_bad else PASS,
            ("Different hospital in: " + ", ".join(d.filename for d in hosp_bad)) if hosp_bad else "Consistent",
        )

    # 4. Dates
    summaries = by_type.get("DISCHARGE_SUMMARY", [])
    adm = next((d.extracted.admission_date for d in summaries if d.extracted and d.extracted.admission_date), None)
    dis = next((d.extracted.discharge_date for d in summaries if d.extracted and d.extracted.discharge_date), None)
    out.facts.update({"documentAdmissionDate": str(adm) if adm else None, "documentDischargeDate": str(dis) if dis else None})
    date_issues = []
    if adm and claim.admission_date and abs((adm - claim.admission_date).days) > 1:
        date_issues.append(f"admission {adm} in documents vs {claim.admission_date} on the claim")
    if dis and claim.discharge_date and abs((dis - claim.discharge_date).days) > 1:
        date_issues.append(f"discharge {dis} in documents vs {claim.discharge_date} on the claim")
    if adm and abs((adm - claim.incident_date).days) > 30:
        date_issues.append(f"admission {adm} is more than 30 days from the incident date {claim.incident_date}")
    if summaries and not (adm or dis):
        out.add("DATES_MATCH", "Treatment dates match the claim", NA, "No dates found in the discharge summary")
    elif summaries:
        out.add("DATES_MATCH", "Treatment dates match the claim", WARN if date_issues else PASS, "; ".join(date_issues) or "Consistent")
    if claim.claim_type == "HOSPITALISATION":
        a, b = adm or claim.admission_date, dis or claim.discharge_date
        if a and b:
            stay = (b - a).days
            out.facts["stayDays"] = stay
            out.add(
                "MINIMUM_STAY",
                "Hospitalised for at least 24 hours",
                PASS if stay >= 1 else WARN,
                f"{stay} day(s)" if stay >= 1 else "Admitted and discharged the same day; may be a day-care claim",
            )

    # 5. Waiting periods (BR-CL-09). Continuity runs from the first policy term.
    start = _parse(eligibility.get("firstStartDate")) or _parse(eligibility.get("startDate"))
    waiting: list[dict[str, Any]] = (plan or {}).get("waitingPeriods") or (plan or {}).get("waiting_periods") or DEFAULT_WAITING
    medical_text = " ".join(
        [claim.diagnosis_summary]
        + [d.extracted.diagnosis or "" for d in usable if d.extracted]
        + [" ".join(d.extracted.procedures) for d in usable if d.extracted]
    )
    accident = bool(ACCIDENT.search(medical_text))
    out.facts["accident"] = accident
    wp_fail, wp_warn = [], []
    if start:
        policy_age_days = (claim.incident_date - start).days
        out.facts["policyAgeDays"] = policy_age_days
        for wp in waiting:
            cond, months = str(wp.get("condition", "")), int(wp.get("months", 0))
            if months <= 0 or claim.incident_date >= add_months(start, months):
                continue
            lc = cond.lower()
            if "initial" in lc:
                if accident:
                    continue  # accidents are covered from day one
                wp_fail.append(f"{cond}: incident is within {months} month(s) of the policy start ({start})")
            elif "specified" in lc and SPECIFIED.search(medical_text):
                wp_fail.append(f"{cond}: treatment appears to be a specified illness within {months} months")
            elif "maternity" in lc and MATERNITY.search(medical_text):
                wp_fail.append(f"{cond}: maternity treatment within {months} months")
            elif "pre-existing" in lc or "pre existing" in lc:
                declared = bool((eligibility.get("member") or {}).get("preExisting"))
                mentioned = any(d.extracted and d.extracted.mentions_pre_existing for d in usable)
                if declared or mentioned:
                    why = "the member declared a pre-existing condition" if declared else "the documents mention a long-standing condition"
                    wp_warn.append(f"{cond} ({months} months): {why}; check whether this claim relates to it")
        if wp_fail:
            out.add("WAITING_PERIOD", "Waiting periods completed", FAIL, "; ".join(wp_fail))
        elif wp_warn:
            out.add("WAITING_PERIOD", "Waiting periods completed", WARN, "; ".join(wp_warn))
            out.flag("POSSIBLE_PRE_EXISTING", wp_warn[0], "HIGH")
        else:
            out.add(
                "WAITING_PERIOD",
                "Waiting periods completed",
                PASS,
                f"Policy in force for {policy_age_days} days" + (" (accident)" if accident else ""),
            )
    else:
        out.add("WAITING_PERIOD", "Waiting periods completed", NA, "Policy start date unknown")

    # 6. Exclusions screen (keyword hints only; the officer confirms)
    hits = sorted({label for rx, label in EXCLUSION_HINTS if rx.search(medical_text)})
    out.add(
        "EXCLUSIONS",
        "No policy exclusion applies",
        WARN if hits else PASS,
        ("Possible exclusion: " + ", ".join(hits)) if hits else "No exclusion keywords found",
    )
    if hits:
        out.flag("POSSIBLE_EXCLUSION", ", ".join(hits), "HIGH")

    # 7. Duplicate documents across claims
    dups = [d for d in docs if d.duplicate_of]
    if dups:
        detail = "; ".join(f"{d.filename} was also used in {', '.join(d.duplicate_of)}" for d in dups)
        out.add("DUPLICATE_DOCUMENTS", "Documents not used in another claim", WARN, detail)
        out.flag("DOCUMENT_REUSED", detail, "HIGH")
    else:
        out.add("DUPLICATE_DOCUMENTS", "Documents not used in another claim", PASS, "No re-used files or bill numbers")

    # 8. Amounts (BR-CL-10..13)
    if is_ci:
        payable = min(claimed, remaining)
        out.facts.update({"billedTotal": None, "benefit": "Lump sum on diagnosis"})
        out.add(
            "AMOUNTS",
            "Claimed amount within the benefit",
            PASS if claimed <= remaining else WARN,
            f"Claimed {claimed}, remaining sum insured {remaining}",
        )
    else:
        payable = _amounts(out, claim, claimed, plan, by_type)
    if payable > remaining:
        out.deduct("Above remaining sum insured", payable - remaining, "Payout cannot exceed the remaining sum insured")
        out.add("SUM_INSURED", "Within the remaining sum insured", WARN, f"Capped at the remaining sum insured {q(remaining)}")
        payable = remaining
    else:
        out.add("SUM_INSURED", "Within the remaining sum insured", PASS, f"Remaining sum insured {q(remaining)}")
    out.max_payable = q(max(payable, Decimal("0")))
    out.facts.update({"claimedAmount": str(claimed), "remainingSumInsured": str(q(remaining)), "maxPayable": str(out.max_payable)})

    _propose(out, claimed, bool(scans), [d for d in usable if d.extract_method == "RULES"])
    return out


def _parse(v: Any) -> date | None:
    try:
        return date.fromisoformat(str(v)) if v else None
    except ValueError:
        return None


def _amounts(
    out: Outcome, claim: ClaimFacts, claimed: Decimal, plan: dict[str, Any] | None, by_type: dict[str, list[DocResult]]
) -> Decimal:
    def distinct(docs: list[DocResult]) -> list[DocResult]:
        seen, res = set(), []
        for d in docs:
            e = d.extracted
            if e is None or e.bill_total is None:
                continue
            key = (re.sub(r"\W", "", (e.bill_number or "").lower()) or d.document_id, e.bill_total)
            if key not in seen:
                seen.add(key)
                res.append(d)
        return res

    finals = distinct(by_type.get("FINAL_BILL", []))
    itemised = distinct(by_type.get("ITEMISED_BILL", []))
    pharmacy = distinct(by_type.get("PHARMACY_BILL", []))
    hospital_docs = finals or itemised  # an itemised bill is usually the break-up of the final bill: count one of them
    hospital = sum((d.extracted.bill_total for d in hospital_docs if d.extracted and d.extracted.bill_total), Decimal("0"))
    pharma = sum((d.extracted.bill_total for d in pharmacy if d.extracted and d.extracted.bill_total), Decimal("0"))
    billed = q(hospital + pharma)
    paid = q(
        sum((d.extracted.amount_paid for d in by_type.get("PAYMENT_RECEIPT", []) if d.extracted and d.extracted.amount_paid), Decimal("0"))
    )
    out.facts.update(
        {"billedHospital": str(q(hospital)), "billedPharmacy": str(q(pharma)), "billedTotal": str(billed), "receiptsTotal": str(paid)}
    )

    # arithmetic of each bill
    bad = []
    for d in [*finals, *itemised, *pharmacy]:
        e = d.extracted
        if e and e.line_items and e.bill_total:
            s = sum((i.amount for i in e.line_items), Decimal("0"))
            if abs(s - e.bill_total) > max(Decimal("10"), e.bill_total * Decimal("0.01")):
                bad.append(f"{d.filename}: items add up to {q(s)} but the total says {q(e.bill_total)}")
    if bad:
        out.add("BILL_ARITHMETIC", "Bill items add up to the bill total", WARN, "; ".join(bad))
        out.flag("BILL_TOTAL_MISMATCH", bad[0], "MEDIUM")
    elif any(d.extracted and d.extracted.line_items for d in [*finals, *itemised, *pharmacy]):
        out.add("BILL_ARITHMETIC", "Bill items add up to the bill total", PASS, "Totals agree")

    if billed > 0 and paid > 0 and paid < billed * Decimal("0.99"):
        out.add("PAYMENT_PROOF", "Receipts cover the bills", WARN, f"Receipts total {paid}, bills total {billed}")
    elif billed > 0 and paid > 0:
        out.add("PAYMENT_PROOF", "Receipts cover the bills", PASS, f"Receipts total {paid}")

    if billed <= 0:
        out.add("CLAIMED_VS_BILLED", "Claimed amount supported by bills", WARN if not out.missing else NA, "No bill total could be read")
        payable = claimed  # nothing to cap against; confidence will be low
    elif claimed > billed:
        out.add("CLAIMED_VS_BILLED", "Claimed amount supported by bills", WARN, f"Claimed {claimed} but bills total {billed}")
        out.deduct("Claimed above billed amount", claimed - billed, "Only billed expenses can be reimbursed")
        payable = billed
    else:
        out.add("CLAIMED_VS_BILLED", "Claimed amount supported by bills", PASS, f"Claimed {claimed}, bills total {billed}")
        payable = claimed

    # non-payable items and coverage limits, taken from the hospital bill break-up and pharmacy bills
    items = [i for d in [*(itemised or finals), *pharmacy] if d.extracted for i in d.extracted.line_items]
    non_pay = [i for i in items if NON_PAYABLE.search(i.description)]
    for i in non_pay:
        out.deduct(i.description, i.amount, "Non-medical / non-payable item")
    limits = {str(c.get("name", "")).lower(): _limit_amount(c.get("limit")) for c in (plan or {}).get("coverage", [])}
    amb_limit = next((v for k, v in limits.items() if "ambulance" in k and v), None)
    amb = sum((i.amount for i in items if re.search(r"(?i)ambulance", i.description)), Decimal("0"))
    if amb_limit is not None and amb > amb_limit:
        out.deduct("Ambulance above plan limit", amb - amb_limit, f"Plan limit is {amb_limit} per admission")
    total_ded = sum((Decimal(x["amount"]) for x in out.deductions if x["label"] != "Claimed above billed amount"), Decimal("0"))
    if non_pay or (amb_limit is not None and amb > amb_limit):
        out.add("NON_PAYABLE_ITEMS", "Non-payable items and limits", WARN, f"{len(out.deductions)} deduction(s), {q(total_ded)} in total")
    elif items:
        out.add("NON_PAYABLE_ITEMS", "Non-payable items and limits", PASS, "None found in the bill items")
    payable = min(payable, billed - total_ded) if billed > 0 else payable - total_ded

    # co-payment stated in the plan's features, e.g. "20% co-payment"
    features = " ".join((plan or {}).get("keyFeatures") or (plan or {}).get("key_features") or [])
    m = re.search(r"(\d{1,2})\s*%\s*co-?pay", features, re.I)
    if m and payable > 0:
        pct = Decimal(m.group(1))
        copay = q(payable * pct / 100)
        out.deduct(f"{pct}% co-payment", copay, "Co-payment under the plan")
        payable -= copay
    return payable


def _propose(out: Outcome, claimed: Decimal, has_scans: bool, rules_docs: list[DocResult]) -> None:
    fails = [c for c in out.checks if c["status"] == FAIL]
    warns = [c for c in out.checks if c["status"] == WARN]
    if out.status_of("REQUIRED_DOCUMENTS") != PASS or out.customer_issues:
        out.recommendation = "NEED_INFO"
        out.reasons.append(
            {
                "code": "DOCUMENTS",
                "text": "Documents are missing or unreadable"
                + (" (some documents must be read by the officer)" if has_scans and not out.customer_issues else ""),
            }
        )
    elif out.hard_fail:
        out.recommendation = "REJECT"
        out.reasons.extend({"code": c["code"], "text": c["detail"]} for c in fails if c["code"] in HARD_FAIL_CODES)
    elif out.max_payable <= 0:
        out.recommendation = "REJECT"
        out.reasons.append({"code": "NOTHING_PAYABLE", "text": "Nothing remains payable after deductions"})
    elif out.max_payable < claimed:
        out.recommendation = "PARTIAL"
        out.reasons.append({"code": "DEDUCTIONS", "text": f"Payable {out.max_payable} of {claimed} claimed after deductions"})
    else:
        out.recommendation = "APPROVE"
        out.reasons.append({"code": "ALL_CHECKS", "text": "Documents support the full claimed amount"})
    if fails or has_scans or rules_docs:
        out.confidence = "LOW"
    elif warns:
        out.confidence = "MEDIUM"
    else:
        out.confidence = "HIGH"
