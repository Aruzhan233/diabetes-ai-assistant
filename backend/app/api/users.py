from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.users import PatientProfilePatch, PatientProfileRead, UserPublic
from app.services.users import get_patient_profile, update_patient_profile

router = APIRouter()


@router.get("/me", response_model=UserPublic)
def current_user(user: Annotated[User, Depends(get_current_user)]) -> User:
    return user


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
