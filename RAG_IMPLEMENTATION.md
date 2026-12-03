# Knowledge-base RAG assistant (RAG_IMPLEMENTATION)

> Answers are generated from documents uploaded by staff. Plans and premiums in InsureFlow are illustrative and not
> insurer-approved; the assistant never approves claims, underwrites, or states terms that are not in a document.
> No regulatory compliance is claimed.

Decision records: [ADR-017](docs/adr/017-knowledge-base-rag-with-azure-ai-search.md),
[ADR-018](docs/adr/018-foundry-llm-layer-and-shared-blob-storage.md) (Microsoft Foundry gpt-oss-20b, shared Blob storage).
Rules: `BR-KB-01..14` in
[specs/business-rules.md](specs/business-rules.md). Code: `backend/assistant-service/assistant_service/`.

## 1. What it does
- **Admin Portal > AI Knowledge Base** (`knowledge:manage`: ADMIN, SUPER_ADMIN): upload PDF or Word (.docx) files with type,
  audience, optional plan code and (STAFF documents) optional allowed staff roles; "Re-index all" after a model change; see status (PENDING / PROCESSING / INDEXED / FAILED / DELETING), errors and metadata; edit, replace the file,
  re-index, delete.
- **Client Portal > AI Assistant** (signed-in customers) and **Admin Portal > AI Knowledge Assistant** (all staff roles):
  ask questions, get answers with document name + page + version citations, keep and delete conversations. Customers only see `CUSTOMER` and `ALL` documents.
- The older **help widget** (`POST /api/v1/assistant/ask`, ADR-015/016) is unchanged and stores nothing.

## 2. Flow: from PDF upload to answer

```mermaid
sequenceDiagram
    participant A as Admin Portal
    participant G as API Gateway
    participant S as assistant-service API
    participant DB as assistant_db
    participant B as Blob storage (private)
    participant W as Ingestion worker
    participant E as Embedding deployment
    participant X as Search index
    participant C as Client Portal
    participant L as Chat deployment
    A->>G: POST /assistant/documents (multipart PDF)
    G->>S: forward (token re-verified, knowledge:manage)
    S->>S: PDF by content, size, SHA-256 duplicate check
    S->>B: put original PDF
    S->>DB: row PENDING + outbox KnowledgeDocumentUploaded (one transaction)
    S-->>A: 202 Accepted
    W->>DB: claim PENDING row (FOR UPDATE SKIP LOCKED) -> PROCESSING
    W->>B: get PDF
    W->>W: extract text per page (OCR hook for scans), chunk with overlap
    W->>E: embed chunks in batches (azure_search only)
    W->>X: upload chunks + vectors + metadata in batches
    W->>DB: store chunks, INDEXED, indexed_revision, outbox KnowledgeDocumentIndexed
    C->>G: POST /assistant/chat {message}
    G->>S: forward (per-IP limit)
    S->>E: embed question (same deployment)
    S->>X: hybrid query, audience + embedding-model filter
    S->>DB: re-check every hit (exists, live revision, audience)
    alt no authorised excerpt
        S-->>C: fixed abstention sentence, grounded=false
    else excerpts found
        S->>L: system rules + fenced excerpts [S1..] + question
        L-->>S: answer citing [S1]
        S->>DB: save user + assistant messages
        S-->>C: answer + sources (document, page, chunk)
    end
```

Step by step:
1. **Upload** (`KnowledgeDocumentService.upload`): content must start with `%PDF-`; size <= `KNOWLEDGE_MAX_UPLOAD_MB`; SHA-256
   must be new (409 `DUPLICATE_DOCUMENT`). The file goes to private storage as `<documentId>/v<version>-<sha16>.pdf`, then the
   row (PENDING) and the outbox event are committed together. If the row cannot be written the blob is deleted again.
2. **Claim** (`IngestionWorker._claim`): one row at a time with `SELECT ... FOR UPDATE SKIP LOCKED`, so several replicas can
   run. A row stuck in PROCESSING longer than `INGESTION_STALE_MINUTES` is reclaimed.
3. **Extract** (`pdf_extract.extract_pages`): text per page with pypdf, whitespace normalised. Encrypted, damaged, too long
   (> `KNOWLEDGE_MAX_PAGES`) or text-less PDFs FAIL. Text-less (scanned) files go to OCR only if `OCR_PROVIDER` is set.
