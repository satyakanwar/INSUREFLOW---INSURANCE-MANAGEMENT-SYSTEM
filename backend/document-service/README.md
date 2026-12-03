# document-service (port 8008)

Owns `document_db`. Customer uploads (KYC, medical, application, claim, other), staff verification, generated policy
schedule PDFs, and downloads through the authorised API or 5-minute signed links. Rules: BR-D-01..05 in
[specs/business-rules.md](../../specs/business-rules.md). These files are customer data: they are never indexed for the
AI assistant.

## Storage (ADR-012, ADR-018)
Adapters live in `insureflow_common.storage` (shared with assistant-service). Choose with `STORAGE_PROVIDER`
(`STORAGE_BACKEND` is the older name, `azure` = `azure_blob`):

| Setting | Default | Meaning |
|---|---|---|
| `STORAGE_PROVIDER` | `local` | `local` (folder `LOCAL_STORAGE_DIR`) or `azure_blob` |
| `AZURE_STORAGE_ACCOUNT_URL` | - | `https://<account>.blob.core.windows.net`; auth with Microsoft Entra ID / managed identity (production) |
| `AZURE_STORAGE_CONNECTION_STRING` | - | local testing only (a secret, `.env` only; refused when `APP_ENV=prod`) |
| `AZURE_STORAGE_CONTAINER_CUSTOMER` | `customer-documents` | KYC, MEDICAL, APPLICATION, OTHER |
| `AZURE_STORAGE_CONTAINER_CLAIMS` | `claim-documents` | CLAIM |
| `AZURE_STORAGE_CONTAINER_POLICIES` | `generated-policy-documents` | generated policy schedules |
| `AZURE_STORAGE_CONTAINER` | `documents` | container of files stored before per-category containers existed |
| `AZURE_STORAGE_CREATE_CONTAINERS` | `true` | create missing containers (private) at start-up when permitted |
| `STORAGE_TIMEOUT_SECONDS` / `STORAGE_MAX_RETRIES` | `30` / `3` | per call; retries with exponential backoff on transient errors |

- Containers are private; no public or SAS URLs are created. Each row stores its container (`storage_container`).
- Keys are random (`<customer>/<yyyy>/<mm>/<random>.<ext>`); blob metadata holds only the category.
- If the database write fails after the upload, the stored file is deleted. Storage outages return 503; a missing file 410.
- Duplicate uploads (same file, same customer, category and record, earlier copy pending/verified) return 409 `DUPLICATE_DOCUMENT`.

Switch to Azure locally: `az login`, give yourself *Storage Blob Data Contributor* on the account, then in
`backend\document-service\.env`: `STORAGE_PROVIDER=azure_blob` and `AZURE_STORAGE_ACCOUNT_URL=...`. Switch back with
`STORAGE_PROVIDER=local`. Existing local files are not copied automatically.

## Run and test
```powershell
.\.venv\Scripts\python scripts\devtool.py migrate --service document-service      # 0002 adds storage_container + index
uvicorn document_service.main:create_application --factory --app-dir backend/document-service --port 8008 --reload
.\.venv\Scripts\python -m pytest backend\document-service libs\insureflow-common\tests
```
