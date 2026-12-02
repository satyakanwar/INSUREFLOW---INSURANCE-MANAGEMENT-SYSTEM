from pathlib import Path

from pydantic_settings import SettingsConfigDict

from insureflow_common.settings import ServiceSettings

SERVICE_DIR = Path(__file__).resolve().parents[1]


class Settings(ServiceSettings):
    model_config = SettingsConfigDict(env_file=SERVICE_DIR / ".env", env_file_encoding="utf-8", extra="ignore")
    service_name: str = "policy-service"
    quotation_service_url: str = "http://localhost:8004"
    customer_service_url: str = "http://localhost:8002"
    approval_validity_days: int = 15
    renewal_window_days: int = 30
    renewal_reminder_days: str = "30,15,7"
    free_look_days: int = 30
    cancellation_charge: float = 0.0
    renewal_scan_interval_seconds: int = 3600

    @property
    def reminder_milestones(self) -> list[int]:
        return sorted({int(x) for x in self.renewal_reminder_days.split(",") if x.strip()}, reverse=True)
