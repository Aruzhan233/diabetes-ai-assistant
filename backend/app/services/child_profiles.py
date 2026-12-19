"""Parent-created child profiles and parent management (Stage 5).

A *child profile* is a PatientProfile without a login account (``user_id``
NULL) that a parent created (``created_by_id`` = that parent). Its medical
history belongs to the profile id, never to the parent's user id.

Rules (decisions D1-D5):

* Only an active ``parent`` account creates a child profile. Creation adds the
  profile and the creator's CareLink (role parent, visibility full, active,
  legal-representative consent) in one transaction. No child account is
  created.
* The **primary parent** of a profile is derived, never stored: the profile has
  no owner account, ``created_by_id`` is the actor, the actor is an active
  parent account, and the actor's link to the profile is an active, consented
  parent link. If the creator's account is deleted or their link revoked, the
  profile has no primary parent; the role never passes to another parent.
* Only the primary parent edits the profile, and only while it has no owner
  account, with full visibility. Doctor-set fields are never editable here.
* Reading a profile goes through ``_check_access(resource="profile")``: an
  active link, consent when required and full visibility.
* Second-parent and doctor invitations to account-less profiles stay refused
  (D5, unchanged from Stage 4).

Locking follows ``app.services.guardianship``: account row, then profile row,
then link rows, with a bounded lock wait.
"""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.models.audit_log import AuditLog
from app.models.care_link import CareLink
from app.models.patient_profile import PatientProfile
from app.models.user import User
from app.schemas.children import ChildAccess, ChildProfileCreate, ChildProfilePatch
from app.services.guardianship import (
    InactiveAccountError,
    lock_active_user,
    lock_profile,
    parent_consent_required,
    set_lock_timeout,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

__all__ = [
    "ChildAccessDenied",
    "InactiveAccountError",
    "LinkedChild",
    "create_child_profile",
    "is_primary_parent",
    "link_access",
    "list_children",
    "update_child_profile",
]


class ChildAccessDenied(Exception):
    """The actor may not perform this operation on this profile."""


@dataclass(frozen=True)
class LinkedChild:
    profile: PatientProfile
    link: CareLink
    is_primary: bool
    access: ChildAccess


def link_access(profile: PatientProfile, link: CareLink) -> ChildAccess:
    """What an active parent link currently allows (same rule as data access)."""
    if parent_consent_required(profile) and not link.legal_representative_consent:
        return "consent_required"
    return "full" if link.visibility == "full" else "alerts_only"


def is_primary_parent(
    profile: PatientProfile, actor: User, link: CareLink | None
) -> bool:
    """D1: the creator of an account-less profile with an active consented link."""
    return (
        profile.user_id is None
        and profile.created_by_id == actor.id
        and actor.role == "parent"
        and actor.deleted_at is None
        and link is not None
        and link.profile_id == profile.id
        and link.member_id == actor.id
        and link.role == "parent"
        and link.status == "active"
        and link.legal_representative_consent
    )


def _audit(
    db: Session, actor: User, action: str, target: UUID, details: dict[str, Any]
) -> None:
    db.add(
        AuditLog(actor_id=actor.id, action=action, target_id=target, details=details)
    )


def create_child_profile(
    db: Session, actor: User, body: ChildProfileCreate
) -> LinkedChild:
    """Create an account-less child profile and the creator's consented link.

    Raises ``InactiveAccountError`` if the actor's account was deleted
    meanwhile. Lock failures surface as ``DBAPIError`` (see
    ``guardianship.is_lock_failure``). The transaction is rolled back on any
    error.
    """
    try:
        set_lock_timeout(db)
        # Share lock: serializes with a concurrent deletion of this account.
        if lock_active_user(db, actor.id).role != "parent":
            raise ChildAccessDenied

        fields = body.model_dump(exclude={"legal_representative_consent"})
        profile = PatientProfile(user_id=None, created_by_id=actor.id, **fields)
        db.add(profile)
        db.flush()

        link = CareLink(
            profile_id=profile.id,
            member_id=actor.id,
            role="parent",
            visibility="full",
            status="active",
            legal_representative_consent=True,
        )
        db.add(link)
        db.flush()

        # Audit details never carry the display name or medical values.
        _audit(
            db, actor, "profile.child_created", profile.id, {"relationship": "parent"}
        )
        _audit(db, actor, "sharing.link_created", profile.id, {"role": "parent"})
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(profile)
    db.refresh(link)
    return LinkedChild(profile=profile, link=link, is_primary=True, access="full")


def list_children(db: Session, actor: User) -> list[LinkedChild]:
    """Every profile the actor reaches through an active parent link."""
    rows = db.execute(
        select(CareLink, PatientProfile)
        .join(PatientProfile, PatientProfile.id == CareLink.profile_id)
        .where(
            CareLink.member_id == actor.id,
            CareLink.role == "parent",
            CareLink.status == "active",
        )
        .order_by(CareLink.created_at, PatientProfile.id)
    ).all()
    children: list[LinkedChild] = []
    for link, profile in rows:
        if profile.user_id is not None:
            # Same owner check as data access: a profile owned by anything
            # other than an active patient account is not reachable.
            owner = db.get(User, profile.user_id)
            if owner is None or owner.role != "patient" or owner.deleted_at is not None:
                continue
        children.append(
            LinkedChild(
                profile=profile,
                link=link,
                is_primary=is_primary_parent(profile, actor, link),
                access=link_access(profile, link),
            )
        )
    return children


def active_parent_link(db: Session, profile_id: UUID, actor: User) -> CareLink | None:
    return db.scalar(
        select(CareLink)
        .where(
            CareLink.profile_id == profile_id,
            CareLink.member_id == actor.id,
            CareLink.role == "parent",
            CareLink.status == "active",
        )
        .execution_options(populate_existing=True)
    )


def update_child_profile(
    db: Session, actor: User, profile_id: UUID, patch: ChildProfilePatch
) -> LinkedChild:
    """Apply a partial update as the primary parent (D4).

    Raises ``ChildAccessDenied`` (nothing changed) unless the actor is the
    primary parent of an account-less profile with full visibility.
    """
    try:
        set_lock_timeout(db)
        actor = lock_active_user(db, actor.id)
        profile = lock_profile(db, profile_id)
        if profile is None:
            raise ChildAccessDenied
        link = active_parent_link(db, profile.id, actor)
        if not is_primary_parent(profile, actor, link) or link.visibility != "full":
            raise ChildAccessDenied

        changes = patch.model_dump(exclude_unset=True)
        for field, value in changes.items():
            setattr(profile, field, value)
        if changes:
            # Field names only: never the values (medical or personal data).
            _audit(
                db,
                actor,
                "profile.updated",
                profile.id,
                {"fields": sorted(changes), "relationship": "parent"},
            )
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(profile)
    db.refresh(link)
    return LinkedChild(profile=profile, link=link, is_primary=True, access="full")
