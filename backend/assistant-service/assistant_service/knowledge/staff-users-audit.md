# Staff guide: users, roles, audit and reports
audience: staff
url: /users

## Creating staff accounts
Only SUPER_ADMIN can create staff accounts, from Users. Staff roles are UNDERWRITER, CLAIMS_OFFICER, ADMIN and SUPER_ADMIN. Public registration always creates a customer; roles cannot be chosen there.

## Changing roles and deactivating users
SUPER_ADMIN can change roles and activate or deactivate users. You cannot remove your own SUPER_ADMIN role or deactivate yourself. Deactivating a user signs them out everywhere immediately.

## Multi-factor authentication
Staff must use TOTP multi-factor authentication in production. Set it up from your Account page with an authenticator app.

## Locked accounts and passwords
Five failed sign-ins lock an account for 15 minutes. Password reset links expire after 1 hour.

## Audit trail
Open Audit (audit:read) to search the append-only audit trail by user, date, action or record, and export CSV. Records cannot be edited or deleted. Health, KYC and financial details are never written to audit summaries.

## Dashboard and reports
The dashboard and Reports (reports:read) summarise applications, policies, payments, claims and revenue, with CSV export.
