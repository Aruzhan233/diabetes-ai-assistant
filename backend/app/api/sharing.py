import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from app.api.dependencies import get_current_user, require_roles
from app.core.database import get_db
from app.models.audit_log import AuditLog
from app.models.care_link import CareLink
from app.models.invite_code import InviteCode
from app.models.user import DOCTOR_REJECTED, User
from app.services.guardianship import (
    InactiveAccountError,
    is_lock_failure,
    lock_active_user,
    lock_profile,
    minor_owner_would_lose_last_guardian,
    set_lock_timeout,
    would_lose_last_guardian,
)
from app.services.patient_profiles import (
    get_profile_for_user,
    profile_age,
)
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

router = APIRouter()


class InviteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    for_role: Literal["parent", "doctor"]


class InviteAccept(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=32, max_length=128)
    legal_representative_consent: bool = False


class LinkPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    visibility: Literal["alerts_only", "full"]


class LinkRead(BaseModel):
    """A care link as the API exposes it.

    ``patient_id`` and ``profile_id`` both carry the patient's PatientProfile
    id (``patient_id`` keeps its name for existing clients). Neither is a user
    id.
    """

    id: UUID
    patient_id: UUID
    profile_id: UUID
    member_id: UUID
    role: str
    visibility: str
    status: str
    legal_representative_consent: bool
    created_at: datetime
    revoked_at: datetime | None


class InviteCreated(BaseModel):
    code: str
    expires_at: datetime


def _link_reads(links: list[CareLink]) -> list[LinkRead]:
    return [
        LinkRead(
            id=link.id,
            patient_id=link.profile_id,
            profile_id=link.profile_id,
            member_id=link.member_id,
            role=link.role,
            visibility=link.visibility,
            status=link.status,
            legal_representative_consent=link.legal_representative_consent,
            created_at=link.created_at,
            revoked_at=link.revoked_at,
        )
        for link in links
    ]


def _invite_unavailable() -> HTTPException:
    return HTTPException(status_code=403, detail="Invitation is invalid or unavailable")


def _lock_actor(db: Session, actor: User) -> None:
    """Share-lock the acting account; refuse if it was deleted meanwhile."""
    try:
        lock_active_user(db, actor.id)
    except InactiveAccountError:
        db.rollback()
        raise HTTPException(
            status_code=401,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None


def _audit(
    db: Session,
    actor: User,
    action: str,
    target: UUID,
    details: dict | None = None,
) -> None:
    db.add(
        AuditLog(
            actor_id=actor.id,
            action=action,
            target_id=target,
            details=details or {},
        )
    )


@router.post("/invites", response_model=InviteCreated, status_code=201)
def create_invite(
    body: InviteCreate,
    actor: Annotated[User, Depends(require_roles("patient"))],
    db: Annotated[Session, Depends(get_db)],
) -> InviteCreated:
    _lock_actor(db, actor)
    owned = get_profile_for_user(db, actor.id)
    profile = lock_profile(db, owned.id) if owned is not None else None
    if profile is None or profile.user_id != actor.id:
        raise HTTPException(status_code=409, detail="Patient profile not found")

    raw = secrets.token_urlsafe(32)
    expires = datetime.now(UTC) + timedelta(hours=24)

    db.add(
        InviteCode(
            code=hashlib.sha256(raw.encode()).hexdigest(),
            profile_id=profile.id,
            for_role=body.for_role,
            expires_at=expires,
            used=False,
        )
    )

    _audit(
        db,
        actor,
        "sharing.invite_created",
        profile.id,
        {"role": body.for_role},
    )

    db.commit()

    return InviteCreated(code=raw, expires_at=expires)


@router.post("/invites/accept", response_model=LinkRead, status_code=201)
def accept_invite(
    body: InviteAccept,
    actor: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> LinkRead:
    digest = hashlib.sha256(body.code.encode()).hexdigest()
    now = datetime.now(UTC)

    # Lock order: account, profile, invite (as in account deletion).
    _lock_actor(db, actor)
    profile_id = db.scalar(
        select(InviteCode.profile_id).where(InviteCode.code == digest)
    )
    profile = lock_profile(db, profile_id) if profile_id is not None else None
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
        or actor.role not in {"parent", "doctor"}
        or actor.role != invite.for_role
        # Pending doctors may link (data stays blocked until verified);
        # rejected doctors may not form new links at all.
        or actor.doctor_verification_status == DOCTOR_REJECTED
    ):
        raise HTTPException(
            status_code=403,
            detail="Invitation is invalid or unavailable",
        )

    if body.legal_representative_consent and invite.for_role != "parent":
        raise HTTPException(
            status_code=422,
            detail="Consent applies only to parent links",
        )

    # A profile without an owner (its patient deleted their account) takes no
    # new links through old invitations.
    if profile is None or profile.user_id is None:
        raise _invite_unavailable()
    age = profile_age(profile)

    if (
        invite.for_role == "parent"
        and (age is None or age < 18)
        and not body.legal_representative_consent
    ):
        raise HTTPException(
            status_code=403,
            detail="Legal representative consent required",
        )

    existing = db.scalar(
        select(CareLink)
        .where(
            CareLink.profile_id == profile.id,
            CareLink.member_id == actor.id,
        )
        .with_for_update()
    )

    if existing is not None and existing.status == "active":
        raise HTTPException(
            status_code=403,
            detail="Invitation is invalid or unavailable",
        )

    changed = db.execute(
        update(InviteCode)
        .where(
            InviteCode.id == invite.id,
            InviteCode.used.is_(False),
            InviteCode.expires_at > now,
        )
        .values(used=True)
    )

    if changed.rowcount != 1:
        db.rollback()
        raise HTTPException(
            status_code=403,
            detail="Invitation is invalid or unavailable",
        )

    if existing is not None:
        link = existing
        link.role = invite.for_role
        link.visibility = "full"
        link.status = "active"
        link.revoked_at = None
        link.legal_representative_consent = body.legal_representative_consent

        audit_action = "sharing.link_reactivated"

    else:
        link = CareLink(
            profile_id=profile.id,
            member_id=actor.id,
            role=invite.for_role,
            visibility="full",
            status="active",
            legal_representative_consent=(body.legal_representative_consent),
        )

        db.add(link)
        audit_action = "sharing.invite_accepted"

    _audit(
        db,
        actor,
        audit_action,
        profile.id,
        {"role": invite.for_role},
    )

    try:
        db.commit()
        db.refresh(link)

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=403,
            detail="Invitation is invalid or unavailable",
        ) from None

    return _link_reads([link])[0]


