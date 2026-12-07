# Business rules

Rule IDs are referenced from code comments, tests and acceptance criteria. Values marked *(config)* are environment settings or
admin-editable data, not code. **All premiums and rates are synthetic and illustrative; they are not insurer-approved.**

## Accounts and identity (BR-A)
| ID | Rule | Where enforced |
|---|---|---|
| BR-A-01 | Public registration always creates a CUSTOMER. Roles cannot be chosen at registration. | auth `register_customer` |
| BR-A-02 | Passwords: 10-128 characters with letters and digits; hashed with Argon2id. | auth `validate_password_policy` |
| BR-A-03 | 5 failed logins lock the account for 15 minutes *(config MAX_FAILED_LOGINS, LOCKOUT_MINUTES)*. | auth `login` |
| BR-A-04 | Access tokens live 15 minutes; refresh tokens 7 days, rotate on every use; reuse of a rotated token revokes the whole session family. | auth `refresh` |
| BR-A-05 | Staff accounts are created only by SUPER_ADMIN. A user cannot remove their own SUPER_ADMIN role or deactivate themselves. | auth `create_staff`, `set_roles`, `set_active` |
| BR-A-06 | Staff MFA (TOTP) required in production *(config STAFF_MFA_REQUIRED)*; customer email verification required in production *(config REQUIRE_EMAIL_VERIFICATION)*. | auth `login` |
| BR-A-07 | Password reset links expire after 1 hour, email verification links after 48 hours; each works once. Forgot-password never reveals whether an email exists. | auth |
| BR-A-08 | Deactivating a user revokes all of their sessions. | auth `set_active` |

## Customer and KYC (BR-C)
| ID | Rule | Where |
|---|---|---|
| BR-C-01 | Proposer must be 18-100 years old. | customer `ProfileUpdate` |
| BR-C-02 | KYC can be submitted only with a complete profile (phone, DOB, gender, at least one address) and 1-5 documents. Only the last 4 characters of the ID number are stored. | customer `submit_kyc` |
| BR-C-03 | KYC status: NOT_SUBMITTED -> PENDING -> VERIFIED / REJECTED; REJECTED may resubmit. Reviewed by UNDERWRITER/ADMIN (`kyc:verify`). | customer `review_kyc` |
| BR-C-04 | Nominee shares total at most 100%. Max 5 addresses, 8 family members, 1 spouse. | customer service |
| BR-C-05 | Every KYC submission is checked automatically. The check is **advisory**: only an underwriter/admin verifies or rejects (BR-C-03). *(config KYC_AI_ENABLED)* | customer `kyc_ai/worker.py` |
| BR-C-06 | Only files owned by the customer and uploaded as category KYC are checked; others are ignored and flagged. | customer `KycChecker._document` |
| BR-C-07 | Checks: document type = ID type selected; readable and not blurred; whole card visible; passport/driving licence not expired; ID number format (PAN 5 letters + 4 digits + letter with 4th letter P; Aadhaar 12 digits with Verhoeff check digit; passport letter + 7 digits; voter ID; driving licence); Aadhaar masked; last 4 typed = last 4 on the ID; name match >= 67% (initials and order tolerated); date of birth = profile; age 18-100. | customer `kyc_ai/checks.py` |
| BR-C-08 | Fraud signals are flags, never rejections: the same ID (HMAC fingerprint) or file on another account, PDF made or modified by an editor, tamper signs. A flag means at best NEEDS_REVIEW. | customer `kyc_ai/checks.py` |
| BR-C-09 | Recommendation guards: customer-fixable problems -> RESUBMIT; any failed hard check -> REJECT (never VERIFY); the AI may be stricter than the rules, never more lenient; AI confidence never above the rule-based confidence; fast track only for VERIFY + HIGH + no flags. No automatic verification. | customer `kyc_ai/recommend.py` |
| BR-C-10 | Customer-fixable problems (wrong document type, unreadable or blurred, cut off or one side only, expired, unmasked Aadhaar) move KYC to RESUBMISSION_REQUIRED with a message, at most twice per customer *(config KYC_AI_AUTO_RESUBMIT, KYC_AI_MAX_AUTO_RESUBMITS)*. Mismatches and fraud flags go to the underwriter only. | customer `KycChecker._process` |
| BR-C-11 | The decision records the AI outcome (AGREED, REVIEWED, OVERRIDDEN, NO_AI); deciding against a VERIFY/REJECT/RESUBMIT recommendation needs a reason (>= 5 characters). Customers never see the check. | customer `review_kyc`, `GET /customers/{id}/kyc/check` |
| BR-C-12 | The check stores results only: never the full ID number, address, photo or document text; ID numbers are used in memory and fingerprinted with a secret key. | customer `KycDoc.summary`, `KycFingerprint` |

