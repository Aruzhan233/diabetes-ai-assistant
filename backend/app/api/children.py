"""Parent-managed child profiles (Stage 5).

Every route requires the ``parent`` role (checked against the database) and
names the profile only through the URL; the server keeps no "selected child"
state, so switching between children is just a different ``patient_id``.

An unknown profile, a profile without a link and another family's child all
return the same 403, so the API never reveals which profile ids exist.
"""

from typing import Annotated
from uuid import UUID

from app.api.dependencies import _check_access, require_roles
from app.core.database import get_db
from app.models.user import User
from app.schemas.children import (
    ChildProfileCreate,
    ChildProfilePatch,
    ChildProfileRead,
    ChildRelationship,
    ChildSummary,
    ClaimCodeCreated,
)
from app.services.child_profiles import (
    ChildAccessDenied,
    InactiveAccountError,
    LinkedChild,
    create_child_profile,
    is_primary_parent,
    link_access,
    list_children,
    update_child_profile,
)
from app.services.guardianship import is_lock_failure
from app.services.profile_claims import (
    ClaimAgeRequirementError,
    ClaimNotPermittedError,
    issue_claim_code,
    revoke_claim_code,
)
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

router = APIRouter()

ParentUser = Annotated[User, Depends(require_roles("parent"))]


def _denied() -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")


def _unauthenticated() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _retry() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Please retry the request",
    )


def _relationship(child: LinkedChild) -> ChildRelationship:
    return ChildRelationship(
        link_id=child.link.id,
        visibility=child.link.visibility,
        legal_representative_consent=child.link.legal_representative_consent,
        is_primary=child.is_primary,
        access=child.access,
    )


def _read(child: LinkedChild) -> ChildProfileRead:
    profile = child.profile
    return ChildProfileRead(
        profile_id=profile.id,
        display_name=profile.display_name,
        has_own_account=profile.user_id is not None,
        diabetes_type=profile.diabetes_type,
        treatment_type=profile.treatment_type,
        units=profile.units,
        language=profile.language,
        thresholds=profile.thresholds,
        quiet_hours=profile.quiet_hours,
        date_of_birth=profile.date_of_birth,
        relationship=_relationship(child),
    )


@router.post("", response_model=ChildProfileRead, status_code=status.HTTP_201_CREATED)
def create_child(
    body: ChildProfileCreate,
    actor: ParentUser,
    db: Annotated[Session, Depends(get_db)],
) -> ChildProfileRead:
    """Create a profile for a child without an account; the caller becomes its
    primary parent with a full, consented link."""
    try:
        child = create_child_profile(db, actor, body)
    except InactiveAccountError:
        raise _unauthenticated() from None
    except ChildAccessDenied:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions",
        ) from None
    except DBAPIError as exc:
        if is_lock_failure(exc):
            raise _retry() from None
        raise
    return _read(child)


@router.get("", response_model=list[ChildSummary])
def list_my_children(
    actor: ParentUser,
    db: Annotated[Session, Depends(get_db)],
) -> list[ChildSummary]:
    """Profiles reachable through the caller's active parent links, with the
    relationship and consent status of each. No medical fields."""
    return [
        ChildSummary(
            profile_id=child.profile.id,
            display_name=(
                None
                if child.access == "consent_required"
                else child.profile.display_name
            ),
            has_own_account=child.profile.user_id is not None,
            relationship=_relationship(child),
        )
        for child in list_children(db, actor)
    ]


@router.get("/{patient_id}", response_model=ChildProfileRead)
def read_child(
    patient_id: UUID,
    actor: ParentUser,
    db: Annotated[Session, Depends(get_db)],
) -> ChildProfileRead:
    """One linked profile. Requires an active link, consent when required and
    full visibility; the read is written to the audit log."""
    access = _check_access(db, actor, patient_id, resource="profile")
    link = access.link
    if link is None:  # pragma: no cover - parents never own a profile
        raise _denied()
    child = LinkedChild(
        profile=access.profile,
        link=link,
        is_primary=is_primary_parent(access.profile, actor, link),
        access=link_access(access.profile, link),
    )
    response = _read(child)
    db.commit()
    return response


@router.patch("/{patient_id}", response_model=ChildProfileRead)
def update_child(
    patient_id: UUID,
    patch: ChildProfilePatch,
    actor: ParentUser,
    db: Annotated[Session, Depends(get_db)],
) -> ChildProfileRead:
    """Edit a child's profile. Only the primary parent, only while the child has
    no account of their own."""
    try:
        child = update_child_profile(db, actor, patient_id, patch)
    except InactiveAccountError:
        raise _unauthenticated() from None
    except ChildAccessDenied:
        raise _denied() from None
    except DBAPIError as exc:
        if is_lock_failure(exc):
            raise _retry() from None
        raise
    return _read(child)


@router.post(
    "/{patient_id}/claim-code",
    response_model=ClaimCodeCreated,
    status_code=status.HTTP_201_CREATED,
)
def create_claim_code(
    patient_id: UUID,
    actor: ParentUser,
    db: Annotated[Session, Depends(get_db)],
) -> ClaimCodeCreated:
    """Issue a one-time code that lets the child register their own account and
    claim this profile (Stage 6). Replaces any active code. The plaintext code
    is returned only in this response."""
    try:
        issued = issue_claim_code(db, actor, patient_id)
    except InactiveAccountError:
        raise _unauthenticated() from None
    except ClaimNotPermittedError:
        raise _denied() from None
    except ClaimAgeRequirementError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A recorded date of birth and the minimum claim age are "
            "required before a claim code can be issued",
        ) from None
    except DBAPIError as exc:
        if is_lock_failure(exc):
            raise _retry() from None
        raise
    return ClaimCodeCreated(code=issued.code, expires_at=issued.expires_at)


@router.delete("/{patient_id}/claim-code", status_code=status.HTTP_204_NO_CONTENT)
def delete_claim_code(
    patient_id: UUID,
    actor: ParentUser,
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    """Revoke the profile's active claim code. Idempotent."""
    try:
        revoke_claim_code(db, actor, patient_id)
    except InactiveAccountError:
        raise _unauthenticated() from None
    except ClaimNotPermittedError:
        raise _denied() from None
    except DBAPIError as exc:
        if is_lock_failure(exc):
            raise _retry() from None
        raise
    return Response(status_code=status.HTTP_204_NO_CONTENT)
