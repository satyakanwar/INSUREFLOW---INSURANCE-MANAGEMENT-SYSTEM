from pathlib import Path

from pydantic_settings import SettingsConfigDict

from insureflow_common.settings import ServiceSettings

SERVICE_DIR = Path(__file__).resolve().parents[1]


class Settings(ServiceSettings):
    model_config = SettingsConfigDict(env_file=SERVICE_DIR / ".env", env_file_encoding="utf-8", extra="ignore")
    service_name: str = "quotation-service"
    product_service_url: str = "http://localhost:8003"
    policy_service_url: str = "http://localhost:8005"
    quote_validity_days: int = 30