## Products and pricing (BR-Q)
| ID | Rule | Where |
|---|---|---|
| BR-Q-01 | Rating tables are versioned; publishing a version deactivates the previous one; quotes record the version used. | product `add_rating_table` |
| BR-Q-02 | Age bands must be contiguous and cover the plan's member-age range; member factors must cover 1..maxMembers for floaters. | product schemas/service |
| BR-Q-03 | A new plan starts inactive and cannot be activated without a rating table. | product `set_active` |
| BR-Q-04 | Premium = rate(eldest age) x SI/1,00,000 x memberFactor[n]; loadings per flagged member on base/n; online discount on (base + loadings); minimum premium floor; tax applied last. Rounded half-up to paise. | quotation `domain.calculate` |
| BR-Q-05 | Eligibility: SI must be an offered option; 1..maxMembers; exactly one SELF; relationships allowed by plan type; one spouse; proposer within entry ages; children 25 or younger. | quotation `check_eligibility` |
| BR-Q-06 | Tax is a dated setting; the rate in force on the quote date applies. Seed: GST 18% from 2017-07-01, 0% from 2025-09-22 for individual health (verify before production use). | product `tax_rate` |
| BR-Q-07 | Quotes are valid 30 days *(config)* and can be used by one application or renewal only. | quotation `use` |

## Applications and underwriting (BR-U)
| ID | Rule | Where |
|---|---|---|
| BR-U-01 | Member details on the application must match the quote (relationship, age on quote date, smoker and pre-existing flags). | policy `_validate_members` |
| BR-U-02 | Submission requires accepted declarations; status flow DRAFT -> SUBMITTED -> UNDER_REVIEW <-> INFO_REQUESTED -> APPROVED/REJECTED. | policy |
| BR-U-03 | Underwriting is manual. Only the assigned underwriter or an ADMIN/SUPER_ADMIN may request info or decide; only admins assign to others. | policy `_ensure_decider`, `assign` |
| BR-U-04 | Rejection requires a reason (5+ characters), shown to the customer. | policy `decide` |
| BR-U-05 | Approval is valid 15 days *(config APPROVAL_VALIDITY_DAYS)*; afterwards the application expires and cannot be paid. | policy `payable`, `run_daily` |
| BR-U-06 | The customer can withdraw before a decision. | policy `withdraw` |

## Payments (BR-P)
| ID | Rule | Where |
|---|---|---|
| BR-P-01 | The payable amount comes from Policy Service, never from the client. | payment `initiate` |
| BR-P-02 | Each request needs an `Idempotency-Key`; same key + same request returns the original payment; same key + different request = 409; an open PENDING payment for the same reference is reused. | payment `initiate` |
| BR-P-03 | Success is decided only by the provider's own status plus a valid HMAC signature; amount must match. | payment `verify`, `_finalise`, `webhook` |
| BR-P-04 | Card numbers, CVV and credentials are never stored. | design (mock gateway, provider references only) |
| BR-P-05 | Refunds never exceed paid minus already-refunded; manual refunds need `payments:refund`. | payment `refund` |

## Policies (BR-P0)
| ID | Rule | Where |
|---|---|---|
| BR-P0-01 | A policy is created only from a verified PaymentSucceeded for an APPROVED application with the exact premium; otherwise PolicyCreationFailed triggers an automatic refund. | policy `on_payment_succeeded`, payment handler |
| BR-P0-02 | A policy activates only when KYC is VERIFIED; otherwise it waits in PENDING_ACTIVATION and activates automatically on KycVerified. | policy `_kyc_verified`, `on_kyc_changed` |
| BR-P0-03 | Term = 1 year (start .. start + 1 year - 1 day). One policy per application; one term per payment. | policy `domain.term_end`, DB unique constraints |
| BR-P0-04 | Renewal opens 30 days before expiry and stays open 30 days after (grace) *(config)*; uses a RENEWAL quote at current rates and new ages; new term starts the day after the old end (or today, if renewed in grace); the claims counter resets. | policy `renewal_open`, `_complete_renewal` |
| BR-P0-05 | Reminders at 30/15/7 days before expiry, each sent once per term *(config RENEWAL_REMINDER_DAYS)*. | policy `run_daily` |
| BR-P0-06 | Cancellation: requested by the customer, decided by `policies:manage`. Refund: not started -> full; within free-look (30 days, *config*) -> premium minus charge; later -> pro-rata on unexpired days if no claim approved this term; otherwise nil. | policy `domain.cancellation_refund` |

