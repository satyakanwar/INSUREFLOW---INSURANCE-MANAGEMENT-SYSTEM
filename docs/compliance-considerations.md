# Compliance considerations (India) - for qualified review

**InsureFlow does not claim compliance with any law or regulation.** This list exists so a qualified legal/compliance team can review the
design before any real-world use. Items are design considerations, not legal advice.

| Area | Consideration | Current design support |
|---|---|---|
| Digital Personal Data Protection Act, 2023 | Notice and consent, purpose limitation, data principal rights (access, correction, erasure), breach notification, retention limits | Registration consent checkbox; data minimisation (last-4 ID only); retention periods **not yet defined** (open item) |
| IRDAI regulations and guidelines | Product approval, policyholder protection, free-look period, claim settlement timelines, grievance redressal, KYC norms | Plans flagged illustrative; free-look configurable; claim timelines not enforced; grievance workflow not built |
| RBI / payment rules | Card data must not be stored; use an authorised payment aggregator | No card data stored; mock gateway; Razorpay-style signature flow prepared |
| GST | Individual health insurance exempt from 22 Sep 2025 per DFS FAQ; group policies differ | Dated, configurable tax table; verify before go-live |
| CERT-In directions (2022) | Log retention and incident reporting timelines | JSON logs + audit trail; log retention policy to be set on the VM |
| Health data | Sensitive personal data handling | Excluded from events, logs and audit summaries; role-restricted visibility |

Open items: data retention schedule, consent records per purpose, data-principal request workflow, grievance handling, claim TAT monitoring.
