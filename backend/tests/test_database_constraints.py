"""PostgreSQL integration tests for database constraints.

Set TEST_DATABASE_URL to a disposable PostgreSQL database.
Each test uses a private schema that is removed after the test.
"""

import uuid
from datetime import UTC, date, datetime, time

import app.models  # noqa: F401
import pytest
from app.core.config import settings
from app.core.database import Base
from app.models import (
    Alert,
    AlertDelivery,
    AuditLog,
    CareLink,
    DeviceToken,
    GlucoseReading,
    InviteCode,
    LogEntry,
    PatientProfile,
    Reminder,
    RiskPrediction,
    User,
)
from sqlalchemy import create_engine, select, text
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
                IF TG_OP = 'UPDATE'
                    AND pg_trigger_depth() > 1
                    AND OLD.actor_id IS NOT NULL
                    AND NEW.actor_id IS NULL
                    AND (to_jsonb(NEW) - 'actor_id')
                        IS NOT DISTINCT FROM (to_jsonb(OLD) - 'actor_id')
                    AND NOT EXISTS (
                        SELECT 1
                        FROM "user" AS referenced_user
                        WHERE referenced_user.id = OLD.actor_id
                    )
                THEN
                    RETURN NEW;
                END IF;

                RAISE EXCEPTION
                    'audit_log is append-only; % is not allowed', TG_OP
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


def test_deleting_user_preserves_audit_log_and_cascades_account_data(
    db_session: Session,
):
    user = make_user(db_session)
    member = make_user(db_session, role="parent")
    measured_at = datetime.now(UTC)
    audit_at = datetime.now(UTC)
    audit_target_id = uuid.uuid4()
    audit_details = {"source": "test", "retained": True}

    profile = PatientProfile(user_id=user.id)
    care_link = CareLink(
        patient_id=user.id,
        member_id=member.id,
        role="parent",
        visibility="full",
        status="active",
    )
    invite = InviteCode(
        patient_id=user.id,
        code=f"invite-{uuid.uuid4()}",
        for_role="parent",
        expires_at=datetime.now(UTC),
    )
    reading = GlucoseReading(
        patient_id=user.id,
        client_uuid=uuid.uuid4(),
        value_mmol=5.5,
        measured_at=measured_at,
    )
    log_entry = LogEntry(patient_id=user.id, kind="meal")
    risk = RiskPrediction(
        patient_id=user.id,
        night_date=date.today(),
        risk_level="low",
        model_version="test",
    )
    device = DeviceToken(
        user_id=user.id,
        token=f"device-{uuid.uuid4()}",
        platform="ios",
    )
    reminder = Reminder(user_id=user.id, kind="medication", time=time(8, 0))
    audit = AuditLog(
        actor_id=user.id,
        action="test.user_reference",
        target_id=audit_target_id,
        details=audit_details,
        at=audit_at,
    )
    db_session.add_all(
        [profile, care_link, invite, reading, log_entry, risk, device, reminder, audit]
    )
    db_session.flush()

    alert = Alert(reading_id=reading.id, level="in_range")
    db_session.add(alert)
    db_session.flush()
    delivery = AlertDelivery(
        alert_id=alert.id,
        recipient_id=member.id,
        status="pending",
    )
    db_session.add(delivery)
    db_session.flush()

    user_id = user.id
    audit_id = audit.id

    db_session.delete(user)
    db_session.flush()

    db_session.expire(audit)
    retained_audit = db_session.get(AuditLog, audit_id)
    assert retained_audit is not None
    assert retained_audit.actor_id is None
    assert retained_audit.action == "test.user_reference"
    assert retained_audit.target_id == audit_target_id
    assert retained_audit.details == audit_details
    assert retained_audit.at == audit_at

    assert db_session.get(User, user_id) is None
    for model, predicate in (
        (PatientProfile, PatientProfile.user_id == user_id),
        (CareLink, (CareLink.patient_id == user_id) | (CareLink.member_id == user_id)),
        (InviteCode, InviteCode.patient_id == user_id),
        (GlucoseReading, GlucoseReading.patient_id == user_id),
        (LogEntry, LogEntry.patient_id == user_id),
        (RiskPrediction, RiskPrediction.patient_id == user_id),
        (DeviceToken, DeviceToken.user_id == user_id),
        (Reminder, Reminder.user_id == user_id),
        (Alert, Alert.reading_id == reading.id),
        (AlertDelivery, AlertDelivery.alert_id == alert.id),
    ):
        assert db_session.scalars(select(model).where(predicate)).all() == []


def test_manual_actor_null_update_after_user_delete_is_rejected(
    db_session: Session,
):
    user = make_user(db_session)
    audit = AuditLog(actor_id=user.id, action="test.user_reference")
    db_session.add(audit)
    db_session.flush()

    audit_id = audit.id
    db_session.delete(user)
    db_session.flush()

    db_session.expire(audit)
    retained_audit = db_session.get(AuditLog, audit_id)
    assert retained_audit is not None
    assert retained_audit.actor_id is None

    with pytest.raises(DBAPIError):
        db_session.execute(
            text("UPDATE audit_log SET actor_id = NULL WHERE id = :audit_id"),
            {"audit_id": audit_id},
        )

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
