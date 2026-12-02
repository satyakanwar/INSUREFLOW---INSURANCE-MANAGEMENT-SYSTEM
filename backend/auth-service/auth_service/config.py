import json
from pathlib import Path

from pydantic_settings import SettingsConfigDict

from insureflow_common.settings import ServiceSettings

SERVICE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = SERVICE_DIR.parents[1]


class Settings(ServiceSettings):
    model_config = SettingsConfigDict(env_file=SERVICE_DIR / ".env", env_file_encoding="utf-8", extra="ignore")

    service_name: str = "auth-service"
    jwt_private_key_path: str = str(REPO_ROOT / "var" / "keys" / "jwt_private.pem")
    access_token_ttl_seconds: int = 900
    refresh_token_ttl_days: int = 7
    service_token_ttl_seconds: int = 600
    service_clients: str = "{}"  # JSON: {"policy-service": "<secret>", ...}
    require_email_verification: bool = False
    staff_mfa_required: bool = False
    max_failed_logins: int = 5
    lockout_minutes: int = 15
    client_portal_url: str = "http://localhost:5173"
    admin_portal_url: str = "http://localhost:5174"
    cookie_secure: bool = False

    @property
    def service_client_map(self) -> dict[str, str]:
        data = json.loads(self.service_clients or "{}")
        if not isinstance(data, dict):
            raise ValueError("SERVICE_CLIENTS must be a JSON object")
        return {str(k): str(v) for k, v in data.items()}
