from app.core.config import settings
from sqlalchemy import create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import declarative_base, sessionmaker


def get_database_url() -> URL:
    if settings.DATABASE_URL:
        return make_url(settings.DATABASE_URL)

    if not settings.POSTGRES_PASSWORD:
        raise RuntimeError(
            "Configure DATABASE_URL or POSTGRES_PASSWORD in the environment"
        )

    return URL.create(
        "postgresql+psycopg",
        username=settings.POSTGRES_USER,
        password=settings.POSTGRES_PASSWORD,
        host=settings.DATABASE_HOST,
        port=settings.DATABASE_PORT,
        database=settings.POSTGRES_DB,
    )


engine = create_engine(
    get_database_url(),
    pool_pre_ping=True,
)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
)

Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
