from __future__ import annotations

from logging.config import fileConfig

from sqlalchemy import create_engine, pool
from sqlalchemy.engine import URL

import app.models  # noqa: F401 - register all ORM models on Base.metadata
from alembic import context
from app.config import DatabaseSettings
from app.db.base import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _get_migration_url() -> URL | str:
    override = config.attributes.get("migration_url")
    if override is not None:
        return override
    ini_url = config.get_main_option("sqlalchemy.url")
    if ini_url:
        return ini_url
    return DatabaseSettings.from_env().migration_url


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = _get_migration_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        compare_type=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    connectable = config.attributes.get("connection")
    if connectable is None:
        engine = create_engine(_get_migration_url(), poolclass=pool.NullPool, future=True)
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
            )
            with context.begin_transaction():
                context.run_migrations()
    else:
        context.configure(
            connection=connectable,
            target_metadata=target_metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
