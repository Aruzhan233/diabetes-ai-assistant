"""Who counts as a patient's guardian, and the locks that protect that count.

A *guardian* of a profile is an active ``parent`` CareLink with legal
representative consent whose member account is not deleted (decision D7).

A profile without an owner account (``user_id`` NULL) can only be seen and
monitored through its guardians. Such a profile arises in Stage 4 when a minor
deletes their account while consented parents are linked: the profile becomes
guardian-managed. Every operation that could remove the last guardian of a
profile without an owner is refused with ``LastGuardianError``.

Concurrency rule: **lock the profile row (``lock_profiles``) before reading or
changing its links.** Lock order everywhere is: user rows, then profile rows in
id order, then invite or link rows. Under PostgreSQL's default READ COMMITTED
isolation each statement sees all data committed before it began, so a
transaction that obtains the profile lock after another one committed sees
that transaction's changes when it re-reads the links.
"""

from collections.abc import Iterable
from datetime import date
from uuid import UUID

from app.models.care_link import CareLink
from app.models.patient_profile import PatientProfile
from app.models.user import User
from app.services.patient_profiles import profile_age
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

# How long a guarded operation waits for a row lock before giving up (HTTP 503).
LOCK_TIMEOUT_MS = 5000

# SQLSTATEs for "lock not available" and "deadlock detected".
_LOCK_FAILURES = {"55P03", "40P01"}


class LastGuardianError(Exception):
    """The operation would leave a profile without an owner and without a guardian."""

    def __init__(self, profile_ids: Iterable[UUID]) -> None:
        self.profile_ids = sorted(profile_ids, key=str)
        super().__init__("Operation would leave a profile without a guardian")


class LockUnavailableError(Exception):
    """A row lock could not be obtained in time; nothing was changed."""


class InactiveAccountError(Exception):
    """The acting account no longer exists or has been deleted."""


def is_minor(profile: PatientProfile, today: date | None = None) -> bool:
    """Under 18, or no date of birth recorded (P4; same rule as parent consent)."""
    age = profile_age(profile, today)
    return age is None or age < 18


def parent_consent_required(profile: PatientProfile, today: date | None = None) -> bool:
    """Whether a parent link to ``profile`` needs legal-representative consent.

    Required for a minor (under 18 or date of birth unknown) and always for a
    profile without an owner account. The single rule used by data access,
    alert routing and the parent's child list.
    """
    return profile.user_id is None or is_minor(profile, today)


def set_lock_timeout(db: Session) -> None:
    """Bound lock waits for the rest of the current transaction."""
    db.execute(text(f"SET LOCAL lock_timeout = {int(LOCK_TIMEOUT_MS)}"))


def is_lock_failure(exc: DBAPIError) -> bool:
    return getattr(exc.orig, "sqlstate", None) in _LOCK_FAILURES


def lock_active_user(db: Session, user_id: UUID) -> User:
    """Share-lock an account row and confirm it is still active.

    Taken by operations that add links or invites, so they serialize with a
    concurrent deletion of the same account (which holds FOR UPDATE).
    """
    user = db.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    )
    if user is None or user.deleted_at is not None:
        raise InactiveAccountError
    return user


def lock_profiles(db: Session, profile_ids: Iterable[UUID]) -> list[PatientProfile]:
    """Lock profile rows FOR UPDATE in id order and return them freshly loaded."""
    ids = sorted(set(profile_ids), key=str)
    if not ids:
        return []
    return list(
        db.scalars(
            select(PatientProfile)
            .where(PatientProfile.id.in_(ids))
            .order_by(PatientProfile.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
    )


def lock_profile(db: Session, profile_id: UUID) -> PatientProfile | None:
    profiles = lock_profiles(db, [profile_id])
    return profiles[0] if profiles else None


def guardian_links(db: Session, profile_id: UUID) -> list[CareLink]:
    """Current guardian links of a profile (read fresh; lock the profile first)."""
    return list(
        db.scalars(
            select(CareLink)
            .join(User, User.id == CareLink.member_id)
            .where(
                CareLink.profile_id == profile_id,
                CareLink.status == "active",
                CareLink.role == "parent",
                CareLink.legal_representative_consent.is_(True),
                User.role == "parent",
                User.deleted_at.is_(None),
            )
            .order_by(CareLink.id)
            .execution_options(populate_existing=True)
        ).all()
    )


def is_guardian_link(link: CareLink) -> bool:
    return (
        link.status == "active"
        and link.role == "parent"
        and link.legal_representative_consent
    )


def other_guardian_count(db: Session, profile_id: UUID, leaving_member: UUID) -> int:
    return db.scalar(
        select(func.count())
        .select_from(CareLink)
        .join(User, User.id == CareLink.member_id)
        .where(
            CareLink.profile_id == profile_id,
            CareLink.member_id != leaving_member,
            CareLink.status == "active",
            CareLink.role == "parent",
            CareLink.legal_representative_consent.is_(True),
            User.role == "parent",
            User.deleted_at.is_(None),
        )
    )


def minor_owner_would_lose_last_guardian(
    db: Session, profile: PatientProfile, link: CareLink
) -> bool:
    """True if the minor owner of ``profile`` (locked) revoking ``link`` removes
    their last guardian (Stage 6, decision D8).

    Product safety policy pending supervisor, medical and legal review: while
    the owner is a minor (under 18 or date of birth unknown) they may switch
    their last guardian to ``alerts_only`` but not revoke the link. Applies to
    every minor patient account, claimed or registered normally.
    """
    if profile.user_id is None or not is_minor(profile):
        return False
    guardians = guardian_links(db, profile.id)
    return [guardian.id for guardian in guardians] == [link.id]


def would_lose_last_guardian(
    db: Session, profile: PatientProfile, link: CareLink
) -> bool:
    """True if ending ``link`` leaves ``profile`` (locked) with no owner and no guardian."""
    if profile.user_id is not None or not is_guardian_link(link):
        return False
    return other_guardian_count(db, profile.id, link.member_id) == 0