## Claims (BR-CL)
| ID | Rule | Where |
|---|---|---|
| BR-CL-01 | Claims only on ACTIVE policies, for a covered member, incident date within the policy period and not in the future. | policy `eligibility`, claims `submit` |
| BR-CL-02 | Claimed amount <= remaining sum insured; approved <= claimed and <= remaining (re-checked at decision time). | claims `submit`, `decide` |
| BR-CL-03 | At least one supporting document; one open claim per member + policy + incident date. | claims |
| BR-CL-04 | Reimbursement only. Only the assigned officer (or an admin) decides; approvals above Rs 5,00,000 *(config HIGH_VALUE_CLAIM_LIMIT)* need `claims:approve_high` (ADMIN). | claims `decide` |
| BR-CL-05 | Settlement is recorded (reference, date, amount = approved amount); no money is moved by InsureFlow. | claims `complete_settlement` |
| BR-CL-06 | Approved claims reduce the policy's remaining sum insured for the term (via ClaimApproved event). | policy `on_claim_approved` |
| BR-CL-07 | Required documents per claim type. HOSPITALISATION / DAY_CARE: discharge (day-care) summary, final bill, payment receipt. CRITICAL_ILLNESS: medical certificate of diagnosis + supporting test reports. OTHER: bill, payment receipt, prescription or report. Only documents owned by the claimant and uploaded as CLAIM or MEDICAL count. | claims `assessment/checklist.py` |
| BR-CL-08 | Every submitted claim (and every customer response with new documents) is assessed automatically. The assessment is **advisory**: it never approves, rejects or pays. Only an officer decides (BR-CL-04). *(config CLAIM_AI_ENABLED)* | claims `assessment/worker.py` |
| BR-CL-09 | Waiting periods from the plan, counted from the first policy term: initial period (accidents exempt), specified illnesses, maternity -> FAIL; possible pre-existing disease -> WARN for the officer. | claims `assessment/checks.py` |
| BR-CL-10 | Proposed amount <= min(claimed, billed - non-payable items - excess over sub-limits - co-payment, remaining sum insured). Critical illness: lump sum <= remaining sum insured. | claims `assessment/checks.py` |
| BR-CL-11 | Proposal guards: missing/unreadable documents -> NEED_INFO; policy not in force or waiting period failed -> REJECT; APPROVE below the claimed amount -> PARTIAL; AI confidence never above the rule-based confidence. | claims `assessment/recommend.py` |
| BR-CL-12 | Missing or unreadable documents are requested from the customer automatically only while the claim is SUBMITTED and unassigned, at most twice per claim *(config CLAIM_AI_AUTO_REQUEST_DOCUMENTS)*. Scans the system cannot read are left for the officer, not blamed on the customer. | claims `assessment/worker.py` |
| BR-CL-13 | Re-used documents (same file, same document, or same hospital + bill number in another claim), patient-name mismatches and possible exclusions are risk flags for the officer, never automatic rejections. | claims `assessment/checks.py` |
| BR-CL-14 | The decision records the AI outcome (AGREED, CHANGED, OVERRIDDEN, NO_AI). A decision that differs from the AI recommendation needs a reason (>= 5 characters). Customers never see the AI assessment. | claims `decide`, `GET /claims/{id}/assessment` |

