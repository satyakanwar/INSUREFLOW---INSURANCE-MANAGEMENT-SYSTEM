"""FOUNDRY_* settings for a service that calls a Microsoft Foundry chat model (mix into the service's Settings class).

Same names and meanings as assistant-service (see llm/endpoint.py for endpoint kinds). Secrets are SecretStr and belong
in the service's .env only.
"""

from pydantic import BaseModel, SecretStr


class FoundryChatSettings(BaseModel):
    foundry_endpoint: str = ""  # the deployment's Target URI, or the resource / endpoint base URL
    foundry_api_key: SecretStr = SecretStr("")  # empty = Microsoft Entra ID
    foundry_model_deployment: str = ""
    foundry_api_version: str = ""
    foundry_endpoint_type: str = "auto"  # auto | azure_openai | openai_v1 | model_inference | managed_online
    foundry_api_style: str = "auto"  # auto | chat_completions | responses
    foundry_auth_type: str = "auto"  # auto | api_key | bearer | entra
    foundry_request_model: str = ""
    foundry_reasoning_effort: str = "low"
    foundry_max_output_tokens: int = 4096
    foundry_timeout_seconds: float = 60.0
    foundry_max_retries: int = 2

    @property
    def foundry_configured(self) -> bool:
        return bool(self.foundry_endpoint.strip() and (self.foundry_model_deployment.strip() or self.foundry_request_model.strip()))
