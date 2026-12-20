"""Delete a login account while keeping medical history (Stage 4).

Deleting an account turns the ``user`` row into an anonymised placeholder; it
never deletes the row, a PatientProfile, a medical record, a care link, an
alert delivery or an audit row. Everything happens in one transaction: on any
error nothing changes.

Steps:
1. The current password is checked (D4) before any lock is taken.
2. Locks: the account row (all active admin rows, in id order, for an admin),
   then every affected profile row in id order (see ``guardianship``).
3. Refusals, with nothing changed: the last active admin (D5,
   ``LastAdminError``); the last guardian of a profile without an owner (D7,
   ``LastGuardianError``).
4. Patient: the profile is detached (``user_id`` set to NULL) and kept.
   * Minor (under 18 or no date of birth): links of consented parents are
     preserved and the profile becomes guardian-managed (P2a). Every other
     link, including doctor links (P3), is revoked.
   * Adult, or a minor without a consented parent: every link is revoked (P5).
   * Unused invites are expired; their rows are kept (D3).
5. Parent or doctor: only links where this account is the member are revoked.
6. All device tokens of the account are deleted.
7. The account is anonymised (see ``ANONYMISED_FIELDS``) and audit rows are
   appended: ``sharing.revoked`` per link, ``profile.detached``,
   ``profile.guardian_managed`` and ``account.deleted``. Existing audit rows
   are never updated.
"""

from datetime import UTC, datetime

from app.core.security import verify_password
from app.models.audit_log import AuditLog
from app.models.care_link import CareLink
from app.models.device_token import DeviceToken
from app.models.invite_code import InviteCode
from app.models.patient_profile import PatientProfile
from app.models.user import User, deleted_account_email
from app.services.guardianship import (
    InactiveAccountError,
    LastGuardianError,
    LockUnavailableError,
    guardian_links,
    is_lock_failure,
    is_minor,
    lock_profiles,
    set_lock_timeout,
    would_lose_last_guardian,
)
from sqlalchemy import delete, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

DELETION_REASON = "account_deleted"
DEFAULT_LANGUAGE = "ru"

# Every column of ``user`` and what deletion does with it.
ANONYMISED_FIELDS = {
    "email": "replaced by deleted-<id>@deleted.invalid (personal data)",
    "password_hash": "set to NULL (credential)",
    "language": "reset to the default (personal preference)",
}
RETAINED_FIELDS = {
    "id": "referenced by audit_log, care_link, alert_delivery and "
    "patient_profile.created_by_id; must stay valid",
    "role": "needed to interpret audit history and by ck_user_role",
    "doctor_verification_status": "required for doctors by "
    "ck_user_doctor_verification_status; records the last admin decision",
    "created_at": "technical account lifetime, needed to read audit history",
    "deleted_at": "set to the deletion time; marks the placeholder",
}

__all__ = [
    "InactiveAccountError",
    "InvalidPasswordError",
    "LastAdminError",
    "LastGuardianError",
    "LockUnavailableError",
    "delete_account",
]


class InvalidPasswordError(Exception):
    """The re-entered current password is wrong."""


class LastAdminError(Exception):
    """Deleting this account would leave no active administrator."""


def _audit(
    db: Session, actor_id, action: str, target_id, details: dict | None = None
) -> None:
    db.add(
        AuditLog(actor_id=actor_id, action=action, target_id=target_id, details=details)
    )