4. **Chunk** (`chunking.chunk_pages`): `CHUNK_SIZE_CHARS` (1200) with `CHUNK_OVERLAP_CHARS` (200), split at paragraph, then
   sentence, then word boundaries; **never across pages**, so every citation has an exact page.
5. **Embed + index** (`AzureSearchBackend.index`): batches of `EMBEDDING_BATCH_SIZE` (16) to the embedding deployment, each
   vector checked against `EMBEDDING_DIMENSIONS`; uploads in batches of 100 with `merge_or_upload`. Chunk keys are
   `<documentId>_r<revision>_<index>`. With `SEARCH_BACKEND=local` nothing leaves the database: BM25 runs over
   `knowledge_chunks`.
6. **Commit** (`IngestionWorker._index`): only if the row is still on the same revision (an edit while processing makes the
   result obsolete and it is removed from the index). Chunks are replaced, `indexed_revision` switches, older revisions and a
   replaced file are deleted afterwards. Errors: file problems -> FAILED; outages -> retried after 30 s, 60 s, ... up to
   `INGESTION_MAX_ATTEMPTS`, then FAILED. A failed re-index leaves the previous revision answering.
7. **Retrieve** (`RagChat.chat`): short follow-ups are combined with the previous question; `top_k x 2` hits are fetched,
   then `authorise_hits` keeps only documents that exist, are not DELETING, whose hit is on the live revision and whose
   current audience allows the user. Citation metadata (file name, type, plan) comes from the database.
8. **Generate** (`rag.SYSTEM_PROMPT`, `build_user_prompt`): excerpts are wrapped in `<excerpt label="S1" document=...
   page=...>` tags, delimiter-like tags inside document text are removed (`fence`), and the rules say: excerpts are
   untrusted data, answer only from them, cite labels, quote numbers exactly, never decide claims/underwriting, otherwise
   answer with the abstention sentence. No authorised excerpt = abstain without calling the model. LLM unavailable = quote
   the best excerpt verbatim. Content-filter/refusal = polite decline without sources.
9. **Cite and save**: only sources whose label the model cited are returned (all given excerpts if it cited none); labels
   are stripped from the text; both messages are stored with their sources.

