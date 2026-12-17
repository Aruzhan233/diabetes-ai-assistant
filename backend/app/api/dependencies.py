from collections.abc import Callable
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import USER_ROLES, decode_access_token
from app.models.audit_log import AuditLog
from app.models.care_link import CareLink
from app.models.patient_profile import PatientProfile
from app.models.user import User

bearer_scheme = HTTPBearer(auto_error=False)
MedicalResource = Literal["alerts", "glucose", "logs", "risk"]
MEDICAL_RESOURCES = frozenset({"alerts", "glucose", "logs", "risk"})


def get_current_user(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme),
    ],
    db: Annotated[Session, Depends(get_db)],
) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise unauthorized

    try:
        claims = decode_access_token(credentials.credentials)
        user_id = UUID(claims["sub"])
    except (JWTError, KeyError, TypeError, ValueError):
        raise unauthorized from None

    user = db.get(User, user_id)
    if user is None:
        raise unauthorized
    return user


def require_roles(*roles: str) -> Callable[..., User]:
    if not roles or any(role not in USER_ROLES for role in roles):
        raise ValueError("At least one valid role is required")

    def dependency(user: Annotated[User, Depends(get_current_user)]) -> User:
        if user.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions",
            )
        return user

    return dependency


def require_access(resource: MedicalResource) -> Callable[..., CareLink | None]:
    """Build a FastAPI dependency for one medical resource type."""
    if resource not in MEDICAL_RESOURCES:
        raise ValueError("Unsupported medical resource")

    def dependency(
        patient_id: UUID,
        actor: Annotated[User, Depends(get_current_user)],
        db: Annotated[Session, Depends(get_db)],
    ) -> CareLink | None:
        return _check_access(db, actor, patient_id, resource=resource)

    return dependency


def _check_access(
    db: Session,
    actor: User,
    patient_id: UUID,
    *,
    resource: MedicalResource,
    action: str = "medical.read",
) -> CareLink | None:
    """Authorize a medical resource using current database state.

    Successful cross-user reads enqueue an audit row in the caller's current
    transaction. The endpoint must commit that transaction after the read;
    this function flushes to surface audit failures but never commits the
    endpoint's transaction itself.
    """
    if resource not in MEDICAL_RESOURCES:
        raise HTTPException(status_code=403, detail="Access denied")
    if actor.id == patient_id and actor.role == "patient":
        return None
    patient = db.get(User, patient_id)
    if patient is None or patient.role != "patient":
        raise HTTPException(status_code=403, detail="Access denied")
    link = db.scalar(
        select(CareLink).where(
            CareLink.patient_id == patient_id,
            CareLink.member_id == actor.id,
            CareLink.status == "active",
        )
    )
    if link is None or actor.role != link.role:
        raise HTTPException(status_code=403, detail="Access denied")
    if link.role == "parent":
        profile = db.get(PatientProfile, patient_id)
        if profile is None or profile.date_of_birth is None:
            if not link.legal_representative_consent:
                raise HTTPException(status_code=403, detail="Access denied")
        else:
            today = date.today()
            age = (
                today.year
                - profile.date_of_birth.year
                - (
                    (today.month, today.day)
                    < (profile.date_of_birth.month, profile.date_of_birth.day)
                )
            )
            if age < 18 and not link.legal_representative_consent:
                raise HTTPException(status_code=403, detail="Access denied")
    if link.visibility == "alerts_only" and resource != "alerts":
        raise HTTPException(status_code=403, detail="Access denied")
    db.add(
        AuditLog(
            actor_id=actor.id,
            action=action,
            target_id=patient_id,
            details={"resource": resource, "relationship": link.role},
        )
    )
    db.flush()
    return link
