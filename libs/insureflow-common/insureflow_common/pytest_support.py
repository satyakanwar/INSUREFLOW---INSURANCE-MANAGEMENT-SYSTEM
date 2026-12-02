"""Shared pytest building blocks so every service tests the same way."""

import os
from typing import Any, TypeVar

from .settings import ServiceSettings

S = TypeVar("S", bound=ServiceSettings)


def test_settings(settings_cls: type[S], env_var: str, **overrides: Any) -> S:
    """Settings for tests: TEST_DATABASE_URL from the service .env (or an env var override), in-memory bus."""
    base = settings_cls()
    url = os.environ.get(env_var) or base.test_database_url
    if not url:
        raise RuntimeError(f"No test database configured. Set TEST_DATABASE_URL in the service .env or {env_var}.")
    return base.model_copy(update={"database_url": url, "event_bus": "memory", "app_env": "test", "log_json": False, **overrides})
