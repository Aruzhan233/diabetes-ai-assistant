"""DIP-25 Phase 2: health-record authorization and the revision service.

* Read access to health records keeps using ``_check_access`` (DIP-24 rules).
* Write access uses ``_check_health_write``: the owner patient, or a consented
  parent with ``full`` visibility while the patient is a minor. Doctors,
  admins, alerts-only, revoked and unconsented links are refused.
* ``app.services.health_records`` writes one revision and one metadata-only
  audit row per change, atomically with the change.
"""

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
import test_account_deletion as td
from app.api.dependencies import (
    _check_health_write,
    require_health_write,
)
from app.models.audit_log import AuditLog
from app.models.care_link import CareLink
from app.models.glucose_reading import GlucoseReading
from app.models.health_record_revision import HealthRecordRevision
from app.models.log_entry import LogEntry
from app.models.user import DOCTOR_PENDING_VERIFICATION, User
from app.services import health_records
from app.services.health_records import (
    HealthRecordPermissionError,
    ProtectedFieldError,
    RecordConsistencyError,
    RecordNotFoundError,
    create_record,
    get_record_for_update,
    snapshot,
    soft_delete_record,
    update_record,
)
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

api_engine = td.api_engine
client = td.client
configured_jwt_secret = td.configured_jwt_secret
audit_trigger = td.audit_trigger

TODAY = date.today()
ADULT_DOB = td.ADULT_DOB
MINOR_DOB = td.MINOR_DOB
RESOURCES = ["glucose", "logs"]
GLUCOSE_VALUE = Decimal("7.25")


# --- helpers -----------------------------------------------------------------


def can_read(engine, actor_id: UUID, profile_id: UUID, resource: str) -> bool:
    return td.can_read(engine, actor_id, profile_id, resource)


def can_write(engine, actor_id: UUID, profile_id: UUID, resource: str) -> bool:
    with Session(engine) as db:
        actor = db.get(User, actor_id)
        try:
            _check_health_write(db, actor, profile_id, resource=resource)
        except HTTPException as exc:
            assert exc.status_code == 403
            return False
        finally:
            db.rollback()
        return True


def access(engine, actor_id: UUID, profile_id: UUID) -> tuple[bool, bool]:
    """(read, write) for both health resources; they must agree."""
    reads = {can_read(engine, actor_id, profile_id, r) for r in RESOURCES}
    writes = {can_write(engine, actor_id, profile_id, r) for r in RESOURCES}
    assert len(reads) == 1 and len(writes) == 1
    return reads.pop(), writes.pop()


def mark_deleted(engine, user_id: UUID) -> None:
    """Flag an account as deleted without touching its links (worst case)."""
    with engine.begin() as connection:
        connection.execute(
            text(
                'UPDATE "user" SET deleted_at = now(), password_hash = NULL, '
                "email = 'deleted-' || id::text || '@deleted.invalid' "
                "WHERE id = :id"
            ),
            {"id": user_id},
        )


def set_link(engine, link_id: UUID, **values) -> None:
    with Session(engine) as db:
        link = db.get(CareLink, link_id)
        for key, value in values.items():
            setattr(link, key, value)
        db.commit()


def minor_with_parent(engine, *, consent=True, visibility="full"):
    patient_id, profile_id = td.add_patient(engine, MINOR_DOB)
    parent_id = td.add_user(engine, "parent")
    link_id = td.add_link(
        engine, profile_id, parent_id, consent=consent, visibility=visibility
    )
    return patient_id, profile_id, parent_id, link_id


def new_record(model, **fields):
    if model is GlucoseReading:
        values = {
            "client_uuid": uuid4(),
            "value_mmol": GLUCOSE_VALUE,
            "tag": "before_meal",
            "measured_at": datetime(2026, 12, 1, 7, 30, tzinfo=UTC),
        }
    else:
        values = {
            "kind": "insulin",
            "value": "4 units",
            "details": {"units": 4},
            "at": datetime(2026, 12, 1, 7, 35, tzinfo=UTC),
        }
    values.update(fields)
    return model(**values)


def change_for(model) -> dict:
    if model is GlucoseReading:
        return {"value_mmol": Decimal("8.10"), "tag": "after_meal"}
    return {"value": "5 units", "details": {"units": 5}}


