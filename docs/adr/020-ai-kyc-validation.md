# ADR-020: AI KYC validation inside customer-service (the AI checks, an underwriter decides)

Status: Accepted (2026-12-04). Builds on ADR-018 (shared Foundry LLM layer) and ADR-019 (claim assessment pattern).

## Context
Today an underwriter opens every KYC upload and checks it by eye (right document? readable? same person? not expired?).
Existing safeguards: complete profile and age 18-100 before KYC, 1-5 files, PDF/PNG/JPEG by signature, 10 MB, same-file
re-upload blocked, only the last 4 ID characters stored, private storage, `kyc:verify` for underwriter/admin.

Decisions confirmed with the product owner on 2026-12-03: **Phase 1 + Phase 2**, **ask the customer to re-upload
automatically** when the problem is something they can fix, and build it **inside customer-service** (owner of KYC status).

## Decision
**Flow** - on `submit_kyc` a check is queued (`kyc_checks` table, worker with retries, same pattern as ADR-019). The worker:
1. **Fetches** the KYC files through document-service with customer-service's service token (no shared storage or database).
   Only files owned by the customer and uploaded as category KYC are used.
2. **Reads** text (pypdf; OCR via Azure Document Intelligence when configured; otherwise "officer must read").
3. **Extracts** with the Foundry model (strict JSON, schema-validated): document type (PAN, AADHAAR, PASSPORT,
   DRIVING_LICENCE, VOTER_ID, ADDRESS_PROOF, OTHER, NOT_AN_ID), name, date of birth, ID number (used in memory only),
   expiry date, address, masked-Aadhaar flag, quality issues (blurred, cropped, one side only, screenshot).
   Fallback without a model: keyword/regex extraction, confidence LOW.
4. **Checks in code** (phase 1): document type = ID type chosen; readable (OCR mean word confidence >= `KYC_AI_MIN_OCR_CONFIDENCE`, else "blurred"); whole document visible; not expired; name match score with the
   profile (initials and order tolerated); date of birth = profile; last 4 typed = last 4 on the ID; ID number format
   (PAN pattern with 4th letter P, Aadhaar 12 digits + Verhoeff checksum, passport pattern); Aadhaar must be masked;
   age 18-100.
   **Fraud signals** (phase 2, flags only): the same ID fingerprint (HMAC of the normalised ID number, or of
   name + date of birth + last 4) on another customer; the same file on another customer; PDF producer / metadata
   suggests an image or PDF editor, or the PDF was modified after creation; tamper signs reported by the model. Flags show
   a count of other accounts, never who they are.
5. **Recommends** VERIFY / NEEDS_REVIEW / REJECT, or RESUBMIT when the customer must fix the upload, with confidence and reasons. Guards: any failed hard check
   (wrong type, last-4 mismatch, expired, invalid format, under 18) -> never VERIFY; any warning -> at most MEDIUM;
   rules-only or unreadable -> LOW; a fraud flag -> NEEDS_REVIEW at best.
6. **Customer-fixable problems** (wrong document type, unreadable, expired, unmasked Aadhaar, missing side) -> KYC moves
   to `RESUBMISSION_REQUIRED` with a friendly message listing what to fix (at most `KYC_AI_MAX_AUTO_RESUBMITS`=2 times per
   customer; then it waits for the underwriter with recommendation RESUBMIT). The customer re-submits as after a
   rejection; the underwriter can still verify or reject from this status. Never used for mismatches or fraud signals.
   Scans the system could not read (no OCR) are left for the underwriter, not sent back.
7. **Fast track** (phase 2): clean results (all checks PASS, HIGH confidence, no flags) are marked `fastTrack=true` and
   sorted first in the underwriter queue. **No automatic verification.**

**Human in the loop** - only an underwriter/admin (`kyc:verify`) verifies or rejects. The decision records
`ai_outcome` = AGREED / REVIEWED (the AI said NEEDS_REVIEW) / OVERRIDDEN / NO_AI; overriding the AI needs a reason
(>= 5 characters; `POST /kyc/verify` takes an optional `{"reason"}`). A check for an older submission never counts.

**Privacy** - the full ID number, address and photo are never stored or logged: the check keeps document type,
match results, masked last 4, expiry month/year, flags and reasons. The fraud fingerprint is an HMAC (secret key in
`.env`), not the number. Document text goes only to the configured Foundry deployment and is never persisted.
Customers see only the re-upload message, never the AI result. Tests use clearly fake sample IDs only.

**API** (customer-service)
- `GET /api/v1/customers/{id}/kyc/check` - `kyc:verify`: latest run and latest completed run.
- `POST /api/v1/customers/{id}/kyc/check/rerun` - `kyc:verify`; 202.
- KYC list for underwriters gains `kycAiRecommendation`, `kycAiConfidence`, `kycAiFastTrack`, a `fastTrack` filter, and in
  the PENDING / RESUBMISSION_REQUIRED views sorts fast-track first, then oldest submission.
- `CustomerOut.kycResubmitMessage` - what to fix, shown to the customer.

**Events** - `KycCheckCompleted`, `KycResubmissionRequested` (notification to the customer). No personal data in payloads.

**Config** - `KYC_AI_ENABLED`, `KYC_AI_AUTO_RESUBMIT`, `KYC_AI_MAX_AUTO_RESUBMITS`, `KYC_AI_MIN_OCR_CONFIDENCE`,
`KYC_AI_FINGERPRINT_KEY` (falls back to `SERVICE_CLIENT_SECRET`), `FOUNDRY_*`, `OCR_PROVIDER`, `DOCUMENT_SERVICE_URL`.

**Shared code** - document reading (pypdf, Document Intelligence OCR, PDF metadata hints) moved from claims-service to
`insureflow_common.docread`; claims keeps a re-export module. `kyc_status` widened to 30 characters.

## Consequences
- Underwriters get a checked, explained recommendation; customers learn about fixable problems in seconds, not days.
- Without a model, or with `KYC_AI_ENABLED=false`, KYC works exactly as before.
- The text model cannot see photos: blur is judged from OCR word confidence, so without OCR a photo is left for the
  underwriter. Face matching and visual forgery detection are out of scope.
- Image-only checks give "looks right", not proof of identity; official verification (PAN/DigiLocker/CKYC through a
  licensed provider) remains a later phase.
- Name matching across scripts and transliterations is imperfect; mismatches are warnings for the underwriter, never automatic rejections.
