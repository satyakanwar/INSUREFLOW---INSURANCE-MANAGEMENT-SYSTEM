# Acceptance criteria and traceability

Each criterion is verified by an automated test (file :: test). "E2E" = tests/e2e/test_insurance_workflows.py, run through the API Gateway with
every service on its own PostgreSQL database and an in-memory broker. "Live" = scripts/smoke_test.py against running processes.

| # | Acceptance criterion (spec section 19) | Rules | Verified by |
|---|---|---|---|
| AC-01 | Customer can register and log in; roles cannot be self-assigned | BR-A-01/02 | auth tests::test_register_creates_customer_and_events, test_register_cannot_choose_role, test_login_returns_token_and_cookie; E2E test_01; Live 1 |
| AC-02 | Admin authentication and role-based access | BR-A-05/06 | auth tests::test_staff_management_permissions, test_staff_mfa_enrolment_and_login; gateway tests::test_staff_only_prefixes |
| AC-03 | Browse insurance plans (search, filter, compare) | - | product tests::test_seeded_catalogue_public_listing, test_compare_and_detail; E2E test_02 |
| AC-04 | Calculate a quotation from configurable rules | BR-Q-01..07 | quotation test_pricing (5 tests), test_quotes_api; E2E test_02 |
| AC-05 | Submit an insurance application | BR-U-01/02 | policy tests::test_member_details_must_match_quote, test_submit_requires_declarations; E2E test_03 |
| AC-06 | Upload KYC documents | BR-C-02, BR-D-01 | customer tests::test_kyc_requires_complete_profile_then_review; document tests::test_upload_verify_and_download; E2E test_03 |
| AC-07 | Admin/underwriter reviews an application (assign, request info) | BR-U-03 | policy tests::test_underwriting_permissions_and_info_loop; E2E test_04 |
| AC-08 | Approve or reject an application | BR-U-04/05 | policy tests::test_underwriting_permissions_and_info_loop; E2E test_04 |
| AC-09 | Customer completes a mock payment | BR-P-01..03 | payment tests::test_full_mock_payment_verified_server_side; E2E test_05; Live 7-8 |
| AC-10 | Payment verified server-side (forged signature rejected) | BR-P-03 | payment tests::test_full_mock_payment_verified_server_side, test_webhook_signature_and_dedup; Live 8 |
| AC-11 | Policy created and activated only when eligible | BR-P0-01/02 | policy tests::test_payment_creates_policy_blocked_until_kyc_then_activates, test_wrong_amount_triggers_creation_failed, test_cannot_pay_unapproved_application; E2E test_05 |
| AC-12 | Policy PDF generated and downloadable securely | BR-D-02/03 | document tests::test_policy_pdf_generated_once_from_event, test_customers_cannot_see_each_others_documents; E2E test_05 |
| AC-13 | Customer submits a claim | BR-CL-01..03 | claims tests::test_full_claim_lifecycle, test_ineligible_and_foreign_policy, test_duplicate_claim_rejected; E2E test_06 |
| AC-14 | Claims officer reviews the claim | BR-CL-04 | claims tests::test_only_assigned_officer_decides_and_high_value_needs_admin |
| AC-15 | Claim approved or rejected | BR-CL-02/04 | claims tests::test_full_claim_lifecycle, test_reject_requires_reason |
| AC-16 | Approved claim proceeds through settlement | BR-CL-05/06 | claims tests::test_full_claim_lifecycle; policy tests::test_claims_eligibility_and_claim_approval_reduces_cover; E2E test_06 |
| AC-17 | Customer renews a policy | BR-P0-04/05 | policy tests::test_renewal_reminder_and_renewal; quotation tests::test_renewal_quote_uses_age_at_next_term; E2E test_07 |
| AC-18 | Notifications are generated | BR-N-02 | notification tests (3); E2E tests 01, 04, 05, 06, 07 assert notifications |
| AC-19 | Audit logs are recorded | BR-N-01 | audit tests (3); E2E test_10 (16 event types present); migration trigger verified manually (see TEST_REPORT.md) |
| AC-20 | Unauthorized access is rejected | - | gateway tests::test_requires_valid_token, test_internal_and_service_token_routes_blocked; common test_security; E2E test_09 |
| AC-21 | Customers cannot access other customers' data | BR-D-02 | customer/quotation/policy/payment/claims/document isolation tests; E2E test_09; Live 9 |
| AC-22 | Customers cannot access admin functions | - | gateway test_staff_only_prefixes; auth test_customer_cannot_list_users; E2E test_09 |
| AC-23 | Duplicate payment requests do not create duplicate transactions | BR-P-02 | payment tests::test_idempotency_and_duplicate_protection; E2E pay() helper; Live 7 |
| AC-24 | Invalid documents are rejected | BR-D-01 | document tests::test_rejects_bad_files; Live 4 |
| AC-25 | RabbitMQ retries and dead-letter handling work | - | common tests::test_failed_message_goes_to_retry_then_dlq, test_poison_message_goes_straight_to_dlq (routing logic; live broker test pending - see TEST_REPORT.md) |
| AC-26 | Service failures are handled appropriately | - | gateway test_upstream_down_returns_503, test_dashboard_aggregates_for_staff_only; common test_outbox_relay_keeps_events_when_broker_is_down; Live run with broker down |
| AC-27 | Database migrations work | - | `devtool.py migrate` + `alembic check` (CI step); verified in TEST_REPORT.md |
| AC-28 | Duplicate events are processed once | - | common test_consumer_is_idempotent_and_rolls_back_on_error; customer/policy duplicate-delivery tests |
