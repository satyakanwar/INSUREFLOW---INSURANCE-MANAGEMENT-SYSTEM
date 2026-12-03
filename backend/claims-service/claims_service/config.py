from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import SettingsConfigDict

from insureflow_common.llm.settings import FoundryChatSettings
from insureflow_common.settings import ServiceSettings

SERVICE_DIR = Path(__file__).resolve().parents[1]


class Settings(ServiceSettings, FoundryChatSettings):
    model_config = SettingsConfigDict(env_file=SERVICE_DIR / ".env", env_file_encoding="utf-8", extra="ignore")
    service_name: str = "claims-service"
    policy_service_url: str = "http://localhost:8005"
    high_value_claim_limit: int = 500000
    # Document extraction needs more room than chat answers (reasoning models count reasoning tokens here too).
    foundry_max_output_tokens: int = 8000
    foundry_timeout_seconds: float = 120.0

    # ---- AI claim assessment (ADR-019). The AI proposes; only a claims officer decides. ----
    claim_ai_enabled: bool = True  # queue an assessment for every submitted claim and after new documents
    claim_ai_worker_enabled: bool = True  # run the background worker in this process (tests call run_once instead)
    claim_ai_auto_request_documents: bool = True  # ask the customer for missing/unreadable documents automatically
    claim_ai_poll_seconds: float = 5.0
    claim_ai_max_attempts: int = 3
    claim_ai_stale_minutes: int = 15
    claim_ai_max_document_mb: int = 20
    claim_ai_max_pages: int = 40
    claim_ai_max_chars_per_document: int = 15000
    document_service_url: str = "http://localhost:8008"
    product_service_url: str = "http://localhost:8003"
    # OCR for scanned PDFs and photos: none | azure_document_intelligence
    ocr_provider: str = "none"
    azure_document_intelligence_endpoint: str = ""
    azure_document_intelligence_key: SecretStr = SecretStr("")

    def assert_ai_config(self) -> None:
        problems = []
        if self.ocr_provider not in ("none", "", "azure_document_intelligence"):
            problems.append("OCR_PROVIDER must be none or azure_document_intelligence")
        if self.ocr_provider == "azure_document_intelligence" and not (
            self.azure_document_intelligence_endpoint and self.azure_document_intelligence_key.get_secret_value()
        ):
            problems.append("OCR_PROVIDER=azure_document_intelligence needs AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT and _KEY")
        if self.claim_ai_max_attempts < 1:
            problems.append("CLAIM_AI_MAX_ATTEMPTS must be at least 1")
        if problems:
            raise RuntimeError("Invalid AI claim assessment configuration: " + "; ".join(problems))
