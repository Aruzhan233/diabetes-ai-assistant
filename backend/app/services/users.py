from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.patient_profile import PatientProfile
from app.models.user import User
from app.schemas.users import PatientProfilePatch


def get_patient_profile(db: Session, user_id: UUID) -> PatientProfile | None:
    return db.scalar(select(PatientProfile).where(PatientProfile.user_id == user_id))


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