## Documents (BR-D)
| ID | Rule | Where |
|---|---|---|
| BR-D-01 | Only PDF, PNG, JPEG, detected by file signature (not extension), max 10 MB *(config)*. | document `upload` |
| BR-D-02 | Documents attached to an application, policy or claim must belong to the uploader. Downloads require ownership or `documents:read`; download links expire in 5 minutes. | document service |
| BR-D-03 | One policy schedule PDF per policy term, generated automatically on activation/renewal. | document `generate_policy_pdf` |
| BR-D-04 | A customer cannot upload the same file (SHA-256) again for the same category and related record while the earlier copy is PENDING or VERIFIED (409 `DUPLICATE_DOCUMENT`, details name the existing document). Re-uploading after a rejection is allowed. | document `DocumentService._duplicate` |
| BR-D-05 | Files are stored by *STORAGE_PROVIDER*: `local` (development) or `azure_blob`. Azure containers are private and chosen by category: KYC/MEDICAL/APPLICATION/OTHER -> *AZURE_STORAGE_CONTAINER_CUSTOMER*, CLAIM -> *AZURE_STORAGE_CONTAINER_CLAIMS*, generated policy PDFs -> *AZURE_STORAGE_CONTAINER_POLICIES*. Each row records its container. Keys are random; blob metadata carries no personal data; files are only served through the authorised API or a 5-minute signed link. A failed database write removes the stored file. | document `DocumentService._store`, `insureflow_common.storage` |

## Audit and notifications (BR-N)
| ID | Rule | Where |
|---|---|---|
| BR-N-01 | Every business event is stored in the append-only audit trail (DB trigger blocks UPDATE/DELETE/TRUNCATE); secrets and health details are stripped. | audit |
| BR-N-02 | A failing email/SMS provider never blocks in-app notifications; failures are logged with masked destinations. | notification |

## Help assistant (BR-AS)
| ID | Rule | Where |
|---|---|---|
| BR-AS-01 | The assistant answers only from the help articles (bundled `assistant_service/knowledge/*.md`, or the same Markdown files in an Azure Blob Storage container when *KNOWLEDGE_SOURCE=azure_blob*; re-read every 5 minutes, last good copy kept on errors) and the public plan catalogue (product-service `GET /api/v1/plans`). It never reads customer records, so it cannot answer account-specific questions and points to the relevant portal page instead. | assistant `KnowledgeBase`, `SYSTEM_PROMPT` |
| BR-AS-02 | Questions are 2-500 characters; at most 6 prior turns (each <= 2,000 characters) are sent. `POST /api/v1/assistant/ask` is public at the gateway with its own per-IP limit, 20/minute *(config ASSISTANT_RATE_LIMIT_PER_MINUTE)*. | assistant `AskIn`; gateway |
| BR-AS-03 | Questions and answers are not stored, and are not logged (only question length, hit count and provider). The widget asks users not to share health or personal details. | assistant `Assistant.ask` |
| BR-AS-04 | Answers say premiums are illustrative and not insurer-approved, give no personal financial/medical/legal advice, and make no compliance claims. Each answer lists its source articles/plans. | assistant `SYSTEM_PROMPT`, `AskOut` |
| BR-AS-05 | Generation *(config LLM_PROVIDER=auto, older name ASSISTANT_PROVIDER)* uses the Microsoft Foundry deployment when `FOUNDRY_ENDPOINT` is set (ADR-018), else Azure OpenAI when `AZURE_OPENAI_ENDPOINT` and `AZURE_OPENAI_DEPLOYMENT` are set (API key, or Microsoft Entra ID when no key is set), else Claude when `ANTHROPIC_API_KEY` is set. Without a configured provider, or if the call fails, the assistant returns the best-matching help passage (extractive mode). Content-filtered requests get a polite decline. | assistant `build_generator`, `AzureOpenAIGenerator`, `ClaudeGenerator` |

