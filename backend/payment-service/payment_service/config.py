from pathlib import Path

from pydantic_settings import SettingsConfigDict

from insureflow_common.settings import ServiceSettings

SERVICE_DIR = Path(__file__).resolve().parents[1]


class Settings(ServiceSettings):
    model_config = SettingsConfigDict(env_file=SERVICE_DIR / ".env", env_file_encoding="utf-8", extra="ignore")
    service_name: str = "payment-service"
    policy_service_url: str = "http://localhost:8005"
    payment_provider: str = "mock"  # mock | razorpay (future)
    mock_payment_secret: str = ""
