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

## Documents (BR-D)
| ID | Rule | Where |
|---|---|---|
| BR-D-01 | Only PDF, PNG, JPEG, detected by file signature (not extension), max 10 MB *(config)*. | document `upload` |
| BR-D-02 | Documents attached to an application, policy or claim must belong to the uploader. Downloads require ownership or `documents:read`; download links expire in 5 minutes. | document service |
| BR-D-03 | One policy schedule PDF per policy term, generated automatically on activation/renewal. | document `generate_policy_pdf` |

## Audit and notifications (BR-N)
| ID | Rule | Where |
|---|---|---|
| BR-N-01 | Every business event is stored in the append-only audit trail (DB trigger blocks UPDATE/DELETE/TRUNCATE); secrets and health details are stripped. | audit |
| BR-N-02 | A failing email/SMS provider never blocks in-app notifications; failures are logged with masked destinations. | notification |
