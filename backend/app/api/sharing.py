import hashlib
import secrets
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user, require_roles
from app.core.database import get_db
from app.models.audit_log import AuditLog
from app.models.care_link import CareLink
from app.models.invite_code import InviteCode
from app.models.patient_profile import PatientProfile
from app.models.user import User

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
    id: UUID
    patient_id: UUID
    member_id: UUID
    role: str
    visibility: str
    status: str
    legal_representative_consent: bool
    created_at: datetime
    revoked_at: datetime | None

    model_config = ConfigDict(from_attributes=True)


class InviteCreated(BaseModel):
    code: str
    expires_at: datetime


def _age(profile: PatientProfile | None) -> int | None:
    if not profile or not profile.date_of_birth:
        return None

    today = date.today()
    dob = profile.date_of_birth

    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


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
    raw = secrets.token_urlsafe(32)
    expires = datetime.now(UTC) + timedelta(hours=24)

    db.add(
        InviteCode(
            code=hashlib.sha256(raw.encode()).hexdigest(),
            patient_id=actor.id,
            for_role=body.for_role,
            expires_at=expires,
            used=False,
        )
    )

    _audit(
        db,
        actor,
        "sharing.invite_created",
        actor.id,
        {"role": body.for_role},
    )

    db.commit()

    return InviteCreated(code=raw, expires_at=expires)


@router.post("/invites/accept", response_model=LinkRead, status_code=201)
def accept_invite(
    body: InviteAccept,
    actor: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> CareLink:
    digest = hashlib.sha256(body.code.encode()).hexdigest()
    now = datetime.now(UTC)

    invite = db.scalar(
        select(InviteCode).where(InviteCode.code == digest).with_for_update()
    )

    if (
        invite is None
        or invite.used
        or invite.expires_at <= now
        or actor.role not in {"parent", "doctor"}
        or actor.role != invite.for_role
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

    profile = db.get(PatientProfile, invite.patient_id)
    age = _age(profile)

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
            CareLink.patient_id == invite.patient_id,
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
            patient_id=invite.patient_id,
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
        invite.patient_id,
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

    return link


@router.get("/links", response_model=list[LinkRead])
def list_links(
    actor: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[CareLink]:
    return db.scalars(
        select(CareLink)
        .where(
            or_(
                CareLink.patient_id == actor.id,
                CareLink.member_id == actor.id,
            )
        )
        .order_by(CareLink.created_at.desc())
    ).all()


@router.patch("/links/{link_id}", response_model=LinkRead)
def update_link(
    link_id: UUID,
    body: LinkPatch,
    actor: Annotated[User, Depends(require_roles("patient"))],
    db: Annotated[Session, Depends(get_db)],
) -> CareLink:
    link = db.get(CareLink, link_id)

    if link is None or link.patient_id != actor.id or link.status != "active":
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
        actor.id,
        {
            "previous": previous_visibility,
            "current": body.visibility,
        },
    )

    db.commit()
    db.refresh(link)

    return link


@router.delete("/links/{link_id}", status_code=204)
def revoke_link(
    link_id: UUID,
    actor: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> None:
    link = db.get(CareLink, link_id)

    if link is None or actor.id not in {
        link.patient_id,
        link.member_id,
    }:
        raise HTTPException(
            status_code=403,
            detail="Access denied",
        )

    if link.status == "active":
        link.status = "revoked"
        link.revoked_at = datetime.now(UTC)

        _audit(
            db,
            actor,
            "sharing.revoked",
            link.patient_id,
            {"role": link.role},
        )

        db.commit()


@router.get("/me/access-history")
@router.get("/users/me/access-history", include_in_schema=False)
def access_history(
    actor: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> list[dict]:
    entries = db.scalars(
        select(AuditLog)
        .where(
            or_(
                AuditLog.actor_id == actor.id,
                AuditLog.target_id == actor.id,
            ),
            AuditLog.action.like("medical.%") | AuditLog.action.like("sharing.%"),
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
