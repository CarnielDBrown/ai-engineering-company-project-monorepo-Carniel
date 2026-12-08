"""Alembic environment for explicit SQLModel/PostgreSQL schema migrations."""

from logging.config import fileConfig
import os
from pathlib import Path
import sys

from sqlalchemy import create_engine
from sqlalchemy import pool
from sqlalchemy.engine import URL, make_url

from alembic import context
from dotenv import load_dotenv
from sqlmodel import SQLModel

# Add the service root to imports when Alembic is invoked from another cwd
# (for example, from the installed console script).
service_root = str(Path(__file__).resolve().parents[1])
if service_root not in sys.path:
    sys.path.insert(0, service_root)

import models  # noqa: F401 -- registers inventory tables with SQLModel.metadata

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = SQLModel.metadata


load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)

# Alembic reads the ini file relative to the service package when invoked from
# the monorepo root; keep commands deterministic without embedding a URL there.
if not config.get_main_option("script_location"):
    config.set_main_option("script_location", f"{service_root}/migrations")


def _database_url() -> URL:
    """Load an explicit PostgreSQL target without changing either configured URL.

    ``ALEMBIC_TARGET=migration-test`` is an opt-in, isolated target. It reads
    ``MIGRATION_TEST_DATABASE_URL`` and refuses to proceed if it is absent or
    identifies the same Supabase project as ``DATABASE_URL``. All other runs
    retain the existing ``DATABASE_URL`` behavior.
    """
    target = os.getenv("ALEMBIC_TARGET", "production").strip().lower()
    if target == "migration-test":
        variable = "MIGRATION_TEST_DATABASE_URL"
    elif target == "production":
        variable = "DATABASE_URL"
    else:
        raise RuntimeError(
            "ALEMBIC_TARGET must be 'production' or 'migration-test'")

    url = os.getenv(variable, "").strip()
    if not url:
        raise RuntimeError(f"{variable} must be set explicitly to run Alembic")

    parsed = make_url(url)
    if parsed.get_backend_name() != "postgresql":
        raise RuntimeError(
            "Alembic migrations are supported only for PostgreSQL")

    if target == "migration-test":
        production_url = os.getenv("DATABASE_URL", "").strip()
        if production_url:
            production = make_url(production_url)
            # Supabase's pooler uses a shared hostname, so compare the project
            # reference embedded in the pooler username as well as endpoint.
            test_project = (parsed.username or "").split(".")[-1]
            production_project = (production.username or "").split(".")[-1]
            same_endpoint = (
                parsed.host == production.host
                and parsed.port == production.port
                and parsed.database == production.database
                and parsed.username == production.username
            )
            if same_endpoint or (
                test_project and production_project
                and test_project == production_project
            ):
                raise RuntimeError(
                    "Migration-test URL must identify a different database "
                    "project from DATABASE_URL")

    if parsed.drivername == "postgresql":
        parsed = parsed.set(drivername="postgresql+psycopg2")
    return parsed

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = _database_url()
    context.configure(
        url=url.render_as_string(hide_password=True),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    connectable = create_engine(_database_url(), poolclass=pool.NullPool)

    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
