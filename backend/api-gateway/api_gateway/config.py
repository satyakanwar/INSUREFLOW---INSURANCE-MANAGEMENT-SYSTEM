from pathlib import Path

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
    rate_limit_per_minute: int = 300
    auth_rate_limit_per_minute: int = 20
    assistant_rate_limit_per_minute: int = 20  # each question may cost an LLM call
    upstream_timeout_seconds: float = 15.0
    assistant_timeout_seconds: float = 90.0  # LLM calls (with retries) and PDF uploads take longer
    trust_forwarded_for: bool = False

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
            )
        }