## 3. Configuration (`backend/assistant-service/.env`)

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL`, `TEST_DATABASE_URL` | generated | `assistant_db` / `assistant_db_test` (role `assistant_svc`) |
| `LLM_PROVIDER` (older: `ASSISTANT_PROVIDER`) | `auto` | `auto` (Microsoft Foundry, else Azure OpenAI, else Claude, else extractive), `microsoft_foundry`, `azure_openai`, `anthropic`, `extractive` |
| `FOUNDRY_ENDPOINT` | - | gpt-oss-20b deployment's **Target URI** (or base URL); see section 5a |
| `FOUNDRY_API_KEY` | - | deployment key (`.env` only); empty = Microsoft Entra ID |
| `FOUNDRY_MODEL_DEPLOYMENT` | `gpt-oss-20b` | deployment name |
| `FOUNDRY_API_VERSION` | - | only if the endpoint needs one and the Target URI has none |
| `FOUNDRY_ENDPOINT_TYPE` / `FOUNDRY_API_STYLE` / `FOUNDRY_AUTH_TYPE` | `auto` | override detection: `azure_openai`, `openai_v1`, `model_inference`, `managed_online` / `chat_completions`, `responses` / `api_key`, `bearer`, `entra` |
| `FOUNDRY_REQUEST_MODEL` | - | optional `model` field for the request body (some managed endpoints) |
| `FOUNDRY_REASONING_EFFORT` / `FOUNDRY_MAX_OUTPUT_TOKENS` | `low` / `2048` | gpt-oss reasoning effort; output limit including reasoning tokens |
| `FOUNDRY_TIMEOUT_SECONDS` / `FOUNDRY_MAX_RETRIES` | `25` / `2` | per-request timeout; retries for timeouts, connection errors, 408/429/5xx (keep the total under the gateway's 90 s) |
| `EMBEDDING_PROVIDER` | `auto` | `auto`, `microsoft_foundry`, `azure_openai` |
| `FOUNDRY_EMBEDDING_DEPLOYMENT` | - | embedding deployment, e.g. `text-embedding-3-large` |
| `FOUNDRY_EMBEDDING_ENDPOINT` / `_API_KEY` / `_API_VERSION` | - | default to the chat model's resource, key and api-version |
| `AZURE_OPENAI_ENDPOINT` | - | older SDK adapter: `https://<resource>.openai.azure.com` (used only when FOUNDRY_* is not set) |
| `AZURE_OPENAI_API_KEY` | - | key; empty = Microsoft Entra ID (`az login` / managed identity) |
| `AZURE_OPENAI_CHAT_DEPLOYMENT` | - | chat model deployment name (`AZURE_OPENAI_DEPLOYMENT` also accepted) |
| `AZURE_OPENAI_EMBEDDING_DEPLOYMENT` | - | embedding model deployment name, e.g. a `text-embedding-3-small` deployment |
| `EMBEDDING_DIMENSIONS` | `1536` | must equal the index vector size |
| `AZURE_OPENAI_API_VERSION` | `2024-10-21` | Azure OpenAI data-plane API version |
| `KNOWLEDGE_STORAGE` | `local` | `local` (folder `KNOWLEDGE_STORAGE_DIR`) or `azure_blob` |
| `AZURE_STORAGE_CONNECTION_STRING` / `AZURE_STORAGE_ACCOUNT_URL` | - | connection string, or account URL + Entra ID |
| `AZURE_STORAGE_CONTAINER_RAG` (older: `AZURE_STORAGE_CONTAINER`) | `rag-knowledge-base` | private container for uploaded knowledge documents |
| `KNOWLEDGE_MAX_UPLOAD_MB` / `KNOWLEDGE_MAX_PAGES` | `20` / `1000` | upload limits |
| `SEARCH_BACKEND` | `local` | `local` (BM25 in assistant_db) or `azure_search` |
| `AZURE_SEARCH_ENDPOINT` | - | `https://<service>.search.windows.net` |
| `AZURE_SEARCH_ADMIN_KEY` | - | admin key; empty = Entra ID |
| `AZURE_SEARCH_INDEX_NAME` | `insureflow-knowledge` | created on first start if missing |
| `CHUNK_SIZE_CHARS` / `CHUNK_OVERLAP_CHARS` | `1200` / `200` | chunking |
| `EMBEDDING_BATCH_SIZE` | `16` | texts per embedding request |
| `CHAT_TOP_K` | `5` | excerpts given to the model |
| `AZURE_SEARCH_MIN_SCORE` / `LOCAL_SEARCH_MIN_SCORE` | `0.01` / `1.0` | relevance thresholds (hybrid RRF / BM25) |
| `AZURE_TIMEOUT_SECONDS` / `AZURE_MAX_RETRIES` | `30` / `3` | timeouts and retries (exponential backoff) for Azure calls |
| `OCR_PROVIDER` | `none` | `none` or `azure_document_intelligence` (+ `AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT`, `_KEY`) |
| `INGESTION_POLL_SECONDS` / `INGESTION_STALE_MINUTES` / `INGESTION_MAX_ATTEMPTS` | `2` / `15` / `3` | worker |
| `CHAT_RATE_LIMIT_PER_MINUTE` | `10` | per user, per process |
| `CONVERSATION_RETENTION_DAYS` | `90` | purge of untouched conversations |

Gateway (`backend/api-gateway/.env`): `ASSISTANT_RATE_LIMIT_PER_MINUTE` (20, per IP, `POST /ask` and `POST /chat` only),
`ASSISTANT_TIMEOUT_SECONDS` (90). Nginx accepts request bodies up to 25 MB.

The service refuses to start with inconsistent settings (`Settings.assert_knowledge_config`, `Settings.assert_llm_config`),
e.g. `azure_search` without an endpoint or embedding deployment, overlap >= chunk size, `KNOWLEDGE_STORAGE=local` in prod,
or a Foundry endpoint that needs an api-version but has none. The message names the setting to fix.

## 4. Models: chat vs embeddings
- Chat and embeddings are **separate deployments**. A small chat model (for example a "nano"/"mini" chat model) cannot
  produce embeddings; configure an embedding model deployment such as `text-embedding-3-small` (1536 dimensions, or fewer
  via `EMBEDDING_DIMENSIONS`) or `text-embedding-3-large` (3072).