def record_type(model) -> str:
    return model.__tablename__


def noun(model) -> str:
    return "reading" if model is GlucoseReading else "log"


def revisions(db: Session, record_id: UUID) -> list[HealthRecordRevision]:
    return db.scalars(
        select(HealthRecordRevision)
        .where(HealthRecordRevision.record_id == record_id)
        .order_by(HealthRecordRevision.at)
    ).all()


def health_audit(db: Session) -> list[AuditLog]:
    return db.scalars(
        select(AuditLog).where(AuditLog.action.like("health.%")).order_by(AuditLog.at)
    ).all()


def count(db: Session, model) -> int:
    return db.scalar(select(func.count()).select_from(model))


# --- Authorization: read vs write --------------------------------------------


def test_patient_reads_and_writes_their_own_records(api_engine) -> None:
    for dob in (ADULT_DOB, MINOR_DOB, None):
        patient_id, profile_id = td.add_patient(api_engine, dob)
        assert access(api_engine, patient_id, profile_id) == (True, True)


def test_consented_full_parent_reads_and_writes_a_minors_records(api_engine) -> None:
    _, profile_id, parent_id, _ = minor_with_parent(api_engine)
    assert access(api_engine, parent_id, profile_id) == (True, True)


def test_guardian_writes_for_a_child_without_an_account(api_engine) -> None:
    parent_id = td.add_user(api_engine, "parent")
    child = td.add_ownerless_child(api_engine, parent_id)
    td.add_link(api_engine, child, parent_id, consent=True)
    assert access(api_engine, parent_id, child) == (True, True)


def test_unknown_birth_date_counts_as_minor_for_parent_writes(api_engine) -> None:
    _, profile_id = td.add_patient(api_engine, None)
    parent_id = td.add_user(api_engine, "parent")
    td.add_link(api_engine, profile_id, parent_id, consent=True)
    assert access(api_engine, parent_id, profile_id) == (True, True)


def test_alerts_only_parent_neither_reads_nor_writes(api_engine) -> None:
    _, profile_id, parent_id, _ = minor_with_parent(
        api_engine, visibility="alerts_only"
    )
    assert access(api_engine, parent_id, profile_id) == (False, False)
    # Alerts stay readable: the DIP-24 rule is unchanged.
    assert can_read(api_engine, parent_id, profile_id, "alerts")


@pytest.mark.parametrize("status", ["revoked"])
def test_revoked_link_grants_nothing(api_engine, status) -> None:
    _, profile_id, parent_id, link_id = minor_with_parent(api_engine)
    assert access(api_engine, parent_id, profile_id) == (True, True)
    set_link(api_engine, link_id, status=status)
    assert access(api_engine, parent_id, profile_id) == (False, False)


def test_parent_without_legal_consent_is_refused_for_a_minor(api_engine) -> None:
    _, profile_id, parent_id, _ = minor_with_parent(api_engine, consent=False)
    assert access(api_engine, parent_id, profile_id) == (False, False)


@pytest.mark.parametrize("consent", [False, True])
def test_parent_never_writes_an_adult_patients_records(api_engine, consent) -> None:
    # Full visibility is the adult's consent to share, not to have data
    # edited; no CareLink field records a write consent, so writes are refused.
    _, profile_id = td.add_patient(api_engine, ADULT_DOB)
    parent_id = td.add_user(api_engine, "parent")
    td.add_link(api_engine, profile_id, parent_id, consent=consent)
    assert access(api_engine, parent_id, profile_id) == (True, False)


def test_guardian_does_not_write_once_an_ownerless_profile_is_adult(
    api_engine,
) -> None:
    parent_id = td.add_user(api_engine, "parent")
    child = td.add_ownerless_child(api_engine, parent_id, dob=ADULT_DOB)
    td.add_link(api_engine, child, parent_id, consent=True)
    assert access(api_engine, parent_id, child) == (True, False)


def test_verified_doctor_reads_but_never_writes(api_engine) -> None:
    _, profile_id = td.add_patient(api_engine, ADULT_DOB)
    doctor_id = td.add_user(api_engine, "doctor")
    td.add_link(api_engine, profile_id, doctor_id, role="doctor")
    assert access(api_engine, doctor_id, profile_id) == (True, False)


