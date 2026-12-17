from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    # DATABASE_URL remains supported for existing deployments. When absent,
    # SQLAlchemy builds a URL from discrete fields so passwords never need to
    # be interpolated into URL syntax.
    DATABASE_URL: str | None = None
    POSTGRES_USER: str = "diabetes_user"
    POSTGRES_PASSWORD: str | None = None
    POSTGRES_DB: str = "diabetes_db"
    DATABASE_HOST: str = "localhost"
    DATABASE_PORT: int = 5432
    TEST_DATABASE_URL: str | None = None
    JWT_SECRET_KEY: SecretStr | None = None
    JWT_ALGORITHM: Literal["HS256"] = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=30, gt=0)

    model_config = SettingsConfigDict(
        # Resolve the same ignored .env file regardless of whether the process
        # starts from the repository root, backend/, or a test runner.
        env_file=REPOSITORY_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