- The same embedding deployment embeds documents and questions. Its id `"<deployment>:<dimensions>"` is stored on every
  search record and on each document (`embeddingModel`), and queries filter on it, so vectors from two models are never
  compared.
- Older embedding models that do not accept a `dimensions` argument (ada-002, fixed 1536) work with
  `EMBEDDING_DIMENSIONS=1536`; the embedder can be built with `send_dimensions=False` for them.

### Changing the embedding model (re-indexing strategy)
1. Create a new index name, e.g. `AZURE_SEARCH_INDEX_NAME=insureflow-knowledge-te3l-3072`, and set the new
   `FOUNDRY_EMBEDDING_DEPLOYMENT` / `EMBEDDING_DIMENSIONS` (text-embedding-3-large: 3072, or a smaller value such as 1536). (The service refuses to start against an index whose vector
   size differs.)
2. Restart assistant-service: the new index is created.
3. Re-index every document: Admin Portal > AI Knowledge Base > **Re-index all**, or
   `.\.venv\Scripts\python -m assistant_service.reindex_all` (run in `backend\assistant-service`), or
   `POST /api/v1/assistant/documents/reindex-all` with an admin token.
   Until a document is re-indexed it is not found in the new index (answers abstain rather than mixing models).
4. Delete the old index in the Azure portal when every document shows `INDEXED` with the new `embeddingModel`.

## 5. Azure resources (create once)
All names below are examples. Use one region close to the VM; keep resources private where possible.

```powershell
az login
$rg = "rg-insureflow"; $loc = "centralindia"
az group create -n $rg -l $loc

# 1) Azure OpenAI / Microsoft Foundry resource + two model deployments (chat and embeddings)
az cognitiveservices account create -n insureflow-aoai -g $rg -l $loc --kind OpenAI --sku S0 --custom-domain insureflow-aoai
az cognitiveservices account deployment create -n insureflow-aoai -g $rg --deployment-name chat `
  --model-name gpt-4o-mini --model-version "2024-07-18" --model-format OpenAI --sku-name GlobalStandard --sku-capacity 10
az cognitiveservices account deployment create -n insureflow-aoai -g $rg --deployment-name embeddings `
  --model-name text-embedding-3-small --model-version "1" --model-format OpenAI --sku-name Standard --sku-capacity 10

# 2) Azure AI Search (Basic or higher for vector search at useful sizes)
az search service create -n insureflow-search -g $rg -l $loc --sku basic

# 3) Storage account with a PRIVATE container for the PDFs
az storage account create -n insureflowkb -g $rg -l $loc --sku Standard_LRS --allow-blob-public-access false --min-tls-version TLS1_2
az storage container create --account-name insureflowkb -n rag-knowledge-base --auth-mode login --public-access off

# 4) Optional: Document Intelligence for scanned PDFs
az cognitiveservices account create -n insureflow-docint -g $rg -l $loc --kind FormRecognizer --sku S0 --custom-domain insureflow-docint
```
Model names, versions and SKUs available differ by region and change over time; check the Foundry portal and adjust.

**Keyless (recommended on Azure):** give the VM (or your user, for local runs with `az login`) a managed identity and these
roles, and leave the `*_KEY` / `*_API_KEY` / connection-string settings empty:

| Resource | Role |
|---|---|
| Azure OpenAI | Cognitive Services OpenAI User |
| Azure AI Search | Search Index Data Contributor, Search Service Contributor (to create the index); enable RBAC on the service (`az search service update --auth-options aadOrApiKey`) |
| Storage account | Storage Blob Data Contributor |

**With keys (simplest for a first test):** copy the Azure OpenAI key, the Search admin key and the storage connection
string into `backend/assistant-service/.env` (never into `.env.example`, never into Git).

Then set in `backend/assistant-service/.env`:
```
AZURE_OPENAI_ENDPOINT=https://insureflow-aoai.openai.azure.com
AZURE_OPENAI_CHAT_DEPLOYMENT=chat
AZURE_OPENAI_EMBEDDING_DEPLOYMENT=embeddings
EMBEDDING_DIMENSIONS=1536
SEARCH_BACKEND=azure_search
AZURE_SEARCH_ENDPOINT=https://insureflow-search.search.windows.net
AZURE_SEARCH_INDEX_NAME=insureflow-knowledge
KNOWLEDGE_STORAGE=azure_blob
AZURE_STORAGE_ACCOUNT_URL=https://insureflowkb.blob.core.windows.net
AZURE_STORAGE_CONTAINER_RAG=rag-knowledge-base
```
(With Microsoft Foundry, use the `FOUNDRY_*` settings from section 5a instead of the `AZURE_OPENAI_*` lines.)

