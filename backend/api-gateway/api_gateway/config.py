from pathlib import Path
from typing import Any

from pydantic import model_validator
from pydantic_settings import SettingsConfigDict

from insureflow_common.settings import ServiceSettings

SERVICE_DIR = Path(__file__).resolve().parents[1]


class Settings(ServiceSettings):
    model_config = SettingsConfigDict(env_file=SERVICE_DIR / ".env", env_file_encoding="utf-8", extra="ignore")
    service_name: str = "api-gateway"
    auth_url: str = "http://localhost:8001"
    customer_url: str = "http://localhost:8002"
    product_url: str = "http://localhost:8003"
    quotation_url: str = "http://localhost:8004"
    policy_url: str = "http://localhost:8005"
    payment_url: str = "http://localhost:8006"
    claims_url: str = "http://localhost:8007"
    document_url: str = "http://localhost:8008"
    notification_url: str = "http://localhost:8009"
    audit_url: str = "http://localhost:8010"
    assistant_url: str = "http://localhost:8011"
    agent_url: str = "http://localhost:8012"  # AI agent service (ADR-021)
    ai_agent_service_url: str = ""  # the multi-agent spec's name for AGENT_URL; used only when AGENT_URL is not set
    rate_limit_per_minute: int = 300
    auth_rate_limit_per_minute: int = 20
    assistant_rate_limit_per_minute: int = 20  # each question may cost an LLM call
    upstream_timeout_seconds: float = 15.0
    assistant_timeout_seconds: float = 90.0  # LLM calls (with retries) and PDF uploads take longer
    agent_timeout_seconds: float = 150.0  # an agent request may wait for the assistant and read several documents
    trust_forwarded_for: bool = False

    @model_validator(mode="before")
    @classmethod
    def _agent_url_alias(cls, data: Any) -> Any:
        """The multi-agent spec calls it AI_AGENT_SERVICE_URL; AGENT_URL wins when both are set."""
        if isinstance(data, dict) and data.get("ai_agent_service_url") and not data.get("agent_url"):
            data["agent_url"] = data["ai_agent_service_url"]
        return data

    def upstreams(self) -> dict[str, str]:
        return {
            name: getattr(self, f"{name}_url").rstrip("/")
            for name in (
                "auth",
                "customer",
                "product",
                "quotation",
                "policy",
                "payment",
                "claims",
                "document",
                "notification",
                "audit",
                "assistant",
                "agent",
            )
        }
