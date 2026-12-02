# Non-negotiable rules (apply to every change)

1. Never hardcode secrets, passwords, keys or tokens. Config comes from environment (`.env`, never committed).
2. Never query another service's database. Use its API (service token) or its events.
3. Never trust the frontend for authorization, prices, amounts or payment status.
4. Customers see only their own records. A foreign record returns 404.
5. Health, KYC and financial details never go into events, logs or audit summaries.
6. Every state change that other services care about writes an outbox event in the same transaction.
7. Do not skip, deselect or weaken tests or checks. Do not claim a test passed unless you ran it.
8. Do not drop/reset databases, downgrade migrations, delete volumes or deploy to production without the user's explicit approval.
9. Premiums are illustrative; never present them as insurer-approved. Do not claim regulatory compliance.
10. Keep specs/, docs and tests in step with code in the same change.
