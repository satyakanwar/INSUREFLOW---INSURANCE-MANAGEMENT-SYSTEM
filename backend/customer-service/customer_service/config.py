from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import SettingsConfigDict

from insureflow_common.llm.settings import FoundryChatSettings
from insureflow_common.settings import ServiceSettings

SERVICE_DIR = Path(__file__).resolve().parents[1]


class Settings(ServiceSettings, FoundryChatSettings):
    model_config = SettingsConfigDict(env_file=SERVICE_DIR / ".env", env_file_encoding="utf-8", extra="ignore")
    service_name: str = "customer-service"
    foundry_max_output_tokens: int = 4000
    foundry_timeout_seconds: float = 90.0

    # ---- AI KYC validation (ADR-020). The AI checks and recommends; only an underwriter verifies or rejects. ----
    kyc_ai_enabled: bool = True  # queue a check for every KYC submission
    kyc_ai_worker_enabled: bool = True  # run the background worker in this process (tests call run_once instead)
    kyc_ai_auto_resubmit: bool = True  # send customer-fixable problems back to the customer automatically
    kyc_ai_max_auto_resubmits: int = 2
    kyc_ai_poll_seconds: float = 5.0
    kyc_ai_max_attempts: int = 3
    kyc_ai_stale_minutes: int = 15
    kyc_ai_max_document_mb: int = 10
    kyc_ai_max_pages: int = 6
    kyc_ai_max_chars_per_document: int = 8000
    kyc_ai_min_ocr_confidence: float = 0.6  # below this mean OCR word confidence the image counts as blurred
    # Secret for HMAC fingerprints used to spot the same ID on two accounts. Empty: SERVICE_CLIENT_SECRET is used.
    kyc_ai_fingerprint_key: SecretStr = SecretStr("")
    document_service_url: str = "http://localhost:8008"
    # OCR for scanned PDFs and photos: none | azure_document_intelligence
    ocr_provider: str = "none"
    azure_document_intelligence_endpoint: str = ""
    azure_document_intelligence_key: SecretStr = SecretStr("")

    @property
    def fingerprint_key(self) -> bytes:
        return (self.kyc_ai_fingerprint_key.get_secret_value() or self.service_client_secret or "insureflow-dev-fingerprint").encode()

    def assert_ai_config(self) -> None:
        problems = []
        if self.ocr_provider not in ("none", "", "azure_document_intelligence"):
            problems.append("OCR_PROVIDER must be none or azure_document_intelligence")
        if self.ocr_provider == "azure_document_intelligence" and not (
            self.azure_document_intelligence_endpoint and self.azure_document_intelligence_key.get_secret_value()
        ):
            problems.append("AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT and AZURE_DOCUMENT_INTELLIGENCE_KEY are required for OCR")
        if not 0 < self.kyc_ai_min_ocr_confidence < 1:
            problems.append("KYC_AI_MIN_OCR_CONFIDENCE must be between 0 and 1")
        if problems:
            raise RuntimeError("Invalid AI KYC configuration: " + "; ".join(problems))
