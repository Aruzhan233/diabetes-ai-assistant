"""Patient account claiming (Stage 6).

A child whose profile a parent created (``user_id`` NULL) registers their own
patient account with a one-time claim code. The new account becomes the owner
of the *existing* profile: the profile id, ``created_by_id`` and every medical
record stay unchanged, and no second profile is created.

Rules (decisions D1-D11):

* The code is 256 bits from ``secrets``; only its SHA-256 hash is stored and the
  plaintext is returned once, to the issuer. The code alone identifies the
  profile: the claimant never names a profile or user id.
* Who may issue (and revoke): the primary parent of an account-less profile;
  or, for a guardian-managed profile without a primary parent, a guardian
  with full visibility. Always an active parent account with an active,
  consented, full-visibility link. Adult profiles without a guardian are
  unclaimable.
* Age: a recorded date of birth and at least ``settings.CLAIM_MIN_AGE`` (a
  temporary product rule pending legal review in Kazakhstan, not a legal
  threshold). No maximum age.
* Lifetime ``settings.CLAIM_CODE_TTL_HOURS``; one-time use; at most one active
  code per profile (issuing revokes the previous one).
* Redemption re-checks every condition under locks: the code is unused,
  unrevoked and unexpired; the profile still has no owner; the issuer is
  still entitled to issue; the age rule still holds. Every failure is the same
  ``InvalidClaimError`` so the API reveals nothing.
* Parent links are left unchanged by a claim (D7). The parent stops being
  primary because the profile now has an owner (D9).

Lock order, as everywhere since Stage 4: account rows, then profile rows, then
claim-code rows, with the bounded lock wait of ``guardianship``.
"""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.core.config import settings
from app.core.security import hash_password
from app.models.audit_log import AuditLog
from app.models.care_link import CareLink
from app.models.patient_profile import PatientProfile
from app.models.profile_claim_code import ProfileClaimCode
from app.models.user import User
from app.schemas.auth import ClaimRegisterRequest
from app.services.auth import DuplicateEmailError, _find_user_by_email
from app.services.child_profiles import active_parent_link, is_primary_parent
from app.services.guardianship import (
    InactiveAccountError,
    guardian_links,
    lock_active_user,
    lock_profile,
    set_lock_timeout,
)
from app.services.patient_profiles import profile_age
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

CODE_BYTES = 32  # 256 bits of randomness


class ClaimNotPermittedError(Exception):
    """The actor may not issue or revoke a claim code for this profile."""


class ClaimAgeRequirementError(Exception):
    """The profile's date of birth is missing or below the minimum claim age."""


class InvalidClaimError(Exception):
    """The claim code cannot be redeemed (any reason; deliberately unspecific)."""


@dataclass(frozen=True)
class IssuedClaimCode:
    code: str
    expires_at: datetime


