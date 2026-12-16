"""PostgreSQL integration tests for database constraints.

Set TEST_DATABASE_URL to a disposable PostgreSQL database.
Each test uses a private schema that is removed after the test.
"""

import uuid
from datetime import UTC, date, datetime

import app.models  # noqa: F401
import pytest
from app.core.config import settings
from app.core.database import Base
from app.models import (
    AuditLog,
    CareLink,
    GlucoseReading,
    LogEntry,
    RiskPrediction,
    User,
)
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, DBAPIError, IntegrityError
from sqlalchemy.orm import Session

DATABASE_URL = settings.TEST_DATABASE_URL


def _test_database_url() -> str:
    if not DATABASE_URL:
        pytest.fail(
            "TEST_DATABASE_URL is required; refusing to fall back to DATABASE_URL",
            pytrace=False,
        )

    try:
        parsed = make_url(DATABASE_URL)
    except ArgumentError:
        pytest.fail(
            "TEST_DATABASE_URL is malformed; URL details hidden",
            pytrace=False,
        )
    if parsed.database != "diabetes_test":
        pytest.fail(
            "TEST_DATABASE_URL must target the dedicated 'diabetes_test' database",
            pytrace=False,
        )
    if parsed.drivername != "postgresql+psycopg":
        pytest.fail(
            "TEST_DATABASE_URL must use the postgresql+psycopg driver",
            pytrace=False,
        )
    return DATABASE_URL


@pytest.fixture
def db_session():
    engine = create_engine(_test_database_url())
    schema = f"test_constraints_{uuid.uuid4().hex}"

    with engine.connect() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        connection.commit()

        connection.execute(text(f'SET search_path TO "{schema}"'))

        Base.metadata.create_all(connection)

        connection.execute(
            text("""
            CREATE FUNCTION reject_audit_log_mutation()
            RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION
                    'audit_log is append-only'
                    USING ERRCODE = '55000';
            END;
            $$ LANGUAGE plpgsql
        """)
        )

        connection.execute(
            text("""
            CREATE TRIGGER trg_audit_log_append_only
            BEFORE UPDATE OR DELETE ON audit_log
            FOR EACH ROW
            EXECUTE FUNCTION reject_audit_log_mutation()
        """)
        )

        connection.commit()

        session = Session(bind=connection)

        try:
            yield session
        finally:
            session.close()
            connection.rollback()
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            connection.commit()

    engine.dispose()


def make_user(session: Session, role: str = "patient") -> User:
    user = User(
        email=f"{uuid.uuid4()}@example.test",
        password_hash="test",
        role=role,
    )
    session.add(user)
    session.flush()
    return user


def test_valid_log_kind_and_risk_level_are_accepted(db_session: Session):
    user = make_user(db_session)

    db_session.add(LogEntry(patient_id=user.id, kind="meal"))

    db_session.add(
        RiskPrediction(
            patient_id=user.id,
            night_date=date.today(),
            risk_level="not_enough_data",
            model_version="test",
        )
    )

    db_session.flush()


@pytest.mark.parametrize(
    "kind",
    ["unknown", "Meal", ""],
)
def test_invalid_log_kind_is_rejected(
    db_session: Session,
    kind: str,
):
    user = make_user(db_session)

    db_session.add(LogEntry(patient_id=user.id, kind=kind))

    with pytest.raises(IntegrityError):
        db_session.flush()

    db_session.rollback()


@pytest.mark.parametrize(
    "level",
    ["unknown", "LOW", ""],
)
def test_invalid_risk_level_is_rejected(
    db_session: Session,
    level: str,
):
    user = make_user(db_session)

    db_session.add(
        RiskPrediction(
            patient_id=user.id,
            night_date=date.today(),
            risk_level=level,
            model_version="test",
        )
    )

    with pytest.raises(IntegrityError):
        db_session.flush()

    db_session.rollback()


def test_audit_log_insert_is_allowed(db_session: Session):
    db_session.add(AuditLog(action="test.insert"))

    db_session.flush()


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_log SET action = 'changed'",
        "DELETE FROM audit_log",
    ],
)
def test_audit_log_update_and_delete_are_rejected(
    db_session: Session,
    statement: str,
):
    db_session.add(AuditLog(action="test.immutable"))
    db_session.flush()

    with pytest.raises(DBAPIError):
        db_session.execute(text(statement))

    db_session.rollback()


def test_audit_log_actor_restricts_user_deletion(
    db_session: Session,
):
    user = make_user(db_session)

    db_session.add(
        AuditLog(
            actor_id=user.id,
            action="test.user_reference",
        )
    )
    db_session.flush()

    db_session.delete(user)

    with pytest.raises(IntegrityError):
        db_session.flush()

    db_session.rollback()


def test_glucose_valid_value_is_accepted(db_session: Session):
    user = make_user(db_session)

    db_session.add(
        GlucoseReading(
            patient_id=user.id,
            client_uuid=uuid.uuid4(),
            value_mmol=5.5,
            measured_at=datetime.now(UTC),
        )
    )

    db_session.flush()


def test_invalid_glucose_value_is_rejected(db_session: Session):
    user = make_user(db_session)

    db_session.add(
        GlucoseReading(
            patient_id=user.id,
            client_uuid=uuid.uuid4(),
            value_mmol=0,
            measured_at=datetime.now(UTC),
        )
    )

    with pytest.raises(IntegrityError):
        db_session.flush()

    db_session.rollback()


def test_invalid_care_link_role_is_rejected(
    db_session: Session,
):
    patient = make_user(db_session)
    member = make_user(db_session, role="parent")

    db_session.add(
        CareLink(
            patient_id=patient.id,
            member_id=member.id,
            role="admin",
            visibility="full",
            status="active",
        )
    )

    with pytest.raises(IntegrityError):
        db_session.flush()

    db_session.rollback()


def test_registered_metadata_contains_all_required_tables():
    assert set(Base.metadata.tables) == {
        "user",
        "patient_profile",
        "care_link",
        "invite_code",
        "glucose_reading",
        "log_entry",
        "alert",
        "alert_delivery",
        "device_token",
        "reminder",
        "risk_prediction",
        "audit_log",
    }


@pytest.mark.parametrize(
    "probability",
    [-0.1, 1.1, 2.0],
)
def test_invalid_risk_probability_is_rejected(
    db_session: Session,
    probability: float,
):
    user = make_user(db_session)

    db_session.add(
        RiskPrediction(
            patient_id=user.id,
            night_date=date.today(),
            risk_level="low",
            probability=probability,
            model_version="test",
        )
    )

    with pytest.raises(IntegrityError):
        db_session.flush()

    db_session.rollback()
