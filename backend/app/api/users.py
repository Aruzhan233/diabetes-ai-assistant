import json
from typing import Annotated

from app.api.dependencies import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.users import PatientProfilePatch, PatientProfileRead, UserPublic
from app.services.data_export import export_user_data
from app.services.users import (
    delete_user_account,
    get_patient_profile,
    update_patient_profile,
)
from fastapi import APIRouter, Depends, HTTPException, Response, status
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
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    delete_user_account(db, user)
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
