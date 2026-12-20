"""Resolve patient profiles independently of login accounts.

A PatientProfile has its own id. Its ``user_id`` names the account that owns
it, if any. Application code identifies a patient by profile id and must never
assume ``profile.id == user.id``: that holds only for profiles created before
migration b3e8d5f0c1a7.

Since migration c5f1a9e2d7b3, medical records, reminders, care links and
invite codes reference the profile directly through ``profile_id``.
"""

from datetime import date
from uuid import UUID

from app.models.patient_profile import PatientProfile
from sqlalchemy import select
from sqlalchemy.orm import Session


def get_profile(db: Session, profile_id: UUID) -> PatientProfile | None:
    """Return the profile with this profile id."""
    return db.get(PatientProfile, profile_id)


def get_profile_for_user(db: Session, user_id: UUID) -> PatientProfile | None:
    """Return the profile owned by this login account, if it has one."""
    return db.scalar(select(PatientProfile).where(PatientProfile.user_id == user_id))


def profile_age(
    profile: PatientProfile | None, today: date | None = None
) -> int | None:
    """Age in whole years from the profile's date of birth, or None if unknown."""
    if profile is None or profile.date_of_birth is None:
        return None
    today = today or date.today()
    dob = profile.date_of_birth
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