def test_doctor_never_writes_even_with_a_consent_flag_on_a_minor(api_engine) -> None:
    # The API never sets legal consent on doctor links; even if a row carried
    # it, a doctor's link stays read-only.
    _, profile_id = td.add_patient(api_engine, MINOR_DOB)
    doctor_id = td.add_user(api_engine, "doctor")
    td.add_link(api_engine, profile_id, doctor_id, role="doctor", consent=True)
    assert access(api_engine, doctor_id, profile_id) == (True, False)


@pytest.mark.parametrize("status", [DOCTOR_PENDING_VERIFICATION, "REJECTED"])
def test_unverified_doctor_is_refused(api_engine, status) -> None:
    _, profile_id = td.add_patient(api_engine, ADULT_DOB)
    doctor_id = td.add_user(api_engine, "doctor", status=status)
    td.add_link(api_engine, profile_id, doctor_id, role="doctor")
    assert access(api_engine, doctor_id, profile_id) == (False, False)


def test_doctor_without_a_link_is_refused(api_engine) -> None:
    _, profile_id = td.add_patient(api_engine, ADULT_DOB)
    doctor_id = td.add_user(api_engine, "doctor")
    assert access(api_engine, doctor_id, profile_id) == (False, False)


def test_admin_gets_no_medical_access(api_engine) -> None:
    _, profile_id = td.add_patient(api_engine, MINOR_DOB)
    admin_id = td.add_user(api_engine, "admin")
    assert access(api_engine, admin_id, profile_id) == (False, False)


def test_unrelated_patient_and_unknown_profile_are_refused(api_engine) -> None:
    _, profile_id = td.add_patient(api_engine, ADULT_DOB)
    other_id, other_profile = td.add_patient(api_engine, ADULT_DOB)
    assert access(api_engine, other_id, profile_id) == (False, False)
    assert access(api_engine, other_id, uuid4()) == (False, False)
    assert access(api_engine, other_id, other_profile) == (True, True)


def test_deleted_accounts_are_refused(api_engine) -> None:
    _, profile_id, parent_id, _ = minor_with_parent(api_engine)
    mark_deleted(api_engine, parent_id)
    assert access(api_engine, parent_id, profile_id) == (False, False)

    owner_id, own_profile = td.add_patient(api_engine, ADULT_DOB)
    mark_deleted(api_engine, owner_id)
    assert access(api_engine, owner_id, own_profile) == (False, False)


def test_parent_is_refused_once_the_minor_owner_is_deleted_but_not_detached(
    api_engine,
) -> None:
    # Defensive: an owner flagged deleted (not yet detached) denies parents.
    patient_id, profile_id, parent_id, _ = minor_with_parent(api_engine)
    mark_deleted(api_engine, patient_id)
    assert access(api_engine, parent_id, profile_id) == (False, False)


def test_write_check_records_no_audit_row(api_engine) -> None:
    _, profile_id, parent_id, _ = minor_with_parent(api_engine)
    before = td.audit_rows(api_engine)
    with Session(api_engine) as db:
        _check_health_write(db, db.get(User, parent_id), profile_id, resource="glucose")
        db.commit()
    assert td.new_audit_actions(api_engine, before) == []


def test_write_dependency_rejects_unknown_resources() -> None:
    for resource in ("alerts", "risk", "profile", "everything"):
        with pytest.raises(ValueError):
            require_health_write(resource)


# --- Revision service ----------------------------------------------------------


@pytest.fixture
def minor(api_engine):
    """A minor patient with a consented full-access parent."""
    patient_id, profile_id, parent_id, _ = minor_with_parent(api_engine)
    return {"patient": patient_id, "profile": profile_id, "parent": parent_id}


