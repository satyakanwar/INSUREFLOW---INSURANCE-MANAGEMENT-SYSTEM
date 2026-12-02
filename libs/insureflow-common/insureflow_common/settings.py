"""Base settings shared by every service. Each service subclasses this and points env_file at its own .env."""

from pydantic_settings import BaseSettings, SettingsConfigDict

_INSECURE_MARKERS = ("change-me", "changeme", "password", "secret")


class ServiceSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "local"  # local | test | docker | prod
    service_name: str = "service"
    log_level: str = "INFO"
    log_json: bool = True

    database_url: str = ""
    test_database_url: str = ""

    event_bus: str = "rabbitmq"  # rabbitmq | memory | none
    rabbitmq_url: str = "amqp://guest:guest@localhost:5672/insureflow"
    outbox_poll_seconds: float = 1.0
    consumer_max_retries: int = 3

    auth_service_url: str = "http://localhost:8001"
    auth_jwks_url: str = "http://localhost:8001/.well-known/jwks.json"
    jwt_public_key_path: str = ""
    jwt_issuer: str = "insureflow-auth"
    jwt_audience: str = "insureflow"

    service_client_id: str = ""
    service_client_secret: str = ""

    cors_origins: str = "http://localhost:5173,http://localhost:5174"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def assert_production_safe(self) -> None:
        """Refuse to start in prod with missing or placeholder secrets."""
        if self.app_env != "prod":
            return
        problems = []
        if not self.database_url:
            problems.append("DATABASE_URL is empty")
        if self.service_client_secret and any(m in self.service_client_secret.lower() for m in _INSECURE_MARKERS):
            problems.append("SERVICE_CLIENT_SECRET looks like a placeholder")
        if "guest:guest" in self.rabbitmq_url:
            problems.append("RABBITMQ_URL uses the guest account")
        if problems:
            raise RuntimeError("Unsafe production configuration: " + "; ".join(problems))
