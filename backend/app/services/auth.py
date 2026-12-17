from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import create_access_token, hash_password, verify_password
from app.models.patient_profile import PatientProfile
from app.models.user import User
from app.schemas.auth import RegisterRequest


class DuplicateEmailError(Exception):
    """Raised when an account already exists for the supplied email."""


def _find_user_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(func.lower(User.email) == email))


def register_user(db: Session, request: RegisterRequest) -> User:
    email = str(request.email).strip().lower()
    if _find_user_by_email(db, email) is not None:
        raise DuplicateEmailError

    profile_data = request.profile
    user = User(
        email=email,
        password_hash=hash_password(request.password),
        role="patient",
        language=profile_data.language,
    )

    try:
        db.add(user)
        db.flush()
        db.add(
            PatientProfile(
                user_id=user.id,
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


def authenticate_user(db: Session, email: str, password: str) -> User | None:
    user = _find_user_by_email(db, email.strip().lower())
    if user is None or not verify_password(password, user.password_hash):
        return None
    return user


def issue_access_token(user: User) -> str:
    return create_access_token(user.id, user.role)
