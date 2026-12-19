"""Administrative operations: doctor verification and first-admin bootstrap.

Every state-changing action writes an AuditLog row in the same transaction as
the change, so an action is never recorded without happening or vice versa.
"""

from uuid import UUID

from app.core.security import hash_password
from app.models.audit_log import AuditLog
from app.models.user import (
    DOCTOR_PENDING_VERIFICATION,
    DOCTOR_REJECTED,
    DOCTOR_VERIFIED,
    User,
)
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

# Allowed transitions. Rejecting a VERIFIED doctor withdraws verification;
# verifying a REJECTED doctor reverses an earlier decision.
_ALLOWED_PREVIOUS = {
    DOCTOR_VERIFIED: {DOCTOR_PENDING_VERIFICATION, DOCTOR_REJECTED},
    DOCTOR_REJECTED: {DOCTOR_PENDING_VERIFICATION, DOCTOR_VERIFIED},
}
_ACTIONS = {
    DOCTOR_VERIFIED: "admin.doctor_verified",
    DOCTOR_REJECTED: "admin.doctor_rejected",
}

ADMIN_MIN_PASSWORD_LENGTH = 12


class DoctorNotFoundError(Exception):
    """Raised when the target user does not exist or is not a doctor."""


class InvalidDoctorTransitionError(Exception):
    """Raised when the requested status change is not allowed."""


class AdminAlreadyExistsError(Exception):
    """Raised when bootstrap would create a second admin without opting in."""


class BootstrapEmailInUseError(Exception):
    """Raised when the bootstrap email already belongs to an account."""


def list_doctors(db: Session, admin: User, status: str | None) -> list[User]:
    # Deleted doctors are anonymised placeholders, not verification candidates.
    query = select(User).where(User.role == "doctor", User.deleted_at.is_(None))
    if status is not None:
        query = query.where(User.doctor_verification_status == status)
    doctors = list(db.scalars(query.order_by(User.created_at)).all())
    # Viewing doctor identities is itself an administrative action.
    db.add(
        AuditLog(
            actor_id=admin.id,
            action="admin.doctors_listed",
            target_id=None,
            details={"status_filter": status, "count": len(doctors)},
        )
    )
    db.commit()
    return doctors


def set_doctor_verification(
    db: Session,
    admin: User,
    doctor_id: UUID,
    new_status: str,
    reason: str | None = None,
) -> User:
    if new_status not in _ALLOWED_PREVIOUS:
        raise ValueError("Unsupported target status")

    # Lock the row so two concurrent decisions cannot both succeed.
    doctor = db.scalar(select(User).where(User.id == doctor_id).with_for_update())
    if doctor is None or doctor.role != "doctor" or doctor.deleted_at is not None:
        db.rollback()
        raise DoctorNotFoundError
    previous = doctor.doctor_verification_status
    if previous not in _ALLOWED_PREVIOUS[new_status]:
        db.rollback()
        raise InvalidDoctorTransitionError

    doctor.doctor_verification_status = new_status
    details = {"previous": previous, "current": new_status}
    if reason:
        details["reason"] = reason
    db.add(
        AuditLog(
            actor_id=admin.id,
            action=_ACTIONS[new_status],
            target_id=doctor.id,
            details=details,
        )
    )
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(doctor)
    return doctor


def validate_admin_password(password: str) -> None:
    if len(password) < ADMIN_MIN_PASSWORD_LENGTH:
        raise ValueError(
            f"Admin password must be at least {ADMIN_MIN_PASSWORD_LENGTH} characters"
        )
    if len(password.encode("utf-8")) > 72:
        raise ValueError("Password exceeds bcrypt's 72-byte input limit")


def bootstrap_admin(
    db: Session,
    email: str,
    password: str,
    *,
    allow_additional: bool = False,
) -> User:
    """Create an admin account. Operator-only: never exposed over HTTP."""
    email = email.strip().lower()
    validate_admin_password(password)

    # Deleted admins are placeholders and do not count as existing admins.
    if not allow_additional and db.scalar(
        select(User.id).where(User.role == "admin", User.deleted_at.is_(None)).limit(1)
    ):
        raise AdminAlreadyExistsError
    if db.scalar(select(User.id).where(func.lower(User.email) == email)):
        raise BootstrapEmailInUseError

    admin = User(
        email=email,
        password_hash=hash_password(password),
        role="admin",
        language="ru",
    )
    try:
        db.add(admin)
        db.flush()
        db.add(
            AuditLog(
                actor_id=admin.id,
                action="admin.bootstrap_created",
                target_id=admin.id,
                details={"method": "cli", "additional": allow_additional},
            )
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise BootstrapEmailInUseError from exc
    except Exception:
        db.rollback()
        raise
    db.refresh(admin)
    return admin
