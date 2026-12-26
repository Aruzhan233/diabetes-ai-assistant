from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from app.core.database import get_db
from app.core.security import USER_ROLES, decode_access_token
from app.models.audit_log import AuditLog
from app.models.care_link import CareLink
from app.models.patient_profile import PatientProfile
from app.models.user import DOCTOR_VERIFIED, User
from app.services.guardianship import is_minor, parent_consent_required
from app.services.patient_profiles import get_profile
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError
from sqlalchemy import select
from sqlalchemy.orm import Session

bearer_scheme = HTTPBearer(auto_error=False)
# "profile" is the patient profile itself (diabetes type, treatment, date of
# birth, thresholds, quiet hours). Like every resource except "alerts", it is
# full-history data: an alerts_only link never reaches it.
MedicalResource = Literal["alerts", "glucose", "logs", "risk", "profile"]
MEDICAL_RESOURCES = frozenset({"alerts", "glucose", "logs", "risk", "profile"})
# Health-log records (DIP-25): glucose readings and log entries. Reading them
# goes through require_access / _check_access; changing them through
# require_health_write / _check_health_write.
HealthResource = Literal["glucose", "logs"]
HEALTH_RESOURCES = frozenset({"glucose", "logs"})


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
    # A deleted account keeps its row as a placeholder; its tokens stop
    # working at once, even before they expire.
    if user is None or user.deleted_at is not None:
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


def require_verified_doctor(
    user: Annotated[User, Depends(require_roles("doctor"))],
) -> User:
    """Allow only doctors whose current database status is VERIFIED."""
    if user.doctor_verification_status != DOCTOR_VERIFIED:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Doctor verification required",
        )
    return user


@dataclass(frozen=True)
class PatientAccess:
    """A granted access to one patient profile.

    ``link`` is None when the patient is reading their own profile. Medical
    rows for this access are those with ``profile_id == profile.id``.
    """

    profile: PatientProfile
    link: CareLink | None


def require_access(resource: MedicalResource) -> Callable[..., PatientAccess]:
    """Build a FastAPI dependency for one medical resource type.

    The ``patient_id`` path parameter is a PatientProfile id.
    """
    if resource not in MEDICAL_RESOURCES:
        raise ValueError("Unsupported medical resource")

    def dependency(
        patient_id: UUID,
        actor: Annotated[User, Depends(get_current_user)],
        db: Annotated[Session, Depends(get_db)],
    ) -> PatientAccess:
        return _check_access(db, actor, patient_id, resource=resource)

    return dependency


def _check_access(
    db: Session,
    actor: User,
    profile_id: UUID,
    *,
    resource: MedicalResource,
    action: str = "medical.read",
) -> PatientAccess:
    """Authorize a medical resource of one PatientProfile using current DB state.

    ``profile_id`` is a PatientProfile id, never a user id. Successful reads of
    another person's profile enqueue an audit row (target = profile id) in the
    caller's current transaction. The endpoint must commit that transaction
    after the read; this function flushes to surface audit failures but never
    commits the endpoint's transaction itself.
    """
    denied = HTTPException(status_code=403, detail="Access denied")
    if resource not in MEDICAL_RESOURCES:
        raise denied
    # get_current_user already refuses deleted accounts; this keeps direct
    # callers safe too.
    if actor.deleted_at is not None:
        raise denied
    profile = get_profile(db, profile_id)
    if profile is None:
        raise denied
    if actor.role == "patient" and profile.user_id == actor.id:
        return PatientAccess(profile=profile, link=None)
    # Checked before any CareLink lookup, so an unverified or rejected doctor
    # gets nothing even through a link that is still active.
    if actor.role == "doctor" and actor.doctor_verification_status != DOCTOR_VERIFIED:
        raise denied
    ownerless = profile.user_id is None
    if ownerless:
        # A profile without an owner account (guardian-managed, Stage 4) is
        # open only to its guardians: parents with an active, consented link.
        if actor.role != "parent":
            raise denied
    else:
        owner = db.get(User, profile.user_id)
        if owner is None or owner.role != "patient" or owner.deleted_at is not None:
            raise denied
    link = db.scalar(
        select(CareLink).where(
            CareLink.profile_id == profile.id,
            CareLink.member_id == actor.id,
            CareLink.status == "active",
        )
    )
    if link is None or actor.role != link.role:
        raise denied
    if (
        link.role == "parent"
        and parent_consent_required(profile)
        and not link.legal_representative_consent
    ):
        raise denied
    if link.visibility == "alerts_only" and resource != "alerts":
        raise denied
    db.add(
        AuditLog(
            actor_id=actor.id,
            action=action,
            target_id=profile.id,
            details={"resource": resource, "relationship": link.role},
        )
    )
    db.flush()
    return PatientAccess(profile=profile, link=link)


def require_health_write(resource: HealthResource) -> Callable[..., PatientAccess]:
    """Build a FastAPI dependency that authorizes changing health-log records.

    The ``patient_id`` path parameter is a PatientProfile id.
    """
    if resource not in HEALTH_RESOURCES:
        raise ValueError("Unsupported health resource")

    def dependency(
        patient_id: UUID,
        actor: Annotated[User, Depends(get_current_user)],
        db: Annotated[Session, Depends(get_db)],
    ) -> PatientAccess:
        return _check_health_write(db, actor, patient_id, resource=resource)

    return dependency


def _check_health_write(
    db: Session,
    actor: User,
    profile_id: UUID,
    *,
    resource: HealthResource,
) -> PatientAccess:
    """Authorize creating, updating or deleting health-log records of a profile.

    Allowed:

    * the patient who owns the profile;
    * a parent with an active ``full`` link and legal-representative consent,
      only while the patient is a minor (under 18, or date of birth unknown:
      the same rule as ``parent_consent_required``).

    Everyone else is refused with the same 403: doctors (read-only by design),
    admins, ``alerts_only`` or revoked links, parents without consent, and
    parents of adult patients. A CareLink has no "write" consent of its own:
    ``full`` visibility is the patient's consent to *share* data, not to have
    it edited, so parents never write to an adult's records.

    The parent's link is read ``FOR SHARE``, so a concurrent revoke or
    visibility change waits until this transaction ends. No audit row is
    written here; the health-record service records the operation itself.
    """
    denied = HTTPException(status_code=403, detail="Access denied")
    if resource not in HEALTH_RESOURCES:
        raise denied
    if actor.deleted_at is not None:
        raise denied
    profile = get_profile(db, profile_id)
    if profile is None:
        raise denied
    if actor.role == "patient" and profile.user_id == actor.id:
        return PatientAccess(profile=profile, link=None)
    if actor.role != "parent":
        raise denied
    if profile.user_id is not None:
        owner = db.get(User, profile.user_id)
        if owner is None or owner.role != "patient" or owner.deleted_at is not None:
            raise denied
    if not is_minor(profile) or not parent_consent_required(profile):
        raise denied
    link = db.scalar(
        select(CareLink)
        .where(
            CareLink.profile_id == profile.id,
            CareLink.member_id == actor.id,
            CareLink.role == "parent",
            CareLink.status == "active",
        )
        .with_for_update(read=True)
    )
    if (
        link is None
        or link.visibility != "full"
        or not link.legal_representative_consent
    ):
        raise denied
    return PatientAccess(profile=profile, link=link)
