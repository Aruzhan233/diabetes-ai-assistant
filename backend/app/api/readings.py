"""Glucose readings API (DIP-25 Phase 3).

``patient_id`` in every path is a PatientProfile id. Reads use
``require_access("glucose")`` (owner, consented full parent, verified doctor;
non-owner reads are audited as ``medical.read``). Writes use
``require_health_write("glucose")`` (owner, or a consented full parent of a
minor; never doctors or admins). Every change goes through
``app.services.health_records``, which writes the revision and a
metadata-only ``health.reading_*`` audit row in the same transaction.

Values are stored in mmol/L with two decimals (ROUND_HALF_UP); mg/dL input
is converted with 18.0182 mg/dL per mmol/L. No classification ("level"),
alert or notification is produced here: that is DIP-26.

Nothing in this module logs request bodies or medical values, and request
validation errors never echo them (``SafeValidationRoute``).
"""

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any
from uuid import UUID

from app.api.dependencies import (
    PatientAccess,
    get_current_user,
    get_db,
    require_access,
    require_health_write,
)
from app.api.safe_validation import SafeValidationRoute
from app.models.glucose_reading import GlucoseReading
from app.models.user import User
from app.schemas.readings import (
    GlucoseReadingCreate,
    GlucoseReadingPatch,
    GlucoseReadingRead,
    ReadingContext,
)
from app.services.health_records import (
    RecordNotFoundError,
    create_record,
    get_record_for_update,
    soft_delete_record,
    update_record,
)
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

router = APIRouter(route_class=SafeValidationRoute)
Db = Annotated[Session, Depends(get_db)]
Actor = Annotated[User, Depends(get_current_user)]

MMOL_QUANTUM = Decimal("0.01")
MGDL_PER_MMOL = Decimal("18.0182")
MIN_MMOL = Decimal("1.10")
MAX_MMOL = Decimal("33.30")
# An mmol/L entry at or above this is far beyond any meter and is most likely
# a mg/dL value entered with the wrong unit.
MMOL_MIXUP_THRESHOLD = Decimal(40)
UNIQUE_CLIENT_UUID = "uq_glucose_reading_profile_client"
# Fields compared when the same client_uuid is sent again.
IDEMPOTENT_FIELDS = ("value_mmol", "tag", "context", "measured_at")


def _mmol(value: Decimal, unit: str) -> Decimal:
    result = value if unit == "mmol/L" else value / MGDL_PER_MMOL
    return result.quantize(MMOL_QUANTUM, rounding=ROUND_HALF_UP)


def _in_range(mmol: Decimal) -> bool:
    return MIN_MMOL <= mmol <= MAX_MMOL


def _unit_mixup() -> HTTPException:
    return HTTPException(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={
            "code": "likely_unit_mixup",
            "message": "Check the unit: this value looks like it was entered "
            "in the other unit.",
        },
    )


def _validate_value(value: Decimal, unit: str) -> Decimal:
    """Convert to mmol/L and check the meter range (1.1-33.3 mmol/L).

    A value that is impossible in its stated unit but plausible in the other
    one is reported as a likely unit mix-up rather than out of range.
    """
    mmol = _mmol(value, unit)
    if unit == "mmol/L" and value >= MMOL_MIXUP_THRESHOLD:
        if _in_range(_mmol(value, "mg/dL")):
            raise _unit_mixup()
    elif unit == "mg/dL" and not _in_range(mmol) and _in_range(_mmol(value, "mmol/L")):
        raise _unit_mixup()
    if not _in_range(mmol):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "glucose_out_of_range",
                "message": "Value must be between 1.1 and 33.3 mmol/L.",
            },
        )
    return mmol


def _context(value: ReadingContext | None) -> dict | None:
    """Stored context: only the flags that were sent; empty means none."""
    if value is None:
        return None
    flags = value.model_dump(exclude_none=True)
    return flags or None


def _payload(body: GlucoseReadingCreate) -> dict[str, Any]:
    return {
        "value_mmol": _validate_value(body.value, body.unit),
        "tag": body.tag,
        "context": _context(body.context),
        "measured_at": body.measured_at,
    }


def _matches(existing: GlucoseReading, normalized: dict[str, Any]) -> bool:
    return all(getattr(existing, key) == normalized[key] for key in IDEMPOTENT_FIELDS)


def _by_client_uuid(db: Session, profile_id: UUID, client_uuid: UUID):
    return db.scalar(
        select(GlucoseReading).where(
            GlucoseReading.profile_id == profile_id,
            GlucoseReading.client_uuid == client_uuid,
        )
    )


def _replay(existing: GlucoseReading, normalized: dict, response: Response):
    """Answer a resend of an existing client_uuid."""
    if existing.deleted_at is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "code": "reading_deleted",
                "message": "A reading with this client_uuid was deleted.",
            },
        )
    if not _matches(existing, normalized):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "code": "idempotency_conflict",
                "message": "This client_uuid was already used for a different reading.",
            },
        )
    response.status_code = status.HTTP_200_OK
    return existing


def _not_found() -> HTTPException:
    return HTTPException(
        status.HTTP_404_NOT_FOUND,
        detail={"code": "reading_not_found", "message": "Reading not found."},
    )