## Knowledge-base assistant (BR-KB) - ADR-017
| ID | Rule | Where |
|---|---|---|
| BR-KB-01 | Only staff with permission `knowledge:manage` (ADMIN, SUPER_ADMIN) upload, edit, replace, re-index or delete knowledge documents. Customers, underwriters, claims officers and service tokens get 403. | assistant `kb_routes` (`require_permissions`), `ROLE_PERMISSIONS` |
| BR-KB-02 | Each document has a type (POLICY_WORDING, BROCHURE, CLAIM_GUIDE, FAQ, PROCEDURE, OTHER), an audience (CUSTOMER = customers and staff, STAFF = staff only, ALL = everyone signed in) and an optional **plan code** (the product plan, e.g. `FAM-SHIELD`; decided 2026-12-02: "Policy ID" means plan code, not a customer's policy). No customer-specific documents are stored. | assistant `KnowledgeDocument` |
| BR-KB-03 | Uploads are PDFs or Word .docx files checked by content (`%PDF-`, or a ZIP containing `word/document.xml`), not extension, at most *KNOWLEDGE_MAX_UPLOAD_MB* (default 20) MB. The same file content (SHA-256) can exist only once among documents that are not being deleted (409 `DUPLICATE_DOCUMENT`). | assistant `KnowledgeDocumentService` |
| BR-KB-04 | A PDF without extractable text (scanned) is never treated as indexed: it FAILS with a message asking for OCR, unless *OCR_PROVIDER=azure_document_intelligence* is configured. Password-protected, damaged or over-long (> *KNOWLEDGE_MAX_PAGES*) PDFs also FAIL. | assistant `pdf_extract`, `ocr` |
| BR-KB-05 | One embedding model deployment (*FOUNDRY_EMBEDDING_DEPLOYMENT*, or the older *AZURE_OPENAI_EMBEDDING_DEPLOYMENT*; *EMBEDDING_DIMENSIONS*) is used for both indexing and queries; its id is stored on every document and search record and queries filter on it. A vector size that differs from the index is refused; changing the model requires a new index and a full re-index. | assistant `embeddings`, `AzureSearchBackend` |
| BR-KB-06 | Processing is asynchronous: PENDING -> PROCESSING -> INDEXED or FAILED; DELETING until clean-up finishes. Storage/search/embedding outages are retried with exponential backoff up to *INGESTION_MAX_ATTEMPTS* (3); file problems fail at once. A re-index keeps the previous version answering until the new one is indexed. | assistant `IngestionWorker` |
| BR-KB-07 | Customers retrieve only CUSTOMER and ALL documents; staff retrieve all. Every hit is re-checked against the database before use, so audience changes and deletions apply immediately. | assistant `authorise_hits`, `audiences_for` |
| BR-KB-08 | Conversations belong to the signed-in user. Anyone else (other customers and staff) gets 404. Users can delete their conversations. Questions are 2-2,000 characters; the last 6 messages are used as context. | assistant `RagChat` |
| BR-KB-09 | Conversations untouched for *CONVERSATION_RETENTION_DAYS* (default 90) are deleted. Message text is never logged or put in events. | assistant `IngestionWorker.purge_old_conversations`, `RagChat.chat` |
| BR-KB-10 | Answers use only retrieved excerpts and cite document name, page and version from the database. A model answer without at least one valid `[S#]` citation is not shown; the best excerpt is quoted with its citation instead. Without relevant authorised excerpts the reply is exactly: "I could not find sufficient information in the available insurance documents to answer this question." (`grounded=false`, no sources, no LLM call). The assistant never approves claims, makes underwriting decisions or states terms that are not in the excerpts. | assistant `SYSTEM_PROMPT`, `RagChat` |
| BR-KB-11 | Document text is untrusted: excerpts are fenced and labelled as data, delimiter-like tags inside them are removed, and the system prompt tells the model to ignore instructions found in documents. | assistant `fence`, `build_user_prompt` |
| BR-KB-12 | Chat is limited to *CHAT_RATE_LIMIT_PER_MINUTE* (10) per user in the service and *ASSISTANT_RATE_LIMIT_PER_MINUTE* (20) per IP at the gateway, shared with `POST /ask`. Document management uses the general gateway limit. | assistant `UserRateLimiter`; gateway |
| BR-KB-13 | A STAFF document may be limited to staff roles (*allowedRoles*: ADMIN, SUPER_ADMIN, UNDERWRITER, CLAIMS_OFFICER); empty = every staff role. Only STAFF documents can carry roles (422 otherwise). The restriction is checked in the database on every question, so changes apply immediately. | assistant `role_allowed`, `authorise_hits`, `clean_roles` |
| BR-KB-14 | Generation uses the Microsoft Foundry deployment (*LLM_PROVIDER*, *FOUNDRY_\**; gpt-oss-20b). Model reasoning output is discarded. Timeouts and transient HTTP errors (408/429/5xx, connection) are retried with backoff up to *FOUNDRY_MAX_RETRIES*; any other failure falls back to quoting the best excerpt. Keys never appear in logs, responses or the frontend. | assistant `llm/` (ADR-018) |
