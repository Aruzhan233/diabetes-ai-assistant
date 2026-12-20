"""Admin-only endpoints for manual doctor verification (no admin panel in MVP)."""

from typing import Annotated, Literal
from uuid import UUID

from app.api.dependencies import require_roles
from app.core.database import get_db
from app.models.user import DOCTOR_REJECTED, DOCTOR_VERIFIED, User
from app.schemas.users import DoctorDecisionRequest, DoctorVerificationRead
from app.services.admin import (
    DoctorNotFoundError,
    InvalidDoctorTransitionError,
    list_doctors,
    set_doctor_verification,
)
from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

router = APIRouter()

AdminUser = Annotated[User, Depends(require_roles("admin"))]
DbSession = Annotated[Session, Depends(get_db)]


@router.get("/doctors", response_model=list[DoctorVerificationRead])
def admin_list_doctors(
    admin: AdminUser,
    db: DbSession,
    verification_status: Annotated[
        Literal["PENDING_VERIFICATION", "VERIFIED", "REJECTED"] | None,
        Query(alias="status"),
    ] = None,
) -> list[User]:
    return list_doctors(db, admin, verification_status)


def _decide(
    db: Session,
    admin: User,
    doctor_id: UUID,
    new_status: str,
    body: DoctorDecisionRequest | None,
) -> User:
    try:
        return set_doctor_verification(
            db, admin, doctor_id, new_status, body.reason if body else None
        )
    except DoctorNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Doctor not found"
        ) from None
    except InvalidDoctorTransitionError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Doctor is already in the requested state",
        ) from None


@router.post("/doctors/{doctor_id}/verify", response_model=DoctorVerificationRead)
def admin_verify_doctor(
    doctor_id: UUID,
    admin: AdminUser,
    db: DbSession,
    body: Annotated[DoctorDecisionRequest | None, Body()] = None,
) -> User:
    return _decide(db, admin, doctor_id, DOCTOR_VERIFIED, body)


@router.post("/doctors/{doctor_id}/reject", response_model=DoctorVerificationRead)
def admin_reject_doctor(
    doctor_id: UUID,
    admin: AdminUser,
    db: DbSession,
    body: Annotated[DoctorDecisionRequest | None, Body()] = None,
) -> User:
    return _decide(db, admin, doctor_id, DOCTOR_REJECTED, body)
