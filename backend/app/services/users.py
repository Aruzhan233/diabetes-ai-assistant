from uuid import UUID

from app.models.patient_profile import PatientProfile
from app.models.user import User
from app.schemas.users import PatientProfilePatch
from app.services.patient_profiles import get_profile_for_user
from sqlalchemy.orm import Session


def get_patient_profile(db: Session, user_id: UUID) -> PatientProfile | None:
    """Return the profile owned by this account (looked up by owner, not by key)."""
    return get_profile_for_user(db, user_id)


def update_patient_profile(
    db: Session,
    user: User,
    patch: PatientProfilePatch,
) -> PatientProfile | None:
    profile = get_patient_profile(db, user.id)
    if profile is None:
        return None

    changes = patch.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(profile, field, value)
        if field == "language":
            user.language = value

    try:
        db.commit()
        db.refresh(profile)
    except Exception:
        db.rollback()
        raise

    return profile


# Account deletion lives in app.services.account_deletion (Stage 4): it keeps
# the profile and history and anonymises the account instead of deleting rows.