def _lock_account(db: Session, user: User) -> User:
    """Lock the account row; for an admin, lock all active admin rows in id order."""
    if user.role == "admin":
        admins = list(
            db.scalars(
                select(User)
                .where(User.role == "admin", User.deleted_at.is_(None))
                .order_by(User.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            ).all()
        )
        account = next((admin for admin in admins if admin.id == user.id), None)
        if account is None:
            raise InactiveAccountError
        if len(admins) < 2:
            raise LastAdminError
        return account

    account = db.scalar(
        select(User)
        .where(User.id == user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if account is None or account.deleted_at is not None:
        raise InactiveAccountError
    return account


def _revoke(db: Session, account: User, links: list[CareLink], now: datetime) -> None:
    for link in links:
        link.status = "revoked"
        link.revoked_at = now
        _audit(
            db,
            account.id,
            "sharing.revoked",
            link.profile_id,
            {"role": link.role, "reason": DELETION_REASON, "link_id": str(link.id)},
        )


def _active_links(db: Session, condition) -> list[CareLink]:
    return list(
        db.scalars(
            select(CareLink)
            .where(condition, CareLink.status == "active")
            .order_by(CareLink.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).all()
    )


def delete_account(db: Session, user: User, password: str) -> None:
    """Delete ``user``'s account as described in the module docstring."""
    if user.deleted_at is not None or user.password_hash is None:
        raise InactiveAccountError
    expected_hash = user.password_hash
    if not verify_password(password, expected_hash):
        raise InvalidPasswordError

    try:
        set_lock_timeout(db)
        account = _lock_account(db, user)
        if account.password_hash != expected_hash:
            raise InvalidPasswordError
        now = datetime.now(UTC)

        # Every profile this deletion can change, locked before links are read.
        own_profile_id = db.scalar(
            select(PatientProfile.id).where(PatientProfile.user_id == account.id)
        )
        member_profile_ids = db.scalars(
            select(CareLink.profile_id).where(
                CareLink.member_id == account.id, CareLink.status == "active"
            )
        ).all()
        locked = lock_profiles(
            db, [*member_profile_ids, *([own_profile_id] if own_profile_id else [])]
        )
        profiles = {profile.id: profile for profile in locked}

        # Links where this account is the member (parent or doctor), re-read
        # under the locks so a concurrent change committed meanwhile is seen.
        member_links = _active_links(db, CareLink.member_id == account.id)
        missing = {link.profile_id for link in member_links} - profiles.keys()
        if missing:
            # Cannot normally happen: new links need a share lock on this
            # account row, which we hold. Lock them anyway rather than skip.
            profiles.update({p.id: p for p in lock_profiles(db, missing)})
        blocked = [
            link.profile_id
            for link in member_links
            if would_lose_last_guardian(db, profiles[link.profile_id], link)
        ]
        if blocked:
            raise LastGuardianError(blocked)

        preserved_ids: set = set()
        links_revoked = 0
        invites_expired = 0
        own_profile = profiles.get(own_profile_id) if own_profile_id else None
        if own_profile is not None and own_profile.user_id == account.id:
            # The patient's own profile: keep it, detach it from the account.
            own_links = _active_links(db, CareLink.profile_id == own_profile.id)
            if is_minor(own_profile):
                preserved_ids = {link.id for link in guardian_links(db, own_profile.id)}
            to_revoke = [link for link in own_links if link.id not in preserved_ids]
            _revoke(db, account, to_revoke, now)
            links_revoked += len(to_revoke)

            own_profile.user_id = None
            invites_expired = db.execute(
                update(InviteCode)
                .where(
                    InviteCode.profile_id == own_profile.id,
                    InviteCode.used.is_(False),
                    InviteCode.expires_at > now,
                )
                .values(expires_at=now)
            ).rowcount
            _audit(
                db,
                account.id,
                "profile.detached",
                own_profile.id,
                {
                    "reason": DELETION_REASON,
                    "guardian_managed": bool(preserved_ids),
                    "invites_expired": invites_expired,
                },
            )
            if preserved_ids:
                _audit(
                    db,
                    account.id,
                    "profile.guardian_managed",
                    own_profile.id,
                    {"guardian_links": len(preserved_ids)},
                )

        # Generic step: this account's own member links. Preserved guardian
        # links belong to other members and are excluded explicitly.
        to_revoke = [
            link
            for link in member_links
            if link.id not in preserved_ids and link.status == "active"
        ]
        if any(link.member_id != account.id for link in to_revoke):
            raise RuntimeError("Refusing to revoke another member's link")
        _revoke(db, account, to_revoke, now)
        links_revoked += len(to_revoke)

        tokens_removed = db.execute(
            delete(DeviceToken).where(DeviceToken.user_id == account.id)
        ).rowcount

        account.email = deleted_account_email(account.id)
        account.password_hash = None
        account.language = DEFAULT_LANGUAGE
        account.deleted_at = now
        _audit(
            db,
            account.id,
            "account.deleted",
            account.id,
            {
                "role": account.role,
                "links_revoked": links_revoked,
                "guardian_links_preserved": len(preserved_ids),
                "device_tokens_removed": tokens_removed,
                "invites_expired": invites_expired,
                "profile_detached": own_profile is not None,
            },
        )
        db.commit()
    except DBAPIError as exc:
        db.rollback()
        if is_lock_failure(exc):
            raise LockUnavailableError from None
        raise
    except Exception:
        db.rollback()
        raise