def hash_claim_code(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def meets_claim_age(profile: PatientProfile) -> bool:
    """A recorded date of birth and at least CLAIM_MIN_AGE (product rule, D6)."""
    age = profile_age(profile)
    return age is not None and age >= settings.CLAIM_MIN_AGE


def has_primary_parent(db: Session, profile: PatientProfile) -> bool:
    """Whether the profile's creator currently qualifies as its primary parent."""
    if profile.user_id is not None or profile.created_by_id is None:
        return False
    creator = db.get(User, profile.created_by_id)
    if creator is None:
        return False
    return is_primary_parent(
        profile, creator, active_parent_link(db, profile.id, creator)
    )


def may_issue_claim_code(
    db: Session, profile: PatientProfile, actor: User, link: CareLink | None
) -> bool:
    """D3: who may issue or revoke a claim code for ``profile`` (read fresh).

    The actor must hold an active, consented, full-visibility parent link to
    an account-less profile and be either its primary parent or, when the
    profile has no primary parent, one of its guardians.
    """
    if (
        profile.user_id is not None
        or actor.role != "parent"
        or actor.deleted_at is not None
        or link is None
        or link.member_id != actor.id
        or link.profile_id != profile.id
        or link.visibility != "full"
    ):
        return False
    if is_primary_parent(profile, actor, link):
        return True
    if has_primary_parent(db, profile):
        return False
    return any(guardian.id == link.id for guardian in guardian_links(db, profile.id))


def _audit(
    db: Session, actor_id: UUID, action: str, target: UUID, details: dict
) -> None:
    # Details never carry a code, a code hash or medical values.
    db.add(
        AuditLog(actor_id=actor_id, action=action, target_id=target, details=details)
    )


def _active_codes(db: Session, profile_id: UUID) -> list[ProfileClaimCode]:
    return list(
        db.scalars(
            select(ProfileClaimCode)
            .where(
                ProfileClaimCode.profile_id == profile_id,
                ProfileClaimCode.used_at.is_(None),
                ProfileClaimCode.revoked_at.is_(None),
            )
            .order_by(ProfileClaimCode.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
    )


def _revoke_codes(
    db: Session, actor: User, codes: list[ProfileClaimCode], now: datetime, reason: str
) -> None:
    for code in codes:
        code.revoked_at = now
        _audit(
            db,
            actor.id,
            "profile.claim_code_revoked",
            code.profile_id,
            {"claim_code_id": str(code.id), "reason": reason},
        )


def _lock_issuer_and_profile(
    db: Session, actor: User, profile_id: UUID
) -> tuple[User, PatientProfile]:
    """Lock account then profile and re-check issuing rights on fresh state."""
    actor = lock_active_user(db, actor.id)
    profile = lock_profile(db, profile_id)
    if profile is None:
        raise ClaimNotPermittedError
    link = active_parent_link(db, profile.id, actor)
    if not may_issue_claim_code(db, profile, actor, link):
        raise ClaimNotPermittedError
    return actor, profile


def issue_claim_code(db: Session, actor: User, profile_id: UUID) -> IssuedClaimCode:
    """Issue a new code for ``profile_id``, revoking any active one (D4).

    Raises ``ClaimNotPermittedError``, ``ClaimAgeRequirementError`` or
    ``InactiveAccountError``; lock failures surface as ``DBAPIError``. Nothing
    is changed on any error.
    """
    try:
        set_lock_timeout(db)
        actor, profile = _lock_issuer_and_profile(db, actor, profile_id)
        if not meets_claim_age(profile):
            raise ClaimAgeRequirementError

        now = datetime.now(UTC)
        _revoke_codes(db, actor, _active_codes(db, profile.id), now, "replaced")
        db.flush()

        raw = secrets.token_urlsafe(CODE_BYTES)
        expires_at = now + timedelta(hours=settings.CLAIM_CODE_TTL_HOURS)
        code = ProfileClaimCode(
            profile_id=profile.id,
            code_hash=hash_claim_code(raw),
            issued_by_id=actor.id,
            created_at=now,
            expires_at=expires_at,
        )
        db.add(code)
        db.flush()
        _audit(
            db,
            actor.id,
            "profile.claim_code_issued",
            profile.id,
            {"claim_code_id": str(code.id), "expires_at": expires_at.isoformat()},
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return IssuedClaimCode(code=raw, expires_at=expires_at)


def revoke_claim_code(db: Session, actor: User, profile_id: UUID) -> int:
    """Revoke the profile's active code, if any. Idempotent; returns the count.

    Same rights as issuing, without the age rule, so an issuer can always
    withdraw a code (for example after correcting the date of birth).
    """
    try:
        set_lock_timeout(db)
        actor, profile = _lock_issuer_and_profile(db, actor, profile_id)
        codes = _active_codes(db, profile.id)
        _revoke_codes(db, actor, codes, datetime.now(UTC), "revoked_by_issuer")
        db.commit()
    except Exception:
        db.rollback()
        raise
    return len(codes)


def register_user_with_claim(db: Session, request: ClaimRegisterRequest) -> User:
    """Create a patient account that becomes the owner of the claimed profile.

    One transaction: create the account, attach it to the existing profile
    (conditional on ``user_id IS NULL``), mark the code used, audit, commit.
    Raises ``InvalidClaimError`` for every unusable code, ``DuplicateEmailError``
    for a taken email (checked only after the code is valid); lock failures
    surface as ``DBAPIError``. Nothing is changed on any error.
    """
    digest = hash_claim_code(request.code)
    email = str(request.email).strip().lower()
    try:
        located = db.execute(
            select(ProfileClaimCode.issued_by_id, ProfileClaimCode.profile_id).where(
                ProfileClaimCode.code_hash == digest
            )
        ).first()
        if located is None:
            raise InvalidClaimError
        issuer_id, profile_id = located

        set_lock_timeout(db)
        # Lock order: issuer account (share), profile, claim code.
        try:
            issuer = lock_active_user(db, issuer_id)
        except InactiveAccountError:
            raise InvalidClaimError from None
        profile = lock_profile(db, profile_id)
        code = db.scalar(
            select(ProfileClaimCode)
            .where(ProfileClaimCode.code_hash == digest)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        now = datetime.now(UTC)
        if (
            profile is None
            or code is None
            or code.used_at is not None
            or code.revoked_at is not None
            or code.expires_at <= now
            or profile.user_id is not None
            or not may_issue_claim_code(
                db, profile, issuer, active_parent_link(db, profile.id, issuer)
            )
            or not meets_claim_age(profile)
        ):
            raise InvalidClaimError

        if _find_user_by_email(db, email) is not None:
            raise DuplicateEmailError

        user = User(
            email=email,
            password_hash=hash_password(request.password),
            role="patient",
            language=request.language,
        )
        db.add(user)
        db.flush()

        attached = db.execute(
            update(PatientProfile)
            .where(PatientProfile.id == profile.id, PatientProfile.user_id.is_(None))
            .values(user_id=user.id)
        )
        consumed = db.execute(
            update(ProfileClaimCode)
            .where(
                ProfileClaimCode.id == code.id,
                ProfileClaimCode.used_at.is_(None),
                ProfileClaimCode.revoked_at.is_(None),
                ProfileClaimCode.expires_at > now,
            )
            .values(used_at=now, used_by_id=user.id)
        )
        if attached.rowcount != 1 or consumed.rowcount != 1:
            raise InvalidClaimError

        _audit(
            db,
            user.id,
            "profile.claimed",
            profile.id,
            {"issued_by": str(issuer.id), "claim_code_id": str(code.id)},
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if _find_user_by_email(db, email) is not None:
            raise DuplicateEmailError from exc
        raise InvalidClaimError from None
    except Exception:
        db.rollback()
        raise
    db.refresh(user)
    return user