@pytest.mark.parametrize("model", [GlucoseReading, LogEntry], ids=record_type)
def test_create_update_delete_each_write_one_revision(api_engine, minor, model):
    with Session(api_engine) as db:
        parent = db.get(User, minor["parent"])
        patient = db.get(User, minor["patient"])

        # A client-supplied author is ignored: the actor is the author.
        record = create_record(
            db, parent, minor["profile"], new_record(model, created_by_id=uuid4())
        )
        db.commit()
        record_id = record.id
        created = snapshot(record)
        assert record.created_by_id == parent.id

        locked = get_record_for_update(
            db, record_type(model), record_id, minor["profile"]
        )
        update_record(db, patient, minor["profile"], locked, change_for(model))
        db.commit()
        updated = snapshot(db.get(model, record_id))

        locked = get_record_for_update(
            db, record_type(model), record_id, minor["profile"]
        )
        soft_delete_record(db, parent, minor["profile"], locked)
        db.commit()

    with Session(api_engine) as db:
        stored = db.get(model, record_id)
        deleted = snapshot(stored)
        rows = revisions(db, record_id)

        assert [row.operation for row in rows] == ["create", "update", "delete"]
        for row in rows:
            assert row.record_type == record_type(model)
            assert row.record_id == record_id
            assert row.profile_id == minor["profile"]
            assert row.at is not None
        assert [row.actor_id for row in rows] == [
            minor["parent"],
            minor["patient"],
            minor["parent"],
        ]

        assert rows[0].before is None and rows[0].after == created
        assert rows[1].before == created and rows[1].after == updated
        assert rows[2].before == updated and rows[2].after == deleted

        # Soft delete keeps the row and records who deleted it.
        assert stored.deleted_at is not None
        assert stored.deleted_by_id == minor["parent"]
        assert deleted["deleted_by_id"] == str(minor["parent"])
        assert updated["updated_at"] > created["updated_at"]
        assert created["created_by_id"] == str(minor["parent"])

        actions = [row.action for row in health_audit(db)]
        assert actions == [
            f"health.{noun(model)}_created",
            f"health.{noun(model)}_updated",
            f"health.{noun(model)}_deleted",
        ]


def test_snapshots_hold_the_complete_stored_row(api_engine, minor) -> None:
    with Session(api_engine) as db:
        record = create_record(
            db,
            db.get(User, minor["patient"]),
            minor["profile"],
            new_record(GlucoseReading, context={"stress": True}),
        )
        db.commit()
        record_id = record.id

    with Session(api_engine) as db:
        stored = db.get(GlucoseReading, record_id)
        after = revisions(db, record_id)[0].after
        assert set(after) == {c.key for c in GlucoseReading.__table__.columns}
        assert after["value_mmol"] == "7.25"
        assert after["context"] == {"stress": True}
        assert after["profile_id"] == str(minor["profile"])
        assert after["measured_at"] == stored.measured_at.isoformat()
        assert after["deleted_at"] is None


def test_audit_rows_name_the_operation_but_hold_no_medical_values(
    api_engine, minor
) -> None:
    with Session(api_engine) as db:
        parent = db.get(User, minor["parent"])
        patient = db.get(User, minor["patient"])
        reading = create_record(
            db, parent, minor["profile"], new_record(GlucoseReading)
        )
        entry = create_record(db, patient, minor["profile"], new_record(LogEntry))
        db.commit()
        reading_id, entry_id = reading.id, entry.id

    with Session(api_engine) as db:
        rows = health_audit(db)
        assert [row.action for row in rows] == [
            "health.reading_created",
            "health.log_created",
        ]
        by_record = {row.details["record_id"]: row for row in rows}
        reading_row = by_record[str(reading_id)]
        entry_row = by_record[str(entry_id)]
        for row in rows:
            assert row.target_id == minor["profile"]
            assert set(row.details) == {
                "record_type",
                "record_id",
                "revision_id",
                "relationship",
            }
            text_form = json.dumps(row.details)
            for value in ("7.25", "before_meal", "insulin", "4 units", "units"):
                assert value not in text_form
        assert reading_row.actor_id == minor["parent"]
        assert reading_row.details["relationship"] == "parent"
        assert entry_row.details["relationship"] == "self"
        assert reading_row.details["revision_id"] == str(
            revisions(db, reading_id)[0].id
        )