@router.get("/links", response_model=list[LinkRead])
def list_links(
    actor: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[LinkRead]:
    conditions = [CareLink.member_id == actor.id]
    own_profile = get_profile_for_user(db, actor.id)
    if own_profile is not None:
        conditions.append(CareLink.profile_id == own_profile.id)
    links = db.scalars(
        select(CareLink).where(or_(*conditions)).order_by(CareLink.created_at.desc())
    ).all()
    return _link_reads(list(links))


@router.patch("/links/{link_id}", response_model=LinkRead)
def update_link(
    link_id: UUID,
    body: LinkPatch,
    actor: Annotated[User, Depends(require_roles("patient"))],
    db: Annotated[Session, Depends(get_db)],
) -> LinkRead:
    link = db.get(CareLink, link_id)
    profile = get_profile_for_user(db, actor.id)

    if (
        link is None
        or profile is None
        or link.profile_id != profile.id
        or link.status != "active"
    ):
        raise HTTPException(
            status_code=403,
            detail="Access denied",
        )

    previous_visibility = link.visibility
    link.visibility = body.visibility

    _audit(
        db,
        actor,
        "sharing.visibility_changed",
        profile.id,
        {
            "previous": previous_visibility,
            "current": body.visibility,
        },
    )

    db.commit()
    db.refresh(link)

    return _link_reads([link])[0]


@router.delete("/links/{link_id}", status_code=204)
def revoke_link(
    link_id: UUID,
    actor: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> None:
    denied = HTTPException(status_code=403, detail="Access denied")
    profile_id = db.scalar(select(CareLink.profile_id).where(CareLink.id == link_id))
    if profile_id is None:
        raise denied

    try:
        # Lock the profile before reading its links, so two guardians leaving
        # at once cannot both pass the last-guardian check.
        set_lock_timeout(db)
        profile = lock_profile(db, profile_id)
        link = db.scalar(
            select(CareLink)
            .where(CareLink.id == link_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        is_patient_owner = profile is not None and profile.user_id == actor.id
        if link is None or not (is_patient_owner or link.member_id == actor.id):
            raise denied
        if link.status != "active":
            return

        if would_lose_last_guardian(db, profile, link):
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "The last guardian of a patient profile without "
                    "an account cannot leave until another guardian is linked",
                    "profile_ids": [str(profile.id)],
                },
            )
        # D8: a minor patient may not remove their last guardian; they may
        # switch that link to alerts_only instead. The guardian themselves may
        # still leave, as they may delete their account (Stage 4).
        if is_patient_owner and minor_owner_would_lose_last_guardian(db, profile, link):
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "A patient under 18 cannot remove their last "
                    "guardian; the link can be changed to alerts only instead",
                    "profile_ids": [str(profile.id)],
                },
            )

        link.status = "revoked"
        link.revoked_at = datetime.now(UTC)
        _audit(
            db,
            actor,
            "sharing.revoked",
            link.profile_id,
            {"role": link.role},
        )
        db.commit()
    except DBAPIError as exc:
        db.rollback()
        if is_lock_failure(exc):
            raise HTTPException(
                status_code=503, detail="Please retry the request"
            ) from None
        raise
    except HTTPException:
        db.rollback()
        raise


@router.get("/me/access-history")
@router.get("/users/me/access-history", include_in_schema=False)
def access_history(
    actor: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[dict]:
    # Patient-targeted audit rows name the profile id; older rows may name the
    # patient's user id, so both are matched.
    targets = {actor.id}
    own_profile = get_profile_for_user(db, actor.id)
    if own_profile is not None:
        targets.add(own_profile.id)
    entries = db.scalars(
        select(AuditLog)
        .where(
            or_(
                AuditLog.actor_id == actor.id,
                AuditLog.target_id.in_(targets),
            ),
            AuditLog.action.like("medical.%")
            | AuditLog.action.like("health.%")
            | AuditLog.action.like("sharing.%"),
        )
        .order_by(AuditLog.at.desc())
        .limit(200)
    ).all()

    return [
        {
            "id": entry.id,
            "actor_id": entry.actor_id,
            "action": entry.action,
            "target_id": entry.target_id,
            "at": entry.at,
        }
        for entry in entries
    ]


@router.get("/admin/audit")
def admin_audit(
    actor: Annotated[User, Depends(require_roles("admin"))],
    db: Annotated[Session, Depends(get_db)],
) -> list[dict]:
    entries = db.scalars(select(AuditLog).order_by(AuditLog.at.desc()).limit(500)).all()

    return [
        {
            "id": entry.id,
            "actor_id": entry.actor_id,
            "action": entry.action,
            "target_id": entry.target_id,
            "at": entry.at,
        }
        for entry in entries
    ]