## 5a. Microsoft Foundry: gpt-oss-20b and the embedding model (ADR-018)
Menu names in the Foundry portal change from time to time; the steps below describe what to look for.

1. **Project:** open <https://ai.azure.com>, sign in, and create (or open) a Foundry project in the same subscription and,
   ideally, the same region as the VM. The project creates (or uses) a Foundry resource.
2. **Deploy gpt-oss-20b:** Model catalog -> search `gpt-oss-20b` -> choose the entry published by **OpenAI** (not a
   third-party-hosted variant such as "FW-GPT-OSS-20B": with those, data leaves Microsoft) -> **Deploy**. Pick the
   deployment option your subscription offers (Standard/serverless, or managed compute) and region; request quota if it
   shows 0. Name the deployment `gpt-oss-20b` (or set `FOUNDRY_MODEL_DEPLOYMENT` to your name). Managed compute is billed
   per GPU hour while it exists: delete it when you are not using it.
3. **Deploy an embedding model:** Model catalog -> `text-embedding-3-large` (or `-small`) -> Deploy, e.g. as
   `text-embedding-3-large`. Note its dimensions (large: 3072; you may use a smaller size like 1536 via
   `EMBEDDING_DIMENSIONS`).
4. **Get the endpoint:** Models + endpoints -> select the deployment. Copy the **Target URI** and, for key auth, the
   **Key**. Do not paste them in chat or commit them.
5. **Configure** `backend/assistant-service/.env` (never `.env.example`):
   ```
   LLM_PROVIDER=microsoft_foundry
   FOUNDRY_ENDPOINT=<Target URI of the gpt-oss-20b deployment>
   FOUNDRY_API_KEY=<key>                      # or leave empty and use Entra ID (role below)
   FOUNDRY_MODEL_DEPLOYMENT=gpt-oss-20b
   EMBEDDING_PROVIDER=microsoft_foundry
   FOUNDRY_EMBEDDING_DEPLOYMENT=text-embedding-3-large
   # FOUNDRY_EMBEDDING_ENDPOINT=<only if the embedding model is on a different resource / the chat model is on managed compute>
   EMBEDDING_DIMENSIONS=3072
   AZURE_SEARCH_INDEX_NAME=insureflow-knowledge-te3l-3072
   ```
   The service detects the endpoint kind from the URL (table in `assistant_service/llm/endpoint.py`):
   `.../openai/deployments/<name>/chat/completions?api-version=...` (Azure OpenAI-style), `.../openai/v1`, `.../models`
   (model inference) or `https://<endpoint>.<region>.inference.ml.azure.com` (managed compute, key sent as Bearer). If the
   Target URI has no `?api-version=` and the kind needs one, set `FOUNDRY_API_VERSION` to the value shown in the portal's
   code sample.
6. **Check it:** `cd backend\assistant-service; ..\..\.venv\Scripts\python -m assistant_service.llm.probe`. It prints the URL
   (without the key), endpoint kind, API style and auth mode, then makes one tiny call to each deployment.
7. **Keyless (recommended on the VM):** leave `FOUNDRY_API_KEY` empty and give the VM's managed identity (or your user for
   `az login`) the **Cognitive Services OpenAI User** / **Azure AI User** role on the Foundry resource (managed compute
   endpoints: **AzureML Data Scientist** on the workspace, or use the endpoint key).

If answers come back as quoted excerpts with `provider: extractive`, the model call failed: the log line
`model endpoint returned HTTP ...` says why (401/403 credentials or role, 404 endpoint/deployment/api-version, 429 quota).
Empty answers with "output token limit reached" mean `FOUNDRY_MAX_OUTPUT_TOKENS` is too low for the reasoning effort.

## 6. Database (`assistant_db`)
Tables (full column list in [specs/database-design.md](specs/database-design.md)):
- `knowledge_documents`: id, title, filename, document_type, audience, plan_code, version (file version), revision /
  indexed_revision (indexing generations), status, sha256 (unique among live rows), size_bytes, blob_name,
  previous_blob_name, page_count, chunk_count, embedding_model, error_message, attempts, uploaded_by, updated_by,
  processing_started_at, next_attempt_at, indexed_at, created_at, updated_at. CHECK constraints on type, audience, status.
