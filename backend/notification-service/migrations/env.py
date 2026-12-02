"""Alembic environment for notification-service. This service migrates ONLY its own database."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from notification_service import models  # noqa: F401  (register tables)
from notification_service.config import Settings
from notification_service.db import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

url = context.get_x_argument(as_dictionary=True).get("url") or Settings().database_url
if not url:
    raise SystemExit("DATABASE_URL is not set. Create .env (python scripts/devtool.py init-env) or pass -x url=...")
config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = engine_from_config(config.get_section(config.config_ini_section, {}), prefix="sqlalchemy.", poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