def test_access_history_lists_health_events_without_values(
    client: TestClient, api_engine, minor
) -> None:
    with Session(api_engine) as db:
        create_record(
            db,
            db.get(User, minor["parent"]),
            minor["profile"],
            new_record(GlucoseReading),
        )
        db.commit()

    for user_id in (minor["patient"], minor["parent"]):
        response = client.get(
            "/api/v1/me/access-history",
            headers=td.auth(td.token(api_engine, user_id)),
        )
        assert response.status_code == 200
        events = [e for e in response.json() if e["action"].startswith("health.")]
        assert [e["action"] for e in events] == ["health.reading_created"]
        assert events[0]["actor_id"] == str(minor["parent"])
        assert set(events[0]) == {"id", "actor_id", "action", "target_id", "at"}
        assert "7.25" not in response.text

    admin_id = td.add_user(api_engine, "admin")
    response = client.get(
        "/api/v1/admin/audit", headers=td.auth(td.token(api_engine, admin_id))
    )
    assert response.status_code == 200
    assert "7.25" not in response.text and "before_meal" not in response.text
    assert all("details" not in entry for entry in response.json())


def test_an_update_without_a_real_change_records_nothing(api_engine, minor) -> None:
    with Session(api_engine) as db:
        patient = db.get(User, minor["patient"])
        record = create_record(
            db, patient, minor["profile"], new_record(GlucoseReading)
        )
        db.commit()
        record_id = record.id
        before = snapshot(record)

        locked = get_record_for_update(
            db, "glucose_reading", record_id, minor["profile"]
        )
        update_record(
            db, patient, minor["profile"], locked, {"value_mmol": GLUCOSE_VALUE}
        )
        db.commit()

    with Session(api_engine) as db:
        assert snapshot(db.get(GlucoseReading, record_id)) == before
        assert [row.operation for row in revisions(db, record_id)] == ["create"]
        assert len(health_audit(db)) == 1


@pytest.mark.parametrize(
    "field",
    [
        "id",
        "profile_id",
        "client_uuid",
        "created_at",
        "created_by_id",
        "updated_at",
        "deleted_at",
        "deleted_by_id",
        "no_such_column",
    ],
)
def test_protected_and_unknown_fields_cannot_be_updated(api_engine, minor, field):
    with Session(api_engine) as db:
        patient = db.get(User, minor["patient"])
        record = create_record(
            db, patient, minor["profile"], new_record(GlucoseReading)
        )
        db.commit()
        before = snapshot(record)

        with pytest.raises(ProtectedFieldError):
            update_record(db, patient, minor["profile"], record, {field: None})
        db.rollback()
        assert snapshot(db.get(GlucoseReading, record.id)) == before
        assert len(revisions(db, record.id)) == 1


def test_record_type_id_and_profile_must_agree(api_engine, minor) -> None:
    _, other_profile = td.add_patient(api_engine, ADULT_DOB)
    with Session(api_engine) as db:
        patient = db.get(User, minor["patient"])
        reading = create_record(
            db, patient, minor["profile"], new_record(GlucoseReading)
        )
        db.commit()

        # A record built for another profile is refused before anything is written.
        with pytest.raises(RecordConsistencyError):
            create_record(
                db,
                patient,
                minor["profile"],
                new_record(GlucoseReading, profile_id=other_profile),
            )
        # A stored record cannot be "created" again.
        with pytest.raises(RecordConsistencyError):
            create_record(db, patient, minor["profile"], reading)
        # An update or delete names the profile the record belongs to.
        with pytest.raises(RecordConsistencyError):
            update_record(db, patient, other_profile, reading, {"tag": "night"})
        with pytest.raises(RecordConsistencyError):
            soft_delete_record(db, patient, other_profile, reading)
        # Loading by id checks the profile and the record type.
        with pytest.raises(RecordNotFoundError):
            get_record_for_update(db, "glucose_reading", reading.id, other_profile)
        with pytest.raises(RecordNotFoundError):
            get_record_for_update(db, "log_entry", reading.id, minor["profile"])
        with pytest.raises(RecordConsistencyError):
            get_record_for_update(db, "risk_prediction", reading.id, minor["profile"])
        with pytest.raises(RecordConsistencyError):
            create_record(db, patient, minor["profile"], object())
        db.rollback()

        assert count(db, HealthRecordRevision) == 1
        assert count(db, GlucoseReading) == 1


