# ADR-017: Knowledge-base RAG over uploaded PDFs, with Azure AI Search and saved conversations

Status: Accepted (2026-12-02). Supersedes the "stateless: no database, no events" and "questions are never stored" parts of
ADR-015 for the new knowledge-base chat only; the help widget (`POST /api/v1/assistant/ask`) is unchanged.

## Context
Staff want to upload insurance documents (policy wordings, brochures, claim guides) and let customers and staff ask
questions answered from those documents, with page-level citations, through an "AI Assistant" page that keeps conversation
history. The help widget of ADR-015/016 answers only from bundled Markdown articles with BM25 and stores nothing, which
cannot support uploads, document-level access control or history. The team runs on Azure (ADR-016).

## Decision
- **Extend assistant-service** (:8011) instead of adding a service: it already owns retrieval, generation adapters, the
  gateway route and the widget. It now owns **`assistant_db`** (knowledge documents, their chunks, chat conversations and
  messages) and writes **outbox events** (`KnowledgeDocument*`) so audit-service records document changes (rule 6). Payloads
  carry metadata only; never document text, chat text or blob locations (rule 5).
- **Not document-service.** Knowledge documents are reference material owned by the assistant, not customer records; putting
  them in document-service would make the assistant read another service's data on every question.
- **"Policy ID" = plan code** (product), as decided by the user (BR-KB-02). Documents are generic; no per-customer documents
  enter the knowledge base, so the search index never holds personal data.
- **Adapters by configuration (ADR-012):**
  - file storage `KNOWLEDGE_STORAGE` = `local` (dev/tests) | `azure_blob` (private container; refused as `local` in prod);
  - search `SEARCH_BACKEND` = `local` (BM25 over chunks in assistant_db, no embeddings) | `azure_search` (Azure AI Search
    hybrid query: keyword + HNSW vector, RRF fusion);
  - embeddings: an Azure OpenAI **embedding deployment configured separately from the chat deployment**;
  - OCR `OCR_PROVIDER` = `none` (scanned PDFs FAIL clearly) | `azure_document_intelligence` (prebuilt-read).
- **One vector space per index.** Every search record stores `embeddingModel = "<deployment>:<dimensions>"`; queries filter
  on the current value, and start-up refuses an index whose vector size differs from `EMBEDDING_DIMENSIONS`. Changing the
  model means a new index name and a re-index of every document.
- **The database is the authority, the index a cache.** Search hits are re-checked against `knowledge_documents` (exists,
  not `DELETING`, chunk revision = `indexed_revision`, audience allowed) before the model sees them, and citation metadata
  comes from the row. Narrowing an audience or deleting a document therefore takes effect immediately.
- **Asynchronous ingestion** via a database work queue in assistant_db (`SELECT ... FOR UPDATE SKIP LOCKED`), not RabbitMQ:
  the producer and consumer are the same service, the row already carries the state machine, and the outbox stays reserved
  for facts other services care about. States `PENDING -> PROCESSING -> INDEXED | FAILED`, `DELETING`; retries with
  exponential backoff; stale `PROCESSING` rows are reclaimed; every (re)index is a new `revision`, so an old revision keeps
  answering until the new one is live and obsolete results are discarded.
- **Grounded generation.** The model gets only authorised excerpts in `<excerpt>` tags marked as untrusted data, with rules
  to answer only from them, cite `[S1]`-style labels, never invent limits/amounts, never decide claims or underwriting, and
  reply with a fixed abstention sentence otherwise. With no authorised excerpt the service abstains without calling the
  model. Without an LLM (or on LLM errors) it quotes the best excerpt verbatim with its citation.
- **Conversations are stored** (owner-only, 404 for anyone else including staff), deletable by the owner, purged after
  `CONVERSATION_RETENTION_DAYS` (default 90). Message text is never logged; logs keep sizes, counts and outcome only.

## Consequences
- assistant-service now needs PostgreSQL and RabbitMQ like the other services; `devtool.py setup-db`/`migrate`, Docker
  `postgres-init.sh` and the `migrate` container include `assistant_db`. Existing installations must create it once.
- Customers' questions (which may mention health details) are stored in assistant_db. This is a deliberate change from
  ADR-015 for the chat page, mitigated by owner-only access, deletion, retention and no logging. The help widget still
  stores nothing.
- Local/dev search is keyword-only; scores on very small corpora are low (BM25 IDF), so `LOCAL_SEARCH_MIN_SCORE` may need
  tuning there. Production retrieval quality depends on Azure AI Search and the embedding model.
- Per-user chat rate limits are per process; with several replicas the effective limit multiplies (the gateway per-IP limit
  still applies).
- The Azure AI Search, Blob, embedding and Document Intelligence adapters are unit-tested with fakes; live tests exist
  (`tests/test_azure_live.py`) but run only when Azure resources are configured.
