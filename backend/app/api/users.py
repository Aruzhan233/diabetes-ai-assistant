import json
from typing import Annotated

from app.api.dependencies import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.users import (
    AccountDeletionRequest,
    PatientProfilePatch,
    PatientProfileRead,
    UserPublic,
)
from app.services.account_deletion import (
    InactiveAccountError,
    InvalidPasswordError,
    LastAdminError,
    LastGuardianError,
    LockUnavailableError,
    delete_account,
)
from app.services.data_export import export_user_data
from app.services.users import (
    get_patient_profile,
    update_patient_profile,
)
from fastapi import APIRouter, Body, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

router = APIRouter()


@router.get("/me/export", response_class=Response)
def export_current_user_data(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    export = export_user_data(db, user)
    filename = f"diabetes-data-export-{user.id}.json"
    return Response(
        content=json.dumps(export, ensure_ascii=False, allow_nan=False),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/me", response_model=UserPublic)
def current_user(user: Annotated[User, Depends(get_current_user)]) -> User:
    return user


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
def delete_current_user(
    body: Annotated[AccountDeletionRequest, Body()],
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    """Delete the caller's account; the medical profile and history are kept."""
    try:
        delete_account(db, user, body.password)
    except InvalidPasswordError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Password confirmation failed",
        ) from None
    except InactiveAccountError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None
    except LastAdminError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The last active administrator cannot be deleted",
        ) from None
    except LastGuardianError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "You are the only guardian of a patient profile "
                "without an account; link another guardian first",
                "profile_ids": [str(pid) for pid in exc.profile_ids],
            },
        ) from None
    except LockUnavailableError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Please retry the request",
        ) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me/profile", response_model=PatientProfileRead)
def current_user_profile(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> PatientProfileRead:
    profile = get_patient_profile(db, user.id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patient profile not found",
        )
    return profile


@router.patch("/me/profile", response_model=PatientProfileRead)
def update_current_user_profile(
    patch: PatientProfilePatch,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> PatientProfileRead:
    profile = update_patient_profile(db, user, patch)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patient profile not found",
        )
    return profile
