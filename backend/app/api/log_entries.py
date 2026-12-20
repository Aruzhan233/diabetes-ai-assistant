"""Log entries API: meals, insulin, activity, symptoms, medication (DIP-25 Phase 4).

``patient_id`` in every path is a PatientProfile id. Reads use
``require_access("logs")`` (owner, consented full parent, verified doctor;
non-owner reads are audited as ``medical.read``). Writes use
``require_health_write("logs")`` (owner, or a consented full parent of a
minor; never doctors or admins). Every change goes through
``app.services.health_records``, which writes the revision and a
metadata-only ``health.log_*`` audit row in the same transaction.

``kind`` selects the schema of ``details`` (``app.schemas.log_entries``) and
never changes after creation. There is no client-side idempotency key for log
entries: the documented ``client_uuid`` requirement covers glucose readings
only. No dose is calculated or recommended anywhere here.

Nothing in this module logs request bodies or medical values, and validation
errors never echo them (``SafeValidationRoute`` and ``safe_errors``).
"""

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from app.api.dependencies import (
    PatientAccess,
    get_current_user,
    get_db,
    require_access,
    require_health_write,
)
from app.api.safe_validation import SafeValidationRoute, safe_errors
from app.models.log_entry import LogEntry
from app.models.user import User
from app.schemas.log_entries import (
    DETAILS_MODELS,
    LogEntryCreate,
    LogEntryPatch,
    LogEntryRead,
    LogKind,
)
from app.services.health_records import (
    RecordNotFoundError,
    create_record,
    get_record_for_update,
    soft_delete_record,
    update_record,
)
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import RootModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

router = APIRouter(route_class=SafeValidationRoute)
Db = Annotated[Session, Depends(get_db)]
Actor = Annotated[User, Depends(get_current_user)]
BASE = "/patients/{patient_id}/log-entries"


class LogEntryCreateBody(RootModel[LogEntryCreate]):
    """Request body of POST: one entry, its schema chosen by ``kind``."""


def _unprocessable(code: str, message: str) -> HTTPException:
    return HTTPException(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={"code": code, "message": message},
    )


def _not_found() -> HTTPException:
    return HTTPException(
        status.HTTP_404_NOT_FOUND,
        detail={"code": "log_entry_not_found", "message": "Log entry not found."},
    )


def _aware(name: str, value: datetime | None) -> datetime | None:
    if value is not None and (value.tzinfo is None or value.utcoffset() is None):
        raise _unprocessable("timezone_required", f"{name} must include a timezone.")
    return value


def _validated_details(kind: str, data: dict[str, Any]) -> dict[str, Any]:
    """Validate merged details against the kind's schema (422 on failure).

    Same format as every other validation error of this router
    (``safe_errors``): field location and error code, never the values.
    """
    try:
        details = DETAILS_MODELS[kind].model_validate(data)
    except ValidationError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=safe_errors(exc.errors(include_url=False), ("body", "details")),
        ) from None
    return details.model_dump(exclude_none=True)


@router.post(BASE, response_model=LogEntryRead, status_code=status.HTTP_201_CREATED)
def create_log_entry(
    body: LogEntryCreateBody,
    patient_id: UUID,
    access: Annotated[PatientAccess, Depends(require_health_write("logs"))],
    actor: Actor,
    db: Db,
):
    entry = body.root
    record = LogEntry(
        profile_id=access.profile.id,
        kind=entry.kind,
        at=entry.at,
        details=entry.details.model_dump(exclude_none=True),
    )
    create_record(db, actor, access.profile.id, record)
    db.commit()
    return record


@router.get(BASE, response_model=list[LogEntryRead])
def list_log_entries(
    patient_id: UUID,
    access: Annotated[PatientAccess, Depends(require_access("logs"))],
    db: Db,
    kind: LogKind | None = None,
    at_from: datetime | None = None,
    at_to: datetime | None = None,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    """Active entries, newest first (``at`` desc, then id desc).

    ``at_from`` and ``at_to`` are inclusive and need a timezone.
    """
    _aware("at_from", at_from)
    _aware("at_to", at_to)
    if at_from and at_to and at_from > at_to:
        raise _unprocessable("invalid_range", "at_from must not be after at_to.")
    query = select(LogEntry).where(
        LogEntry.profile_id == access.profile.id,
        LogEntry.deleted_at.is_(None),
    )
    if kind is not None:
        query = query.where(LogEntry.kind == kind)
    if at_from is not None:
        query = query.where(LogEntry.at >= at_from)
    if at_to is not None:
        query = query.where(LogEntry.at <= at_to)
    rows = db.scalars(
        query.order_by(LogEntry.at.desc(), LogEntry.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    db.commit()  # keeps the medical.read audit row of a non-owner read
    return rows


@router.get(BASE + "/{entry_id}", response_model=LogEntryRead)
def get_log_entry(
    patient_id: UUID,
    entry_id: UUID,
    access: Annotated[PatientAccess, Depends(require_access("logs"))],
    db: Db,
):
    record = db.scalar(
        select(LogEntry).where(
            LogEntry.id == entry_id,
            LogEntry.profile_id == access.profile.id,
            LogEntry.deleted_at.is_(None),
        )
    )
    if record is None:
        raise _not_found()
    db.commit()  # keeps the medical.read audit row of a non-owner read
    return record


@router.patch(BASE + "/{entry_id}", response_model=LogEntryRead)
def patch_log_entry(
    body: LogEntryPatch,
    patient_id: UUID,
    entry_id: UUID,
    access: Annotated[PatientAccess, Depends(require_health_write("logs"))],
    actor: Actor,
    db: Db,
):
    """Change ``at`` and/or some ``details`` fields; ``kind`` never changes."""
    fields = body.model_fields_set
    if "at" in fields and body.at is None:
        raise _unprocessable("field_required", "at cannot be null.")
    if "details" in fields and body.details is None:
        raise _unprocessable("field_required", "details cannot be null.")
    try:
        record = get_record_for_update(db, "log_entry", entry_id, access.profile.id)
    except RecordNotFoundError:
        raise _not_found() from None

    changes: dict[str, Any] = {}
    if "at" in fields:
        changes["at"] = body.at
    if "details" in fields:
        merged = dict(record.details) if isinstance(record.details, dict) else {}
        for key, value in body.details.items():
            if value is None:
                merged.pop(key, None)
            else:
                merged[key] = value
        changes["details"] = _validated_details(record.kind, merged)
    update_record(db, actor, access.profile.id, record, changes)
    db.commit()
    return record


@router.delete(BASE + "/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_log_entry(
    patient_id: UUID,
    entry_id: UUID,
    access: Annotated[PatientAccess, Depends(require_health_write("logs"))],
    actor: Actor,
    db: Db,
):
    """Soft delete: the row is kept and hidden from every read."""
    try:
        record = get_record_for_update(db, "log_entry", entry_id, access.profile.id)
    except RecordNotFoundError:
        raise _not_found() from None
    soft_delete_record(db, actor, access.profile.id, record)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
