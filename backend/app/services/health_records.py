"""Create, update and soft-delete health-log records with revision history (DIP-25).

Every change to a glucose reading or a log entry goes through this module, so
that each one leaves:

* one ``HealthRecordRevision`` row with full before/after snapshots (the
  medical revision store), and
* one metadata-only ``AuditLog`` row (``health.<reading|log>_<created|updated|
  deleted>``) naming the profile, record type, record id, revision id and the
  actor's relationship. No medical value is ever put into an audit row.

Authorization is the caller's job (``_check_health_write`` in
``app.api.dependencies``); the functions here take the authorized profile id
and refuse any record that does not belong to it. As defence in depth they
also refuse actors that may never change health records (doctors, admins and
deleted accounts).

Transactions: each operation runs in a SAVEPOINT. The record change, its
revision and its audit row are flushed together; if any of them fails, the
savepoint is rolled back and the exception propagates, so the record is left
exactly as it was. Nothing here commits: the caller commits once.

Concurrency: ``get_record_for_update`` locks the row (``SELECT ... FOR
UPDATE``), so two changes to the same record are serialised and each revision's
"before" is the state the change was applied to. There is no version check, so
a client editing from a stale copy still overwrites newer data (last write
wins).

Snapshots contain medical values: never log them, and never return them from
admin endpoints.
"""

from collections.abc import Mapping
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from app.models.audit_log import AuditLog
from app.models.glucose_reading import GlucoseReading
from app.models.health_record_revision import HealthRecordRevision
from app.models.log_entry import LogEntry
from app.models.patient_profile import PatientProfile
from app.models.user import User
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

RecordType = Literal["glucose_reading", "log_entry"]
HealthRecord = GlucoseReading | LogEntry

RECORD_MODELS: dict[str, type[HealthRecord]] = {
    "glucose_reading": GlucoseReading,
    "log_entry": LogEntry,
}
_AUDIT_NOUNS = {"glucose_reading": "reading", "log_entry": "log"}
_AUDIT_VERBS = {"create": "created", "update": "updated", "delete": "deleted"}

# Roles that may ever change health records; the authorization layer decides
# which patient or parent may change which profile.
WRITER_ROLES = frozenset({"patient", "parent"})

# Columns no ordinary update may change: identity, ownership, authorship and
# the soft-delete/update metadata this module maintains itself. client_uuid is
# the offline idempotency key of a reading; kind is the category of a log
# entry, whose details are validated against it.
PROTECTED_FIELDS = frozenset(
    {
        "id",
        "profile_id",
        "client_uuid",
        "kind",
        "created_at",
        "created_by_id",
        "updated_at",
        "deleted_at",
        "deleted_by_id",
    }
)


class HealthRecordError(Exception):
    """Base class for refused health-record operations."""


class HealthRecordPermissionError(HealthRecordError):
    """The actor may never change health records (doctor, admin, deleted)."""


class RecordNotFoundError(HealthRecordError):
    """No such active record in the authorized profile (or already deleted)."""


class RecordConsistencyError(HealthRecordError):
    """Record type, record id and profile id do not belong together."""


class ProtectedFieldError(HealthRecordError):
    """An update tried to change a protected or unknown field."""

    def __init__(self, fields: set[str]) -> None:
        self.fields = sorted(fields)
        super().__init__(f"Fields cannot be changed: {', '.join(self.fields)}")


class _NoChange(Exception):
    """Internal: an update changed no value; its savepoint is rolled back."""


def record_type_of(record: object) -> RecordType:
    for record_type, model in RECORD_MODELS.items():
        if type(record) is model:
            return record_type  # type: ignore[return-value]
    raise RecordConsistencyError("Not a health-log record")


def _json_value(value: Any) -> Any:
    if isinstance(value, UUID | Decimal):
        return str(value)
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_json_value(item) for item in value]
    return value


def snapshot(record: HealthRecord) -> dict[str, Any]:
    """Every column of ``record`` as JSON-compatible values (the full row)."""
    mapper = inspect(record).mapper
    return {
        attribute.key: _json_value(getattr(record, attribute.key))
        for attribute in mapper.column_attrs
    }


