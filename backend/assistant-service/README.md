# assistant-service (port 8011): the InsureFlow RAG service

Owns `assistant_db`. Two features (full guide: [RAG_IMPLEMENTATION.md](../../RAG_IMPLEMENTATION.md); decisions: ADR-015..018):

- **Knowledge-base assistant**: staff upload PDF / Word documents; a background worker extracts, chunks, embeds and indexes
  them; signed-in customers (Client Portal *AI Assistant*) and staff (Admin Portal *AI Knowledge Assistant*) ask questions
  and get answers grounded in those documents with document name, page and version citations.
- **Help widget** (`POST /api/v1/assistant/ask`): answers from bundled help articles and the public plan catalogue.

## Code map
| Module | What it does |
|---|---|
| `llm/` | Provider-neutral LLM layer (ADR-018): `ChatModel`, `Embedder`; Microsoft Foundry adapters (`foundry.py`), endpoint detection (`endpoint.py`), auth (`auth.py`), factory, `probe` CLI |
| `rag.py` | Chat use case: retrieve -> authorise (audience, allowed roles, live revision) -> prompt -> generate -> citations -> persist |
| `knowledge_docs.py` | Document management (upload, metadata, replace, re-index, re-index all, delete) and the ingestion worker (database work queue) |
| `pdf_extract.py`, `docx_extract.py`, `ocr.py`, `chunking.py` | Text extraction per page, optional OCR, chunking |
| `embeddings.py`, `search_index.py` | Embedder selection; search backends (`local` BM25 in PostgreSQL, `azure_search` hybrid) |
| `blobstore.py` | Original files: local folder or a private Azure Blob container (shared adapters in `insureflow_common.storage`) |
| `generator.py`, `service.py`, `retrieval.py`, `account.py` | Help widget |
| `kb_routes.py`, `routes.py` | REST API |

## Run locally (Windows, no Docker)
```powershell
.\.venv\Scripts\python scripts\devtool.py migrate --service assistant-service
.\.venv\Scripts\Activate.ps1
uvicorn assistant_service.main:create_application --factory --app-dir backend/assistant-service --port 8011 --reload
```
Without any Azure settings it works offline: local files, keyword search, and answers that quote the best excerpt.

## Configure Microsoft Foundry (gpt-oss-20b) - in `backend/assistant-service/.env` only
```
LLM_PROVIDER=microsoft_foundry
FOUNDRY_ENDPOINT=<Target URI of the gpt-oss-20b deployment, or its base URL>
FOUNDRY_API_KEY=<key, or leave empty for Microsoft Entra ID>
FOUNDRY_MODEL_DEPLOYMENT=gpt-oss-20b
FOUNDRY_API_VERSION=                     # only if the endpoint needs one and the Target URI has none
EMBEDDING_PROVIDER=microsoft_foundry
FOUNDRY_EMBEDDING_DEPLOYMENT=text-embedding-3-large
EMBEDDING_DIMENSIONS=3072                # must match the search index; new value = new index name + re-index
SEARCH_BACKEND=azure_search
AZURE_SEARCH_ENDPOINT=https://<service>.search.windows.net
AZURE_SEARCH_INDEX_NAME=insureflow-knowledge-te3l-3072
KNOWLEDGE_STORAGE=azure_blob
AZURE_STORAGE_ACCOUNT_URL=https://<account>.blob.core.windows.net
AZURE_STORAGE_CONTAINER_RAG=rag-knowledge-base
```
Check the endpoints (prints the URL without the key, endpoint type, API style, auth mode, then one tiny call each):
```powershell
cd backend\assistant-service
..\..\.venv\Scripts\python -m assistant_service.llm.probe
```
Supported endpoint shapes: Azure OpenAI-style deployment path, OpenAI v1 path, Azure AI model inference (`/models`), and
managed compute / serverless endpoints (`*.inference.ml.azure.com`, `*.models.ai.azure.com`). Overrides:
`FOUNDRY_ENDPOINT_TYPE`, `FOUNDRY_API_STYLE` (`chat_completions` | `responses`), `FOUNDRY_AUTH_TYPE`
(`api_key` | `bearer` | `entra`). All settings: `.env.example`.

After changing the embedding model: `python -m assistant_service.reindex_all` (or Admin Portal > AI Knowledge Base > Re-index all).

## Tests
```powershell
.\.venv\Scripts\python -m pytest backend\assistant-service      # offline: mocked Foundry HTTP, fake Azure clients
$env:RUN_AZURE_LIVE_TESTS = "1"; .\.venv\Scripts\python -m pytest backend\assistant-service\tests\test_azure_live.py -v   # real Azure
```