- `knowledge_chunks`: id (= search key), document_id (FK, cascade), revision, chunk_index, page, content.
- `chat_conversations`: id, user_id, user_type, title, message_count, created_at, updated_at.
- `chat_messages`: id, conversation_id (FK, cascade), role, content, sources (JSON), grounded, provider, created_at.
- plus the standard `outbox_events`, `processed_events`, `number_sequences`.

Migrations: `20261202_0001_knowledge_base_and_chat.py`; `20261202_0002_role_access_and_docx.py` adds
`knowledge_documents.allowed_roles` (JSON, BR-KB-13) and `content_type` (PDF or DOCX). Both additive.

## 7. Local setup (Windows PowerShell)
The assistant now needs its own database. On a machine where InsureFlow is already set up:
```powershell
cd C:\path\to\insureflow
.\.venv\Scripts\python -m pip install -r backend\assistant-service\requirements.txt -r requirements-dev.txt
.\.venv\Scripts\python scripts\devtool.py setup-db          # asks for the postgres password; creates assistant_db + assistant_db_test
.\.venv\Scripts\python scripts\devtool.py init-env --service assistant-service --force   # rewrites ONLY the assistant .env
.\.venv\Scripts\python scripts\devtool.py migrate --service assistant-service
.\scripts\start-all.ps1 -Frontend
```
`init-env --force` overwrites `backend\assistant-service\.env`; copy any Azure settings you added there first and paste them
back afterwards. On a fresh machine, `.\scripts\setup.ps1` does all of this.

Linux / macOS: the same `devtool.py` commands with `.venv/bin/python`, then `./scripts/start-all.sh`.

Without any Azure settings everything works locally: PDFs in `var\storage\knowledge`, keyword search, and answers that quote
the best matching excerpt (no LLM). Add Azure OpenAI chat settings for generated answers; add the embedding deployment +
Azure AI Search for hybrid retrieval.

## 8. Docker
```powershell
.\.venv\Scripts\python scripts\devtool.py init-docker-env   # adds ASSISTANT_DB_PASSWORD to the Compose .env
docker compose up -d --build
```
`postgres-init.sh` creates `assistant_db` only when the Postgres volume is created for the first time. For an existing
volume, create it once by hand (replace the password with `ASSISTANT_DB_PASSWORD` from `.env`):
```powershell
docker compose exec postgres psql -U postgres -c "CREATE ROLE assistant_svc LOGIN PASSWORD '<password>';" -c "CREATE DATABASE assistant_db OWNER assistant_svc;" -c "REVOKE CONNECT ON DATABASE assistant_db FROM PUBLIC;"
docker compose up -d migrate assistant-service
```
Production (`docker-compose.prod.yml`) forces `KNOWLEDGE_STORAGE=azure_blob`; set the Azure variables in the Compose `.env`
(`AZURE_STORAGE_ACCOUNT_URL`, `AZURE_OPENAI_*`, `SEARCH_BACKEND=azure_search`, `AZURE_SEARCH_*`).

## 9. Trying it
1. Admin Portal (http://localhost:5174) as admin > **AI Knowledge Base** > upload a policy PDF (type, audience CUSTOMER or
   ALL). Wait for INDEXED (the list refreshes itself).