def test_a_deleted_record_is_not_changed_again(api_engine, minor) -> None:
    with Session(api_engine) as db:
        patient = db.get(User, minor["patient"])
        record = create_record(db, patient, minor["profile"], new_record(LogEntry))
        soft_delete_record(db, patient, minor["profile"], record)
        db.commit()

        with pytest.raises(RecordNotFoundError):
            get_record_for_update(db, "log_entry", record.id, minor["profile"])
        with pytest.raises(RecordNotFoundError):
            update_record(db, patient, minor["profile"], record, {"value": "x"})
        with pytest.raises(RecordNotFoundError):
            soft_delete_record(db, patient, minor["profile"], record)
        db.rollback()
        assert len(revisions(db, record.id)) == 2


@pytest.mark.parametrize("role", ["doctor", "admin", "deleted"])
def test_service_refuses_actors_that_may_never_write(api_engine, minor, role):
    if role == "deleted":
        actor_id = td.add_user(api_engine, "parent")
        mark_deleted(api_engine, actor_id)
    else:
        actor_id = td.add_user(api_engine, role)
    with Session(api_engine) as db:
        patient = db.get(User, minor["patient"])
        record = create_record(
            db, patient, minor["profile"], new_record(GlucoseReading)
        )
        db.commit()

        actor = db.get(User, actor_id)
        with pytest.raises(HealthRecordPermissionError):
            create_record(db, actor, minor["profile"], new_record(GlucoseReading))
        with pytest.raises(HealthRecordPermissionError):
            update_record(db, actor, minor["profile"], record, {"tag": "night"})
        with pytest.raises(HealthRecordPermissionError):
            soft_delete_record(db, actor, minor["profile"], record)
        db.rollback()
        assert count(db, GlucoseReading) == 1
        assert count(db, HealthRecordRevision) == 1


# --- Atomicity -------------------------------------------------------------------


def _break_revisions(monkeypatch) -> None:
    """Make every revision insert violate a database check."""

    def invalid_revision(**fields):
        return HealthRecordRevision(**{**fields, "operation": "purge"})

    monkeypatch.setattr(health_records, "HealthRecordRevision", invalid_revision)


def _break_audit(monkeypatch) -> None:
    """Make every audit insert fail (action longer than the column)."""

    def invalid_audit(**fields):
        return AuditLog(**{**fields, "action": "health." + "x" * 200})

    monkeypatch.setattr(health_records, "AuditLog", invalid_audit)


@pytest.mark.parametrize("breaker", [_break_revisions, _break_audit])
@pytest.mark.parametrize("model", [GlucoseReading, LogEntry], ids=record_type)
def test_a_failed_revision_or_audit_rolls_the_change_back(
    api_engine, minor, monkeypatch, breaker, model
):
    with Session(api_engine) as db:
        patient = db.get(User, minor["patient"])
        kept = create_record(db, patient, minor["profile"], new_record(model))
        target = create_record(db, patient, minor["profile"], new_record(model))
        db.commit()
        kept_id, target_id = kept.id, target.id
        target_before = snapshot(target)
        rows_before = count(db, model)

        # An earlier change in the same transaction must survive the failures.
        update_record(db, patient, minor["profile"], kept, change_for(model))

        breaker(monkeypatch)
        with pytest.raises((IntegrityError, DBAPIError)):
            create_record(db, patient, minor["profile"], new_record(model))
        with pytest.raises((IntegrityError, DBAPIError)):
            update_record(db, patient, minor["profile"], target, change_for(model))
        with pytest.raises((IntegrityError, DBAPIError)):
            soft_delete_record(db, patient, minor["profile"], target)
        monkeypatch.undo()
        db.commit()

    with Session(api_engine) as db:
        assert count(db, model) == rows_before
        assert snapshot(db.get(model, target_id)) == target_before
        assert [row.operation for row in revisions(db, target_id)] == ["create"]
        assert [row.operation for row in revisions(db, kept_id)] == [
            "create",
            "update",
        ]
        assert len(health_audit(db)) == 3


def test_service_revisions_stay_append_only(api_engine, minor) -> None:
    with Session(api_engine) as db:
        record = create_record(
            db,
            db.get(User, minor["patient"]),
            minor["profile"],
            new_record(GlucoseReading),
        )
        db.commit()
        revision = revisions(db, record.id)[0]
        revision.after = {"tampered": True}
        with pytest.raises(DBAPIError, match="append-only"):
            db.flush()
        db.rollback()
        assert revisions(db, record.id)[0].after["value_mmol"] == "7.25"
