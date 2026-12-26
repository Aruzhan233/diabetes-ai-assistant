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


def make_profile(session: Session) -> PatientProfile:
    """A patient account with its profile; the profile id differs from the user id."""
    user = make_user(session)
    profile = PatientProfile(user_id=user.id, created_by_id=user.id)
    session.add(profile)
    session.flush()
    assert profile.id != user.id
    return profile


def test_valid_log_kind_and_risk_level_are_accepted(db_session: Session):
    profile = make_profile(db_session)

    db_session.add(LogEntry(profile_id=profile.id, kind="meal"))

    db_session.add(
        RiskPrediction(
            profile_id=profile.id,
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
    profile = make_profile(db_session)

    db_session.add(LogEntry(profile_id=profile.id, kind=kind))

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
    profile = make_profile(db_session)

    db_session.add(
        RiskPrediction(
            profile_id=profile.id,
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


def _assert_delete_refused(db_session: Session, obj, constraint: str) -> None:
    """Deleting ``obj`` must fail on ``constraint``; the session is left unchanged."""
    savepoint = db_session.begin_nested()
    db_session.delete(obj)
    with pytest.raises(IntegrityError, match=constraint):
        db_session.flush()
    savepoint.rollback()
    db_session.expire_all()


def test_hard_deleting_a_user_with_history_is_refused(db_session: Session):
    # Stage 4: accounts are anonymised, never hard-deleted. RESTRICT is the
    # safety net if anyone tries: nothing of the history disappears.
    user = make_user(db_session)
    member = make_user(db_session, role="parent")
    profile = PatientProfile(user_id=user.id, created_by_id=user.id)
    db_session.add(profile)
    db_session.flush()
    rows = [_row_for(model, profile.id, member.id) for model in PROFILE_OWNED]
    audit = AuditLog(actor_id=user.id, action="test.user_reference")
    db_session.add_all([*rows, audit])
    db_session.flush()
    reading = next(row for row in rows if isinstance(row, GlucoseReading))
    alert = Alert(reading_id=reading.id, level="in_range")
    db_session.add(alert)
    db_session.flush()
    delivery = AlertDelivery(alert_id=alert.id, recipient_id=member.id)
    db_session.add(delivery)
    db_session.flush()
    profile_id, audit_id, alert_id = profile.id, audit.id, alert.id

    _assert_delete_refused(db_session, user, "violates foreign key constraint")
    _assert_delete_refused(db_session, member, "violates foreign key constraint")

    assert db_session.get(User, user.id) is not None
    assert db_session.get(PatientProfile, profile_id).user_id == user.id
    assert db_session.get(AuditLog, audit_id).actor_id == user.id
    assert db_session.get(Alert, alert_id) is not None
    assert db_session.get(AlertDelivery, delivery.id).recipient_id == member.id
    for model in PROFILE_OWNED:
        assert (
            len(
                db_session.scalars(
                    select(model).where(model.profile_id == profile_id)
                ).all()
            )
            == 1
        )


@pytest.mark.parametrize(
    "reference",
    [
        "patient_profile_user_id_fkey",
        "patient_profile_created_by_id_fkey",
        "audit_log_actor_id_fkey",
        "care_link_member_id_fkey",
        "alert_delivery_recipient_id_fkey",
    ],
)
def test_each_user_reference_restricts_hard_delete(db_session: Session, reference):
    user = make_user(db_session, role="parent")
    if reference == "patient_profile_user_id_fkey":
        db_session.add(PatientProfile(user_id=user.id))
    elif reference == "patient_profile_created_by_id_fkey":
        db_session.add(PatientProfile(user_id=None, created_by_id=user.id))
    elif reference == "audit_log_actor_id_fkey":
        db_session.add(AuditLog(actor_id=user.id, action="test.reference"))
    elif reference == "care_link_member_id_fkey":
        profile = make_profile(db_session)
        db_session.add(
            CareLink(profile_id=profile.id, member_id=user.id, role="parent")
        )
    else:
        profile = make_profile(db_session)
        reading = _row_for(GlucoseReading, profile.id)
        db_session.add(reading)
        db_session.flush()
        alert = Alert(reading_id=reading.id, level="low")
        db_session.add(alert)
        db_session.flush()
        db_session.add(AlertDelivery(alert_id=alert.id, recipient_id=user.id))
    db_session.flush()

    _assert_delete_refused(db_session, user, reference)
    assert db_session.get(User, user.id) is not None


def test_device_tokens_still_cascade_with_an_unreferenced_user(db_session: Session):
    # device_token stays ON DELETE CASCADE: tokens are account data, not history.
    user = make_user(db_session, role="parent")
    token = DeviceToken(user_id=user.id, token=f"device-{uuid.uuid4()}")
    db_session.add(token)
    db_session.flush()
    token_id = token.id

    db_session.delete(user)
    db_session.flush()
    db_session.expire_all()

    assert db_session.get(DeviceToken, token_id) is None


def test_audit_author_cannot_be_hard_deleted_or_blanked(db_session: Session):
    user = make_user(db_session)
    audit = AuditLog(actor_id=user.id, action="test.user_reference")
    db_session.add(audit)
    db_session.flush()
    audit_id = audit.id

    _assert_delete_refused(db_session, user, "audit_log_actor_id_fkey")
    assert db_session.get(AuditLog, audit_id).actor_id == user.id

    # The append-only trigger still rejects a manual blanking of the author.
    with pytest.raises(DBAPIError, match="append-only"):
        db_session.execute(
            text("UPDATE audit_log SET actor_id = NULL WHERE id = :audit_id"),
            {"audit_id": audit_id},
        )
    db_session.rollback()


@pytest.mark.parametrize(
    ("deleted_at", "password_hash", "email", "accepted"),
    [
        (None, "hash", "person@example.test", True),
        (None, None, "person@example.test", False),
        ("now", "hash", "placeholder", False),
        ("now", None, "person@example.test", False),
        ("now", None, "placeholder", True),
    ],
    ids=[
        "active-with-password",
        "active-without-password",
        "deleted-with-password",
        "deleted-with-real-email",
        "deleted-placeholder",
    ],
)
def test_deleted_account_must_have_no_credentials(
    db_session: Session, deleted_at, password_hash, email, accepted
):
    user_id = uuid.uuid4()
    db_session.add(
        User(
            id=user_id,
            role="parent",
            password_hash=password_hash,
            email=(
                f"deleted-{user_id}@deleted.invalid"
                if email == "placeholder"
                else email
            ),
            deleted_at=datetime.now(UTC) if deleted_at else None,
        )
    )
    if accepted:
        db_session.flush()
    else:
        with pytest.raises(IntegrityError, match="ck_user_deleted_has_no_credentials"):
            db_session.flush()
        db_session.rollback()


def test_glucose_valid_value_is_accepted(db_session: Session):
    profile = make_profile(db_session)

    db_session.add(
        GlucoseReading(
            profile_id=profile.id,
            client_uuid=uuid.uuid4(),
            value_mmol=5.5,
            measured_at=datetime.now(UTC),
        )
    )

    db_session.flush()


def test_invalid_glucose_value_is_rejected(db_session: Session):
    profile = make_profile(db_session)

    db_session.add(
        GlucoseReading(
            profile_id=profile.id,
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
    profile = make_profile(db_session)
    member = make_user(db_session, role="parent")

    db_session.add(
        CareLink(
            profile_id=profile.id,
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
        "profile_claim_code",
        "health_record_revision",
    }


@pytest.mark.parametrize(
    "probability",
    [-0.1, 1.1, 2.0],
)
def test_invalid_risk_probability_is_rejected(
    db_session: Session,
    probability: float,
):
    profile = make_profile(db_session)

    db_session.add(
        RiskPrediction(
            profile_id=profile.id,
            night_date=date.today(),
            risk_level="low",
            probability=probability,
            model_version="test",
        )
    )

    with pytest.raises(IntegrityError):
        db_session.flush()

    db_session.rollback()


# --- Stage 1: patient_profile has its own identity -------------------------


def test_patient_profile_gets_its_own_id(db_session: Session):
    user = make_user(db_session)
    profile = PatientProfile(user_id=user.id, created_by_id=user.id)
    db_session.add(profile)
    db_session.flush()

    assert profile.id is not None
    assert profile.id != user.id
    assert db_session.get(PatientProfile, profile.id) is profile


def test_patient_profile_can_exist_without_an_account(db_session: Session):
    parent = make_user(db_session, role="parent")
    child = PatientProfile(user_id=None, created_by_id=parent.id)
    db_session.add(child)
    db_session.flush()

    assert child.user_id is None
    assert child.created_by_id == parent.id


def test_several_profiles_without_an_account_are_allowed(db_session: Session):
    parent = make_user(db_session, role="parent")
    db_session.add_all(
        [
            PatientProfile(user_id=None, created_by_id=parent.id),
            PatientProfile(user_id=None, created_by_id=parent.id),
        ]
    )
    db_session.flush()

    count = db_session.scalar(
        select(text("count(*)"))
        .select_from(PatientProfile)
        .where(PatientProfile.user_id.is_(None))
    )
    assert count == 2


def test_an_account_cannot_own_two_profiles(db_session: Session):
    user = make_user(db_session)
    db_session.add(PatientProfile(user_id=user.id))
    db_session.flush()

    db_session.add(PatientProfile(user_id=user.id))
    with pytest.raises(IntegrityError, match="uq_patient_profile_user_id"):
        db_session.flush()
    db_session.rollback()


def test_deleting_the_creator_is_refused(db_session: Session):
    parent = make_user(db_session, role="parent")
    child = PatientProfile(user_id=None, created_by_id=parent.id)
    db_session.add(child)
    db_session.flush()

    _assert_delete_refused(db_session, parent, "patient_profile_created_by_id_fkey")
    assert db_session.get(PatientProfile, child.id).created_by_id == parent.id


def test_deleting_the_owner_is_refused(db_session: Session):
    user = make_user(db_session)
    profile = PatientProfile(user_id=user.id)
    db_session.add(profile)
    db_session.flush()

    _assert_delete_refused(db_session, user, "patient_profile_user_id_fkey")
    assert db_session.get(PatientProfile, profile.id).user_id == user.id


# --- Stage 3: patient data references patient_profile.id --------------------


def _row_for(model, profile_id, member_id=None):
    now = datetime.now(UTC)
    return {
        GlucoseReading: lambda: GlucoseReading(
            profile_id=profile_id,
            client_uuid=uuid.uuid4(),
            value_mmol=5.5,
            measured_at=now,
        ),
        LogEntry: lambda: LogEntry(profile_id=profile_id, kind="meal"),
        RiskPrediction: lambda: RiskPrediction(
            profile_id=profile_id,
            night_date=date.today(),
            risk_level="low",
            model_version="test",
        ),
        CareLink: lambda: CareLink(
            profile_id=profile_id, member_id=member_id, role="parent"
        ),
        InviteCode: lambda: InviteCode(
            profile_id=profile_id,
            code=f"invite-{uuid.uuid4()}",
            for_role="parent",
            expires_at=now,
        ),
        Reminder: lambda: Reminder(
            profile_id=profile_id, kind="medication", time=time(8, 0)
        ),
    }[model]()


PROFILE_OWNED = [
    GlucoseReading,
    LogEntry,
    RiskPrediction,
    CareLink,
    InviteCode,
    Reminder,
]


@pytest.mark.parametrize("model", PROFILE_OWNED, ids=lambda m: m.__tablename__)
def test_profile_owned_rows_require_an_existing_profile(db_session: Session, model):
    member = make_user(db_session, role="parent")
    db_session.add(_row_for(model, uuid.uuid4(), member.id))

    with pytest.raises(IntegrityError, match=f"{model.__tablename__}_profile_id_fkey"):
        db_session.flush()
    db_session.rollback()


@pytest.mark.parametrize("model", PROFILE_OWNED, ids=lambda m: m.__tablename__)
def test_a_user_id_is_not_accepted_as_profile_id(db_session: Session, model):
    profile = make_profile(db_session)
    member = make_user(db_session, role="parent")
    db_session.add(_row_for(model, profile.user_id, member.id))

    with pytest.raises(IntegrityError, match=f"{model.__tablename__}_profile_id_fkey"):
        db_session.flush()
    db_session.rollback()


def test_reading_client_uuid_is_unique_per_profile(db_session: Session):
    first, second = make_profile(db_session), make_profile(db_session)
    client_uuid = uuid.uuid4()
    for profile in (first, second):
        db_session.add(
            GlucoseReading(
                profile_id=profile.id,
                client_uuid=client_uuid,
                value_mmol=5.5,
                measured_at=datetime.now(UTC),
            )
        )
    db_session.flush()  # same client_uuid on two profiles is fine

    db_session.add(
        GlucoseReading(
            profile_id=first.id,
            client_uuid=client_uuid,
            value_mmol=6.0,
            measured_at=datetime.now(UTC),
        )
    )
    with pytest.raises(IntegrityError, match="uq_glucose_reading_profile_client"):
        db_session.flush()
    db_session.rollback()


def test_one_care_link_per_profile_and_member(db_session: Session):
    profile = make_profile(db_session)
    other = make_profile(db_session)
    parent = make_user(db_session, role="parent")
    db_session.add_all(
        [
            CareLink(profile_id=profile.id, member_id=parent.id, role="parent"),
            CareLink(profile_id=other.id, member_id=parent.id, role="parent"),
        ]
    )
    db_session.flush()  # one parent linked to two children

    db_session.add(CareLink(profile_id=profile.id, member_id=parent.id, role="parent"))
    with pytest.raises(IntegrityError, match="uq_care_link_profile_member"):
        db_session.flush()
    db_session.rollback()


def test_profile_without_account_can_own_rows(db_session: Session):
    parent = make_user(db_session, role="parent")
    child = PatientProfile(user_id=None, created_by_id=parent.id)
    db_session.add(child)
    db_session.flush()
    for model in PROFILE_OWNED:
        db_session.add(_row_for(model, child.id, parent.id))
    db_session.flush()


@pytest.mark.parametrize("model", PROFILE_OWNED, ids=lambda m: m.__tablename__)
def test_a_profile_with_history_cannot_be_hard_deleted(db_session: Session, model):
    profile = make_profile(db_session)
    member = make_user(db_session, role="parent")
    row = _row_for(model, profile.id, member.id)
    db_session.add(row)
    db_session.flush()

    _assert_delete_refused(
        db_session, profile, f"{model.__tablename__}_profile_id_fkey"
    )
    assert db_session.get(model, row.id) is not None


def test_deleting_a_member_is_refused_and_keeps_the_link(db_session: Session):
    profile = make_profile(db_session)
    parent = make_user(db_session, role="parent")
    link = CareLink(profile_id=profile.id, member_id=parent.id, role="parent")
    db_session.add(link)
    db_session.flush()

    _assert_delete_refused(db_session, parent, "care_link_member_id_fkey")
    assert db_session.get(CareLink, link.id).status == "active"