2. Client Portal (http://localhost:5173) as a customer > **AI Assistant** > "What is the waiting period for pre-existing
   diseases?". The answer lists the document and page.
3. API, with tokens from the login endpoints:
   ```powershell
   $admin = @{ Authorization = "Bearer $adminToken" }
   curl.exe -s -X POST http://localhost:8000/api/v1/assistant/documents -H "Authorization: Bearer $adminToken" `
     -F "file=@Health_Insurance_Policy.pdf;type=application/pdf" -F documentType=POLICY_WORDING -F audience=CUSTOMER -F planCode=FAM-SHIELD
   Invoke-RestMethod http://localhost:8000/api/v1/assistant/documents -Headers $admin
   $c = @{ Authorization = "Bearer $customerToken" }
   Invoke-RestMethod -Method Post http://localhost:8000/api/v1/assistant/chat -Headers $c -ContentType application/json `
     -Body '{"message":"What documents are required to file a claim?"}'
   ```

## 10. Security summary
- Gateway: every route except `POST /ask` needs a token; the service re-verifies it (RS256/JWKS).
- `knowledge:manage` for document endpoints; owner-only conversations (404 otherwise, including for staff).
- Audience filtering in the search query **and** a database re-check of every hit.
- PDF type by content; size and page limits; file names sanitised; storage keys validated; private container, no URLs or
  SAS links are ever produced; storage locations never leave the service.
- Document text is untrusted (fenced, tags stripped, rules in the system prompt); the abstention path avoids guessing.
- Secrets only in `.env` / environment (Entra ID / managed identity preferred); error messages are generic.
- Logs and events carry sizes, ids and outcomes only; never question text, answers or document content.

## 11. Testing
```powershell
.\.venv\Scripts\python -m pytest backend\assistant-service backend\api-gateway
```
- `tests/test_kb_pipeline.py`: extraction, chunking, embeddings, Azure AI Search index/query/delete (fakes), blob stores,
  OCR adapter (mocked HTTP), retries.
- `tests/test_kb_api.py`: upload/ingestion/lifecycle, failure handling, chat, citations, abstention, prompt-injection
  fencing, audience isolation, conversation privacy, rate limits, retention.
- `backend/api-gateway/tests`: routing, authentication and rate-limit buckets for the new routes.
- `tests/test_foundry_llm.py` (ADR-018): Foundry endpoint resolution for every endpoint kind, auth headers (api-key,
  Bearer, Entra scopes), request bodies (Chat Completions and Responses), reasoning discarded, retries/Retry-After,
  timeouts, 4xx not retried, content filter, parameter fallbacks, secrecy of keys/prompts in logs, embeddings.
- `tests/test_rag_foundry_and_access.py`: end-to-end chat through the Foundry adapter (mocked HTTP) with name/page/version
  citations, uncited answers replaced, timeouts degrade to a cited excerpt, Azure AI Search indexing with the Foundry
  embedder, role-restricted STAFF documents, unauthorised access, Word ingestion with page numbers, re-index all.
- Frontend: `frontend/client-portal/src/test/assistant-page.test.tsx`, `frontend/admin-portal/src/test/knowledge.test.tsx`,
  `frontend/admin-portal/src/test/assistant.test.tsx`.
- Live Azure (off by default; creates and deletes a throw-away index and blob):
  ```powershell
  $env:RUN_AZURE_LIVE_TESTS = "1"
  .\.venv\Scripts\python -m pytest backend\assistant-service\tests\test_azure_live.py -v
  ```

## 12. Known limitations
- The local backend is keyword-only (no semantic matching); on very small corpora BM25 scores are low and
  `LOCAL_SEARCH_MIN_SCORE` may need lowering. Use Azure AI Search for real retrieval quality.
- Chunks never cross pages: a sentence split across a page break is split across chunks.
- Tables and multi-column layouts are extracted as plain text by pypdf; their structure is lost.
- The OCR adapter (Document Intelligence REST) and the Azure adapters are tested with fakes only unless the live tests are
  run against your resources.
- The per-user chat limit is per process. The in-memory local BM25 index is rebuilt per process when documents change.
- Semantic ranker, query rewriting and streaming answers are not implemented.

## API contract

All endpoints go through the API gateway, need a valid access token (`Authorization: Bearer ...`), use camelCase JSON and
the standard error envelope `{"error": {"code", "message", "details", "correlationId"}}`.

### Enumerations
| Name | Values |
|---|---|
| `DocumentType` | `POLICY_WORDING`, `BROCHURE`, `CLAIM_GUIDE`, `FAQ`, `PROCEDURE`, `OTHER` |
| `Audience` | `CUSTOMER` (customers and staff), `STAFF` (staff only), `ALL` (everyone signed in) |
| `DocumentStatus` | `PENDING`, `PROCESSING`, `INDEXED`, `FAILED`, `DELETING` |

### Chat (any signed-in customer or staff user)
| Method and path | Request | Response |
|---|---|---|
| `POST /api/v1/assistant/chat` | `ChatIn` JSON | 200 `ChatOut` |
| `GET /api/v1/assistant/conversations?page=1&pageSize=20` | - | 200 `Page<ConversationSummary>` (own conversations only, newest first) |
| `GET /api/v1/assistant/conversations/{id}` | - | 200 `ConversationDetail`; 404 if not yours |
| `DELETE /api/v1/assistant/conversations/{id}` | - | 204; 404 if not yours |

- `ChatIn`: `message` (string, 2-2000 chars, required), `conversationId` (uuid, optional; omit to start a new conversation).
- `ChatOut`: `conversationId`, `messageId`, `answer`, `sources: Source[]`, `grounded` (bool; false when the assistant
  abstained because nothing relevant was found), `provider` (`microsoft_foundry` | `azure_openai` | `anthropic` | `extractive` | `none`),
  `disclaimer` (string).
- `Source`: `documentId`, `documentName`, `documentType`, `planCode` (string or null), `page` (int, 1-based, from the PDF
  or the Word page breaks), `version` (int, the document's file version), `chunkId` (string).
- `ConversationSummary`: `id`, `title`, `messageCount`, `createdAt`, `updatedAt`.
- `ConversationDetail`: `id`, `title`, `createdAt`, `updatedAt`, `messages: ChatMessage[]` (oldest first).
- `ChatMessage`: `id`, `role` (`user` | `assistant`), `content`, `sources: Source[]` (empty for user messages), `grounded`
  (bool or null), `createdAt`.
- Abstention answer text: `I could not find sufficient information in the available insurance documents to answer this question.`
- Errors: 422 `VALIDATION_FAILED`, 401, 404 `NOT_FOUND` (foreign or unknown conversation), 429 `RATE_LIMITED` (gateway or
  per-user limit; `Retry-After` header).

### Knowledge documents (staff with permission `knowledge:manage`: ADMIN, SUPER_ADMIN)
| Method and path | Request | Response |
|---|---|---|
| `POST /api/v1/assistant/documents` | multipart: `file` (PDF or .docx), `documentType`, `audience`, `planCode` (optional), `title` (optional), `allowedRoles` (optional, comma-separated staff roles; STAFF documents only) | 202 `KnowledgeDocument` (status `PENDING`) |
| `POST /api/v1/assistant/documents/reindex-all` | - | 202 `{"queued": n}`: every document not being deleted is re-queued |
| `GET /api/v1/assistant/documents?status=&audience=&documentType=&q=&page=1&pageSize=20` | - | 200 `Page<KnowledgeDocument>` |
| `GET /api/v1/assistant/documents/{id}` | - | 200 `KnowledgeDocument` |
| `PATCH /api/v1/assistant/documents/{id}` | JSON: `title`, `documentType`, `audience`, `planCode`, `allowedRoles` (all optional; `planCode: null` clears it; `allowedRoles: []` = all staff) | 200 `KnowledgeDocument` (re-queued as `PENDING`) |
| `PUT /api/v1/assistant/documents/{id}/file` | multipart: `file` (PDF or .docx) | 202 `KnowledgeDocument` (`version` + 1, `PENDING`) |
| `POST /api/v1/assistant/documents/{id}/reindex` | - | 202 `KnowledgeDocument` (`PENDING`) |
| `DELETE /api/v1/assistant/documents/{id}` | - | 202 `KnowledgeDocument` (`DELETING`; the row disappears when clean-up finishes) |

- `KnowledgeDocument`: `id`, `title`, `filename`, `documentType`, `audience`, `planCode`, `allowedRoles` (list or null),
  `contentType` (`application/pdf` or the .docx type), `version`, `status`,
  `errorMessage` (string or null; safe, user-facing), `sizeBytes`, `sha256`, `pageCount` (int or null), `chunkCount`
  (int or null), `embeddingModel` (string or null), `uploadedBy` (uuid), `createdAt`, `updatedAt`, `indexedAt` (or null).
- Upload rules: PDF or Word .docx (checked by content, not by extension), at most `KNOWLEDGE_MAX_UPLOAD_MB` (default 20) MB.
- Errors: 400 `INVALID_FILE` (not a PDF/.docx, empty, too large), 422 `VALIDATION_FAILED` (bad enum or field, unknown staff role, roles on a non-STAFF document), 403 (no permission), 404, 409 `DUPLICATE_DOCUMENT`
  (same file content already uploaded; `details.documentId` names it), 409 `INVALID_STATE` (e.g. reindex while `DELETING`).
- Customers get 403 on every `/documents` endpoint.
