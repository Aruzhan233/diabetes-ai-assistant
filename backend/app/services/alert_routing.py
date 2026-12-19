"""Who receives real-time alerts for a patient profile.

No alert dispatcher exists yet. When one is built it must take its recipients
only from ``alert_recipients``, evaluated at send time, so that routing always
reflects the current, authorised state: deleted accounts, revoked links and
links without required consent never receive alerts.

Recipients:
* the profile's owner, if the profile has one and the account is not deleted;
* parents with an active link, whose account is not deleted, and who meet the
  same consent rule as data access: consent is required when the patient is a
  minor (under 18 or date of birth unknown) and always for a profile without
  an owner (guardian-managed). Both ``alerts_only`` and ``full`` visibility
  receive alerts.

Doctors are never real-time recipients (FR-12, decision P8): they see urgent
events in their reports instead.
"""

from app.models.care_link import CareLink
from app.models.patient_profile import PatientProfile
from app.models.user import User
from app.services.guardianship import parent_consent_required
from sqlalchemy import select
from sqlalchemy.orm import Session


def alert_recipients(db: Session, profile: PatientProfile) -> list[User]:
    """Return the accounts that may receive real-time alerts for ``profile``."""
    recipients: list[User] = []

    if profile.user_id is not None:
        owner = db.get(User, profile.user_id)
        if owner is not None and owner.deleted_at is None and owner.role == "patient":
            recipients.append(owner)

    consent_required = parent_consent_required(profile)
    rows = db.execute(
        select(CareLink, User)
        .join(User, User.id == CareLink.member_id)
        .where(
            CareLink.profile_id == profile.id,
            CareLink.status == "active",
            CareLink.role == "parent",
            User.role == "parent",
            User.deleted_at.is_(None),
        )
        .order_by(User.id)
    ).all()
    for link, member in rows:
        if consent_required and not link.legal_representative_consent:
            continue
        recipients.append(member)

    return recipients
