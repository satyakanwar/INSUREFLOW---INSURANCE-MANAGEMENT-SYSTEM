from pathlib import Path

from pydantic_settings import SettingsConfigDict

from insureflow_common.settings import ServiceSettings

SERVICE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = SERVICE_DIR.parents[1]


class Settings(ServiceSettings):
    model_config = SettingsConfigDict(env_file=SERVICE_DIR / ".env", env_file_encoding="utf-8", extra="ignore")
    service_name: str = "document-service"
    policy_service_url: str = "http://localhost:8005"
    claims_service_url: str = "http://localhost:8007"
    storage_backend: str = "local"  # local | azure
    local_storage_dir: str = str(REPO_ROOT / "var" / "storage")
    azure_storage_account_url: str = ""
    azure_storage_container: str = "documents"
    max_upload_mb: int = 10
    download_signing_key: str = ""
    download_link_ttl_seconds: int = 300
    public_gateway_url: str = "http://localhost:8000"
