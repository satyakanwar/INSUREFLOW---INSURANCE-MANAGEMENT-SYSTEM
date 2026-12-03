from pathlib import Path

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import SettingsConfigDict

from insureflow_common.settings import ServiceSettings

SERVICE_DIR = Path(__file__).resolve().parents[1]
KNOWLEDGE_DIR = Path(__file__).resolve().parent / "knowledge"
REPO_ROOT = SERVICE_DIR.parents[1]


class Settings(ServiceSettings):
    model_config = SettingsConfigDict(env_file=SERVICE_DIR / ".env", env_file_encoding="utf-8", extra="ignore", populate_by_name=True)
    service_name: str = "assistant-service"
    # The database holds knowledge-document metadata, chunks and chat conversations (ADR-017). Events go through the outbox.

    # --- Help widget (ADR-015/016): Markdown help articles + public plan catalogue, BM25, POST /ask ---
    knowledge_source: str = "local"  # local | azure_blob
    knowledge_dir: str = str(KNOWLEDGE_DIR)
    azure_storage_account_url: str = ""  # https://<account>.blob.core.windows.net (auth: DefaultAzureCredential)
    azure_storage_connection_string: SecretStr = SecretStr("")  # alternative to the account URL (local testing); a secret, .env only
    knowledge_container: str = "assistant-knowledge"
    knowledge_prefix: str = ""  # optional "folder" inside the container, e.g. "help/"
    product_url: str = "http://localhost:8003"
    # Signed-in customers' own records are read from these APIs with the customer's own token (BR-AS-06).
    policy_url: str = "http://localhost:8005"
    claims_url: str = "http://localhost:8007"
    payment_url: str = "http://localhost:8006"
    plan_refresh_seconds: float = 300.0  # also how often articles are re-read from Blob Storage
    retrieval_top_k: int = 4

    # --- Generation (shared by /ask and /chat). LLM_PROVIDER (ASSISTANT_PROVIDER is the older name). ---
    # auto = Microsoft Foundry if configured, else Azure OpenAI, else Claude, else extractive (quote the best passage).
    assistant_provider: str = Field(
        "auto", validation_alias=AliasChoices("LLM_PROVIDER", "ASSISTANT_PROVIDER", "assistant_provider", "llm_provider")
    )  # auto | microsoft_foundry | azure_openai | anthropic | extractive

    # --- Microsoft Foundry (ADR-018): generation model, e.g. OpenAI gpt-oss-20b. See llm/endpoint.py for endpoint kinds. ---
    foundry_endpoint: str = ""  # the deployment's Target URI, or the resource / endpoint base URL
    foundry_api_key: SecretStr = SecretStr("")  # empty = Microsoft Entra ID. A secret: backend/assistant-service/.env only
    foundry_model_deployment: str = "gpt-oss-20b"  # deployment name in Foundry
    foundry_api_version: str = ""  # required for azure_openai / model_inference endpoints; taken from the Target URI if present
    foundry_endpoint_type: str = "auto"  # auto | azure_openai | openai_v1 | model_inference | managed_online
    foundry_api_style: str = "auto"  # auto (from the Target URI, else chat_completions) | chat_completions | responses
    foundry_auth_type: str = "auto"  # auto | api_key | bearer | entra
    foundry_request_model: str = ""  # overrides the body's "model" field (e.g. "openai/gpt-oss-20b" on a managed endpoint)
    foundry_reasoning_effort: str = "low"  # low | medium | high | "" (don't send). gpt-oss is a reasoning model
    foundry_max_output_tokens: int = 2048  # includes reasoning tokens for reasoning models
    # Worst case (timeout x (retries + 1) + backoff) must stay below the gateway's ASSISTANT_TIMEOUT_SECONDS (90 s).
    foundry_timeout_seconds: float = 25.0
    foundry_max_retries: int = 2

    # --- Embeddings provider (separate deployment from the chat model; gpt-oss-20b has no embeddings) ---
    embedding_provider: str = "auto"  # auto | microsoft_foundry | azure_openai
    foundry_embedding_endpoint: str = ""  # empty = the base of FOUNDRY_ENDPOINT (same Foundry resource)
    foundry_embedding_api_key: SecretStr = SecretStr("")  # empty = FOUNDRY_API_KEY
    foundry_embedding_deployment: str = ""  # e.g. text-embedding-3-large
    foundry_embedding_api_version: str = ""  # empty = FOUNDRY_API_VERSION
    foundry_embedding_endpoint_type: str = "auto"
    foundry_embedding_auth_type: str = "auto"
    azure_openai_endpoint: str = ""  # https://<resource>.openai.azure.com
    azure_openai_api_key: str = ""  # empty = Microsoft Entra ID (DefaultAzureCredential, role "Cognitive Services OpenAI User")
    azure_openai_deployment: str = Field(
        "", validation_alias=AliasChoices("AZURE_OPENAI_CHAT_DEPLOYMENT", "AZURE_OPENAI_DEPLOYMENT", "azure_openai_deployment")
    )  # chat model deployment name, e.g. gpt-4o-mini
    azure_openai_api_version: str = "2024-10-21"
    anthropic_api_key: str = ""
    assistant_model: str = "claude-opus-5-5"
    assistant_effort: str = "low"
    assistant_max_tokens: int = 2048
    assistant_timeout_seconds: float = 30.0

    # --- Knowledge base (ADR-017): uploaded PDFs -> chunks -> embeddings -> search index ---
    # File storage: local folder (dev/tests) or a PRIVATE Azure Blob container. No public URLs are ever produced.
    knowledge_storage: str = "local"  # local | azure_blob
    knowledge_storage_dir: str = str(REPO_ROOT / "var" / "storage" / "knowledge")
    azure_storage_container: str = Field(
        "rag-knowledge-base",
        validation_alias=AliasChoices("AZURE_STORAGE_CONTAINER_RAG", "AZURE_STORAGE_CONTAINER", "azure_storage_container"),
    )  # private container for knowledge-base originals
    knowledge_max_upload_mb: int = 20
    knowledge_max_pages: int = 1000
    # Search: in-process BM25 over chunks in PostgreSQL (dev/tests, no embeddings) or Azure AI Search hybrid (vector + keyword).
    search_backend: str = "local"  # local | azure_search
    azure_search_endpoint: str = ""  # https://<service>.search.windows.net
    azure_search_admin_key: str = ""  # empty = Microsoft Entra ID (role "Search Index Data Contributor")
    azure_search_index_name: str = "insureflow-knowledge"
    azure_search_min_score: float = 0.01  # hybrid (RRF) scores are small: ~0.01-0.05
    local_search_min_score: float = 1.0  # BM25
    # Embeddings: ONE deployment for both indexing and queries. Its name and dimensions are stored on every chunk/document.
    azure_openai_embedding_deployment: str = ""  # e.g. text-embedding-3-small
    embedding_dimensions: int = 1536  # must equal the vector field size in the search index
    embedding_batch_size: int = 16
    # Chunking (characters). Chunks never cross a page boundary, so every citation has an exact page number.
    chunk_size_chars: int = 1200
    chunk_overlap_chars: int = 200
    # Retrieval for /chat
    chat_top_k: int = 5
    # Azure calls: timeout and retries with exponential backoff
    azure_timeout_seconds: float = 30.0
    azure_max_retries: int = 3
    # OCR extension point for scanned PDFs: none | azure_document_intelligence (see ocr.py)
    ocr_provider: str = "none"
    azure_document_intelligence_endpoint: str = ""
    azure_document_intelligence_key: str = ""
    # Background ingestion worker
    ingestion_enabled: bool = True
    ingestion_poll_seconds: float = 2.0
    ingestion_stale_minutes: int = 15  # PROCESSING/DELETING rows older than this are picked up again
    ingestion_max_attempts: int = 3
    # Chat
    chat_history_messages: int = 6
    chat_rate_limit_per_minute: int = 10  # per user, in this process (the gateway also limits per IP)
    conversation_retention_days: int = 90  # conversations untouched for longer are deleted by the worker

    @property
    def azure_openai_configured(self) -> bool:
        return bool(self.azure_openai_endpoint and self.azure_openai_deployment)

    @property
    def foundry_configured(self) -> bool:
        return bool(self.foundry_endpoint.strip() and (self.foundry_model_deployment.strip() or self.foundry_request_model.strip()))

    @property
    def foundry_embedding_endpoint_effective(self) -> str:
        return self.foundry_embedding_endpoint.strip() or self.foundry_endpoint.strip()

    def resolve_embedding_provider(self) -> str:
        """microsoft_foundry | azure_openai | none."""
        p = self.embedding_provider
        foundry = bool(self.foundry_embedding_deployment and self.foundry_embedding_endpoint_effective)
        legacy = bool(self.azure_openai_endpoint and self.azure_openai_embedding_deployment)
        if p == "microsoft_foundry":
            return p if foundry else "none"
        if p == "azure_openai":
            return p if legacy else "none"
        return "microsoft_foundry" if foundry else ("azure_openai" if legacy else "none")

    @property
    def embedding_deployment(self) -> str:
        provider = self.resolve_embedding_provider()
        return self.foundry_embedding_deployment if provider == "microsoft_foundry" else self.azure_openai_embedding_deployment

    @property
    def embedding_model_id(self) -> str:
        """Identifies the vector space: never mix vectors with a different id in one index (re-index instead)."""
        return f"{self.embedding_deployment}:{self.embedding_dimensions}"

    def resolve_provider(self) -> str:
        """The generator to use: the configured one when it has what it needs, otherwise extractive."""
        p = self.assistant_provider
        if p == "auto":
            if self.foundry_configured:
                return "microsoft_foundry"
            if self.azure_openai_configured:
                return "azure_openai"
            return "anthropic" if self.anthropic_api_key else "extractive"
        if p == "microsoft_foundry":
            return p if self.foundry_configured else "extractive"
        if p == "azure_openai":
            return p if self.azure_openai_configured else "extractive"
        if p == "anthropic":
            return p if self.anthropic_api_key else "extractive"
        return "extractive"

    def assert_llm_config(self) -> None:
        """Fail fast when Microsoft Foundry is explicitly selected but its settings are incomplete or inconsistent."""
        from .llm.endpoint import EndpointConfigError
        from .llm.factory import resolve_chat_endpoint, resolve_embedding_endpoint

        problems = []
        if self.assistant_provider not in ("auto", "microsoft_foundry", "azure_openai", "anthropic", "extractive"):
            problems.append(
                f"LLM_PROVIDER must be auto, microsoft_foundry, azure_openai, anthropic or extractive, not {self.assistant_provider!r}"
            )
        if self.embedding_provider not in ("auto", "microsoft_foundry", "azure_openai"):
            problems.append(f"EMBEDDING_PROVIDER must be auto, microsoft_foundry or azure_openai, not {self.embedding_provider!r}")
        if self.assistant_provider == "microsoft_foundry" or self.resolve_provider() == "microsoft_foundry":
            if not self.foundry_configured:
                problems.append("LLM_PROVIDER=microsoft_foundry needs FOUNDRY_ENDPOINT and FOUNDRY_MODEL_DEPLOYMENT")
            else:
                try:
                    resolve_chat_endpoint(self)
                except EndpointConfigError as exc:
                    problems.append(str(exc))
        if self.embedding_provider == "microsoft_foundry" or self.resolve_embedding_provider() == "microsoft_foundry":
            if not (self.foundry_embedding_deployment and self.foundry_embedding_endpoint_effective):
                problems.append("EMBEDDING_PROVIDER=microsoft_foundry needs FOUNDRY_EMBEDDING_DEPLOYMENT and an endpoint")
            else:
                try:
                    resolve_embedding_endpoint(self)
                except EndpointConfigError as exc:
                    problems.append(f"Embeddings: {exc}")
        if self.foundry_max_output_tokens < 64:
            problems.append("FOUNDRY_MAX_OUTPUT_TOKENS must be at least 64")
        if problems:
            raise RuntimeError("Invalid model configuration: " + "; ".join(problems))

    def assert_knowledge_config(self) -> None:
        """Fail fast on inconsistent knowledge-base settings (called at start-up)."""
        problems = []
        if self.search_backend not in ("local", "azure_search"):
            problems.append(f"SEARCH_BACKEND must be local or azure_search, not {self.search_backend!r}")
        if self.knowledge_storage not in ("local", "azure_blob"):
            problems.append(f"KNOWLEDGE_STORAGE must be local or azure_blob, not {self.knowledge_storage!r}")
        if self.search_backend == "azure_search":
            if not self.azure_search_endpoint:
                problems.append("AZURE_SEARCH_ENDPOINT is required for SEARCH_BACKEND=azure_search")
            if self.resolve_embedding_provider() == "none":
                problems.append(
                    "SEARCH_BACKEND=azure_search needs an embedding deployment: FOUNDRY_EMBEDDING_DEPLOYMENT (+ FOUNDRY_ENDPOINT or "
                    "FOUNDRY_EMBEDDING_ENDPOINT), or the older AZURE_OPENAI_ENDPOINT + AZURE_OPENAI_EMBEDDING_DEPLOYMENT"
                )
        if self.knowledge_storage == "azure_blob" and not (
            self.azure_storage_connection_string.get_secret_value() or self.azure_storage_account_url
        ):
            problems.append("AZURE_STORAGE_CONNECTION_STRING or AZURE_STORAGE_ACCOUNT_URL is required for KNOWLEDGE_STORAGE=azure_blob")
        if not 0 <= self.chunk_overlap_chars < self.chunk_size_chars:
            problems.append("CHUNK_OVERLAP_CHARS must be >= 0 and smaller than CHUNK_SIZE_CHARS")
        if self.embedding_dimensions <= 0:
            problems.append("EMBEDDING_DIMENSIONS must be positive")
        if self.app_env == "prod" and self.knowledge_storage == "local":
            problems.append("KNOWLEDGE_STORAGE=local is not allowed in prod; use azure_blob")
        if problems:
            raise RuntimeError("Invalid knowledge-base configuration: " + "; ".join(problems))
