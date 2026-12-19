import hashlib
from datetime import UTC, datetime

from app.core.security import create_access_token, hash_password, verify_password
from app.models.audit_log import AuditLog
from app.models.care_link import CareLink
from app.models.invite_code import InviteCode
from app.models.patient_profile import PatientProfile
from app.models.user import User
from app.schemas.auth import InvitationRegisterRequest, RegisterRequest
from app.services.guardianship import lock_profile
from app.services.patient_profiles import profile_age
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


class DuplicateEmailError(Exception):
    """Raised when an account already exists for the supplied email."""


class InvalidInvitationError(Exception):
    """Raised when an invitation is missing, expired, or already consumed."""


class InvitationConsentRequiredError(Exception):
    """Raised when a parent invitation lacks required legal consent."""


class InvitationConsentNotApplicableError(Exception):
    """Raised when consent is supplied for a doctor invitation."""


def _find_user_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(func.lower(User.email) == email))


def register_user(db: Session, request: RegisterRequest) -> User:
    email = str(request.email).strip().lower()
    if _find_user_by_email(db, email) is not None:
        raise DuplicateEmailError

    profile_data = request.profile
    is_patient = request.role == "patient"
    # The role comes from a schema that only allows patient, parent or doctor.
    # A doctor's verification status is set server-side to PENDING_VERIFICATION
    # by the model default; clients cannot supply it (extra fields are rejected).
    user = User(
        email=email,
        password_hash=hash_password(request.password),
        role=request.role,
        language=(profile_data.language if is_patient else (request.language or "ru")),
    )

    try:
        db.add(user)
        db.flush()
        if is_patient:
            db.add(
                PatientProfile(
                    user_id=user.id,
                    created_by_id=user.id,
                    diabetes_type=profile_data.diabetes_type,
                    treatment_type=profile_data.treatment_type,
                    units=profile_data.units,
                    language=profile_data.language,
                    thresholds=profile_data.thresholds,
                    quiet_hours=profile_data.quiet_hours,
                    date_of_birth=profile_data.date_of_birth,
                )
            )
        db.commit()
        db.refresh(user)
    except IntegrityError as exc:
        db.rollback()
        if _find_user_by_email(db, email) is not None:
            raise DuplicateEmailError from exc
        raise
    except Exception:
        db.rollback()
        raise

    return user


def register_user_with_invitation(
    db: Session, request: InvitationRegisterRequest
) -> User:
    """Atomically create a care-team account and consume its invitation."""
    digest = hashlib.sha256(request.code.encode()).hexdigest()
    now = datetime.now(UTC)
    # Lock order: profile, then invite (as in account deletion), so this
    # cannot interleave with the patient's account deletion.
    profile_id = db.scalar(
        select(InviteCode.profile_id).where(InviteCode.code == digest)
    )
    if profile_id is None:
        raise InvalidInvitationError
    profile = lock_profile(db, profile_id)
    invite = db.scalar(
        select(InviteCode)
        .where(InviteCode.code == digest)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (
        invite is None
        or invite.used
        or invite.expires_at <= now
        or invite.for_role not in {"parent", "doctor"}
    ):
        raise InvalidInvitationError
    # A doctor created here starts PENDING_VERIFICATION (model default): the
    # CareLink is created, but grants no patient data until an admin verifies.

    if request.legal_representative_consent and invite.for_role != "parent":
        raise InvitationConsentNotApplicableError

    # A profile without an owner (its patient deleted their account) takes no
    # new links through old invitations.
    if profile is None or profile.user_id is None:
        raise InvalidInvitationError

    if invite.for_role == "parent" and not request.legal_representative_consent:
        age = profile_age(profile)
        if age is None or age < 18:
            raise InvitationConsentRequiredError

    email = str(request.email).strip().lower()
    if _find_user_by_email(db, email) is not None:
        raise DuplicateEmailError

    user = User(
        email=email,
        password_hash=hash_password(request.password),
        role=invite.for_role,
        language=request.language,
    )

    try:
        db.add(user)
        db.flush()

        consumed = db.execute(
            update(InviteCode)
            .where(
                InviteCode.id == invite.id,
                InviteCode.used.is_(False),
                InviteCode.expires_at > now,
            )
            .values(used=True)
        )
        if consumed.rowcount != 1:
            db.rollback()
            raise InvalidInvitationError

        db.add(
            CareLink(
                profile_id=profile.id,
                member_id=user.id,
                role=invite.for_role,
                visibility="full",
                status="active",
                legal_representative_consent=request.legal_representative_consent,
            )
        )
        db.add(
            AuditLog(
                actor_id=user.id,
                action="sharing.invite_accepted",
                target_id=profile.id,
                details={"role": invite.for_role},
            )
        )
        db.commit()
        db.refresh(user)
    except InvalidInvitationError:
        raise
    except IntegrityError as exc:
        db.rollback()
        if _find_user_by_email(db, email) is not None:
            raise DuplicateEmailError from exc
        raise InvalidInvitationError from None
    except Exception:
        db.rollback()
        raise

    return user


def authenticate_user(db: Session, email: str, password: str) -> User | None:
    user = _find_user_by_email(db, email.strip().lower())
    if user is None or user.deleted_at is not None or user.password_hash is None:
        return None
    if not verify_password(password, user.password_hash):
        return None
    return user


def issue_access_token(user: User) -> str:
    return create_access_token(user.id, user.role)
