# Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `running scripts is disabled on this system` | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| `py -3.12` not found | Install Python 3.12 with the *py launcher* option, reopen the terminal |
| setup: `password authentication failed for user "postgres"` | Wrong superuser password. Re-run `.\.venv\Scripts\python scripts\devtool.py setup-db`, or set `$env:PGPASSWORD` first |
| Service log: `password authentication failed for user "policy_svc"` | `.env` and database disagree. Re-run `devtool.py setup-db` (it resets each role's password to the one in `var\local-secrets.json`) |
| `JWT private key not found` | Run `.\.venv\Scripts\python scripts\devtool.py init-env` |
| `DATABASE_URL is not configured` | The service's `.env` is missing. Run `devtool.py init-env` |
| All requests return 401 `AUTH_UNAVAILABLE` | auth-service is down; other services fetch its JWKS. Check `var\logs\auth-service.err.log` |
| 401 `INVALID_TOKEN` after regenerating keys | Restart all services (they cache the old public key) and sign in again |
| Logged out when using the other portal | Shouldn't happen (separate cookies `if_client_rt` and `if_admin_rt`). Clear cookies for localhost |
| `rabbitmqctl` "unable to connect" / cookie error | Copy `C:\Windows\System32\config\systemprofile\.erlang.cookie` to `%USERPROFILE%\.erlang.cookie` |
| Log line `Consumer ... disconnected (AMQPConnectionError ...)` | RabbitMQ not running, or the user/vhost is missing (DEVELOPMENT_GUIDE step 4). Services keep serving HTTP; events wait in the outboxes and are delivered once RabbitMQ is back |
| Paid but no policy appears | (1) RabbitMQ consumers are connected (UI → Queues → `policy.events`, consumers ≥ 1). (2) Look in `policy.events.dlq`; its `x-last-error` header explains the failure. (3) The policy is in **Pending activation** until KYC is verified |
| Smoke test step 10 WARN | Same as above: events aren't flowing |
| Port already in use | `Get-NetTCPConnection -LocalPort 8005 \| Select OwningProcess`, check what it is, then stop it, or run `.\scripts\stop-all.ps1` |
| `ModuleNotFoundError: policy_service` | Missing `--app-dir backend/policy-service`, or the wrong VS Code interpreter (select `.venv`) |
| Tests: `Refusing to reset non-test database` | `TEST_DATABASE_URL` must point at a `*_test` database; created by `devtool.py setup-db` |
| Upload rejected 415 `UNSUPPORTED_FILE_TYPE` | Only real PDF, PNG and JPEG files are accepted (checked by content, not file name) |
| 422 `QUOTE_MEMBER_MISMATCH` when applying | Dates of birth must give the same ages as the quote; re-quote with the correct ages |
| 422 `NOT_PAYABLE` | Application not approved, approval expired (15 days), or already paid |
| `npm ci` fails with path errors | Enable Windows long paths (DEVELOPMENT_GUIDE section 1) |
| Need to find one request across services | Copy `X-Correlation-ID` from the browser's network tab, then `Select-String -Path var\logs\*.log -Pattern <id>` |
