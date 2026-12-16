"""Credential-safe PostgreSQL connectivity diagnostic.

Run from ``backend/`` with ``python -m app.core.db_diagnostic``. Set
``--test`` to check TEST_DATABASE_URL instead of DATABASE_URL.
"""

import argparse
import os
import sys

from app.core.config import settings
from app.core.database import get_database_url
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--test",
        action="store_true",
        help="check TEST_DATABASE_URL and require the diabetes_test database",
    )
    args = parser.parse_args()

    label = "TEST_DATABASE_URL" if args.test else "DATABASE_URL"
    raw_url = settings.TEST_DATABASE_URL if args.test else settings.DATABASE_URL
    env_name = "TEST_DATABASE_URL" if args.test else "DATABASE_URL"
    source = (
        f"process {env_name}"
        if os.getenv(env_name)
        else (".env URL" if raw_url else "separate PostgreSQL settings")
    )
    print(f"Configuration source: {source}")
    if args.test and not raw_url:
        print(f"{label}: not configured")
        return 2

    try:
        url = make_url(raw_url) if raw_url else get_database_url()
    except (ArgumentError, RuntimeError):
        print(f"{label}: invalid URL (credentials hidden)")
        return 2

    print(
        f"{label}: host={url.host or '<unset>'} "
        f"port={url.port or 5432} database={url.database or '<unset>'} "
        f"username={url.username or '<unset>'}"
    )
    expected_password = settings.POSTGRES_PASSWORD
    if expected_password is not None and url.password is not None:
        print(
            "URL password matches POSTGRES_PASSWORD setting: "
            f"{'yes' if url.password == expected_password else 'no'}"
        )

    if args.test and url.database != "diabetes_test":
        print("Connection status: refused (test URL must target diabetes_test)")
        return 2
    if url.drivername != "postgresql+psycopg":
        print("Connection status: refused (expected postgresql+psycopg)")
        return 2

    try:
        engine = create_engine(
            url, pool_pre_ping=True, connect_args={"connect_timeout": 5}
        )
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        print("Connection status: connected")
        return 0
    except SQLAlchemyError as exc:
        # Exception messages can contain the full connection URL. Report only
        # the exception class so credentials never reach logs or the console.
        print(f"Connection status: failed ({type(exc).__name__}; details hidden)")
        return 1
    finally:
        if "engine" in locals():
            engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
