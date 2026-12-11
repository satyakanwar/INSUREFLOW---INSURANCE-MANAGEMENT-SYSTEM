"""agent-service settings (ADR-021). Read from backend/agent-service/.env locally, environment variables in Docker.

The LLM settings are the shared FOUNDRY_* ones used by the assistant, claims and customer services, so the whole
application has one model configuration. The AZURE_OPENAI_* names from the multi-agent spec are accepted as aliases:
a value given only under the AZURE_OPENAI_* name fills the matching FOUNDRY_* setting.
"""

from pathlib import Path
from typing import Any

from pydantic import SecretStr, model_validator
from pydantic_settings import SettingsConfigDict

from insureflow_common.llm.settings import FoundryChatSettings
from insureflow_common.settings import ServiceSettings

SERVICE_DIR = Path(__file__).resolve().parents[1]

# spec name -> the FOUNDRY_* setting it fills when that one is empty
ALIASES = {
    "azure_openai_endpoint": "foundry_endpoint",
    "azure_openai_api_key": "foundry_api_key",
    "azure_openai_api_version": "foundry_api_version",
    "azure_openai_chat_deployment": "foundry_model_deployment",
}


class Settings(ServiceSettings, FoundryChatSettings):
    model_config = SettingsConfigDict(env_file=SERVICE_DIR / ".env", env_file_encoding="utf-8", extra="ignore")

    service_name: str = "agent-service"

    # Existing services the agents call through their public REST APIs (never their databases)
    assistant_url: str = "http://localhost:8011"  # knowledge-base RAG chat (ADR-017)
    product_url: str = "http://localhost:8003"  # approved plan catalogue
    document_url: str = "http://localhost:8008"  # uploaded files and their metadata (ownership enforced there)
    claims_url: str = "http://localhost:8007"  # claim context for document checks; claim checklist
    customer_url: str = "http://localhost:8002"  # profile and family members for name / date-of-birth checks
    policy_url: str = "http://localhost:8005"  # policy period, members, remaining sum insured (Claims Analysis Agent)

    tool_timeout_seconds: float = 75.0  # one REST call; the assistant may wait for the LLM
    plan_cache_seconds: float = 300.0  # plan catalogue used to recognise plan names in questions
    max_message_chars: int = 2000

    # ---- Document Verification Agent (Phase 3) ----
    ocr_provider: str = "none"  # none | azure_document_intelligence (scanned PDFs and photos)
    azure_document_intelligence_endpoint: str = ""
    azure_document_intelligence_key: SecretStr = SecretStr("")
    doc_max_mb: int = 10
    doc_max_pages: int = 6
    doc_min_ocr_confidence: float = 0.6  # below this mean OCR word confidence the scan counts as poor quality
    doc_verify_use_llm: bool = True  # the LLM may fill fields the rules missed (never overrides them); needs FOUNDRY_*
    doc_llm_max_chars: int = 8000  # document text sent to the LLM
    doc_verify_on_upload: bool = True  # verify claim/medical/KYC/application uploads automatically (DocumentUploaded event)
    doc_worker_poll_seconds: float = 5.0
    doc_worker_max_attempts: int = 3
    doc_workflow_max_documents: int = 10  # documents of one claim checked for the mandatory-documents list

    # ---- Claims Analysis Agent (Phase 4; staff only, never decides) ----
    claim_summary_use_llm: bool = True  # the LLM may rewrite the summary from the structured facts only; needs FOUNDRY_*

    # ---- Supervisor (Phase 5) ----
    router_use_llm: bool = True  # an LLM label only when the keyword rules find nothing specific; needs FOUNDRY_*
    agent_retries: int = 1  # extra attempts when a service an agent needs is unreachable

    # Spec names (aliases). Only used when the FOUNDRY_* value is empty.
    azure_openai_endpoint: str = ""
    azure_openai_api_key: SecretStr = SecretStr("")
    azure_openai_api_version: str = ""
    azure_openai_chat_deployment: str = ""
    azure_openai_embedding_deployment: str = ""  # informational: embeddings are created by assistant-service

    @model_validator(mode="before")
    @classmethod
    def _apply_azure_openai_aliases(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        for alias, target in ALIASES.items():
            if data.get(alias) and not data.get(target):
                data[target] = data[alias]
        return data

    @property
    def llm_configured(self) -> bool:
        return bool(self.foundry_endpoint and self.foundry_model_deployment)