def get_record_for_update(
    db: Session, record_type: RecordType, record_id: UUID, profile_id: UUID
) -> HealthRecord:
    """Load and lock an active record of ``profile_id``.

    A record of another profile, a soft-deleted record and a missing record
    are all reported the same way, so ids of other profiles are not revealed.
    """
    model = RECORD_MODELS.get(record_type)
    if model is None:
        raise RecordConsistencyError("Unknown health record type")
    record = db.scalar(
        select(model)
        .where(
            model.id == record_id,
            model.profile_id == profile_id,
            model.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if record is None:
        raise RecordNotFoundError("Health record not found")
    return record


def create_record(
    db: Session, actor: User, profile_id: UUID, record: HealthRecord
) -> HealthRecord:
    """Insert a new record of ``profile_id`` entered by ``actor``.

    ``created_by_id`` is always the actor, whatever the caller set.
    """
    _check_writer(actor)
    record_type = record_type_of(record)
    if not inspect(record).transient:
        raise RecordConsistencyError("Only a new record can be created")
    if record.profile_id is None:
        record.profile_id = profile_id
    elif record.profile_id != profile_id:
        raise RecordConsistencyError("Record belongs to another profile")
    if record.deleted_at is not None or record.deleted_by_id is not None:
        raise RecordConsistencyError("A new record cannot be deleted")
    record.created_by_id = actor.id

    with db.begin_nested():
        db.add(record)
        db.flush()
        db.refresh(record)
        _record_history(db, actor, record_type, record, "create", None)
    return record


def update_record(
    db: Session,
    actor: User,
    profile_id: UUID,
    record: HealthRecord,
    changes: Mapping[str, Any],
) -> HealthRecord:
    """Apply ``changes`` to an active record of ``profile_id``.

    Load the record with ``get_record_for_update`` first. Returns the record
    unchanged, with no revision or audit row, if ``changes`` would not change
    any value.
    """
    _check_writer(actor)
    record_type = _check_existing(record, profile_id)
    columns = {attribute.key for attribute in inspect(record).mapper.column_attrs}
    refused = (set(changes) & PROTECTED_FIELDS) | (set(changes) - columns)
    if refused:
        raise ProtectedFieldError(refused)

    before = snapshot(record)
    try:
        # Any exception leaving this block rolls the savepoint back.
        with db.begin_nested():
            for key, value in changes.items():
                setattr(record, key, value)
            record.updated_at = datetime.now(UTC)
            db.flush()
            db.refresh(record)
            if _same_content(before, snapshot(record)):
                raise _NoChange
            _record_history(db, actor, record_type, record, "update", before)
    except _NoChange:
        # Nothing but updated_at would have changed: it was undone, and no
        # revision or audit row is written.
        db.refresh(record)
    return record


def soft_delete_record(
    db: Session, actor: User, profile_id: UUID, record: HealthRecord
) -> HealthRecord:
    """Mark an active record of ``profile_id`` as deleted by ``actor``.

    The row stays in the table; ordinary reads must filter
    ``deleted_at IS NULL``.
    """
    _check_writer(actor)
    record_type = _check_existing(record, profile_id)

    before = snapshot(record)
    with db.begin_nested():
        now = datetime.now(UTC)
        record.deleted_at = now
        record.deleted_by_id = actor.id
        record.updated_at = now
        db.flush()
        db.refresh(record)
        _record_history(db, actor, record_type, record, "delete", before)
    return record


def _check_writer(actor: User) -> None:
    if actor.deleted_at is not None or actor.role not in WRITER_ROLES:
        raise HealthRecordPermissionError("Actor may not change health records")


def _check_existing(record: HealthRecord, profile_id: UUID) -> RecordType:
    record_type = record_type_of(record)
    if not inspect(record).persistent:
        raise RecordConsistencyError("Record is not stored")
    if record.profile_id != profile_id:
        raise RecordConsistencyError("Record belongs to another profile")
    if record.deleted_at is not None:
        raise RecordNotFoundError("Health record not found")
    return record_type


def _same_content(before: dict[str, Any], after: dict[str, Any]) -> bool:
    return {k: v for k, v in before.items() if k != "updated_at"} == {
        k: v for k, v in after.items() if k != "updated_at"
    }


def _record_history(
    db: Session,
    actor: User,
    record_type: RecordType,
    record: HealthRecord,
    operation: Literal["create", "update", "delete"],
    before: dict[str, Any] | None,
) -> HealthRecordRevision:
    """Add the revision and the metadata-only audit row, then flush both."""
    if record_type_of(record) != record_type or record.id is None:
        raise RecordConsistencyError("Revision does not match its record")
    profile = db.get(PatientProfile, record.profile_id)
    if profile is None:
        raise RecordConsistencyError("Record profile does not exist")

    revision = HealthRecordRevision(
        record_type=record_type,
        record_id=record.id,
        profile_id=record.profile_id,
        operation=operation,
        actor_id=actor.id,
        before=before,
        after=snapshot(record),
        at=datetime.now(UTC),
    )
    db.add(revision)
    db.flush()
    db.add(
        AuditLog(
            actor_id=actor.id,
            action=f"health.{_AUDIT_NOUNS[record_type]}_{_AUDIT_VERBS[operation]}",
            target_id=profile.id,
            details={
                "record_type": record_type,
                "record_id": str(record.id),
                "revision_id": str(revision.id),
                "relationship": "self" if profile.user_id == actor.id else actor.role,
            },
        )
    )
    db.flush()
    return revision