def _aware(name: str, value: datetime | None) -> datetime | None:
    if value is not None and (value.tzinfo is None or value.utcoffset() is None):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "timezone_required",
                "message": f"{name} must include a timezone.",
            },
        )
    return value


@router.post(
    "/patients/{patient_id}/readings",
    response_model=GlucoseReadingRead,
    status_code=status.HTTP_201_CREATED,
    responses={200: {"description": "Same client_uuid and payload: existing reading"}},
)
def create_reading(
    body: GlucoseReadingCreate,
    patient_id: UUID,
    response: Response,
    access: Annotated[PatientAccess, Depends(require_health_write("glucose"))],
    actor: Actor,
    db: Db,
):
    """Create a reading. Resending the same ``client_uuid`` with the same
    payload returns the existing reading (200); a different payload, or a
    reading that was deleted, is a 409."""
    profile_id = access.profile.id
    normalized = _payload(body)
    existing = _by_client_uuid(db, profile_id, body.client_uuid)
    if existing is not None:
        result = _replay(existing, normalized, response)
        db.commit()
        return result

    record = GlucoseReading(
        profile_id=profile_id, client_uuid=body.client_uuid, **normalized
    )
    try:
        create_record(db, actor, profile_id, record)
        db.commit()
    except IntegrityError as exc:
        # A concurrent request with the same client_uuid won the race.
        db.rollback()
        if UNIQUE_CLIENT_UUID not in str(exc.orig):
            raise
        existing = _by_client_uuid(db, profile_id, body.client_uuid)
        if existing is None:
            raise
        result = _replay(existing, normalized, response)
        db.commit()
        return result
    return record


@router.get("/patients/{patient_id}/readings", response_model=list[GlucoseReadingRead])
def list_readings(
    patient_id: UUID,
    access: Annotated[PatientAccess, Depends(require_access("glucose"))],
    db: Db,
    measured_from: datetime | None = None,
    measured_to: datetime | None = None,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    """Active readings, newest first (``measured_at`` desc, then id desc).

    ``measured_from`` and ``measured_to`` are inclusive and need a timezone.
    """
    _aware("measured_from", measured_from)
    _aware("measured_to", measured_to)
    if measured_from and measured_to and measured_from > measured_to:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "invalid_range",
                "message": "measured_from must not be after measured_to.",
            },
        )
    query = select(GlucoseReading).where(
        GlucoseReading.profile_id == access.profile.id,
        GlucoseReading.deleted_at.is_(None),
    )
    if measured_from is not None:
        query = query.where(GlucoseReading.measured_at >= measured_from)
    if measured_to is not None:
        query = query.where(GlucoseReading.measured_at <= measured_to)
    rows = db.scalars(
        query.order_by(GlucoseReading.measured_at.desc(), GlucoseReading.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    db.commit()  # keeps the medical.read audit row of a non-owner read
    return rows


@router.get(
    "/patients/{patient_id}/readings/{reading_id}",
    response_model=GlucoseReadingRead,
)
def get_reading(
    patient_id: UUID,
    reading_id: UUID,
    access: Annotated[PatientAccess, Depends(require_access("glucose"))],
    db: Db,
):
    record = db.scalar(
        select(GlucoseReading).where(
            GlucoseReading.id == reading_id,
            GlucoseReading.profile_id == access.profile.id,
            GlucoseReading.deleted_at.is_(None),
        )
    )
    if record is None:
        raise _not_found()
    db.commit()  # keeps the medical.read audit row of a non-owner read
    return record


@router.patch(
    "/patients/{patient_id}/readings/{reading_id}",
    response_model=GlucoseReadingRead,
)
def patch_reading(
    body: GlucoseReadingPatch,
    patient_id: UUID,
    reading_id: UUID,
    access: Annotated[PatientAccess, Depends(require_health_write("glucose"))],
    actor: Actor,
    db: Db,
):
    """Change value (with unit), tag, context or measured_at. ``tag`` and
    ``context`` can be cleared with null. The idempotency key cannot change."""
    changes: dict[str, Any] = {}
    fields = body.model_fields_set
    if "value" in fields:
        changes["value_mmol"] = _validate_value(body.value, body.unit)
    if "tag" in fields:
        changes["tag"] = body.tag
    if "context" in fields:
        changes["context"] = _context(body.context)
    if "measured_at" in fields:
        changes["measured_at"] = body.measured_at
    try:
        record = get_record_for_update(
            db, "glucose_reading", reading_id, access.profile.id
        )
    except RecordNotFoundError:
        raise _not_found() from None
    update_record(db, actor, access.profile.id, record, changes)
    db.commit()
    return record


@router.delete(
    "/patients/{patient_id}/readings/{reading_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_reading(
    patient_id: UUID,
    reading_id: UUID,
    access: Annotated[PatientAccess, Depends(require_health_write("glucose"))],
    actor: Actor,
    db: Db,
):
    """Soft delete: the row is kept and hidden from every read."""
    try:
        record = get_record_for_update(
            db, "glucose_reading", reading_id, access.profile.id
        )
    except RecordNotFoundError:
        raise _not_found() from None
    soft_delete_record(db, actor, access.profile.id, record)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
