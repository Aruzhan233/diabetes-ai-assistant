from typing import Annotated

from app.core.database import get_db
from app.schemas.auth import (
    ClaimRegisterRequest,
    InvitationRegisterRequest,
    LoginRequest,
    RegisterRequest,
    TokenResponse,
)
from app.schemas.users import UserPublic
from app.services.auth import (
    DuplicateEmailError,
    InvalidInvitationError,
    InvitationConsentNotApplicableError,
    InvitationConsentRequiredError,
    authenticate_user,
    issue_access_token,
    register_user,
    register_user_with_invitation,
)
from app.services.guardianship import is_lock_failure
from app.services.profile_claims import InvalidClaimError, register_user_with_claim
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

router = APIRouter()


@router.post(
    "/register",
    response_model=UserPublic,
    status_code=status.HTTP_201_CREATED,
)
def registration(
    request: RegisterRequest,
    db: Annotated[Session, Depends(get_db)],
) -> UserPublic:
    try:
        user = register_user(db, request)
    except DuplicateEmailError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        ) from None
    return user


@router.post(
    "/register-with-invitation",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
)
def invitation_registration(
    request: InvitationRegisterRequest,
    db: Annotated[Session, Depends(get_db)],
) -> TokenResponse:
    try:
        user = register_user_with_invitation(db, request)
    except DuplicateEmailError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        ) from None
    except InvalidInvitationError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invitation is invalid or unavailable",
        ) from None
    except InvitationConsentRequiredError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Legal representative consent required",
        ) from None
    except InvitationConsentNotApplicableError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Consent applies only to parent links",
        ) from None

    return TokenResponse(
        access_token=issue_access_token(user),
        user=user,
    )


@router.post(
    "/register-with-claim",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
)
def claim_registration(
    request: ClaimRegisterRequest,
    db: Annotated[Session, Depends(get_db)],
) -> TokenResponse:
    """Register a patient account that claims an existing child profile with a
    one-time claim code (Stage 6). No new profile is created."""
    try:
        user = register_user_with_claim(db, request)
    except DuplicateEmailError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        ) from None
    except InvalidClaimError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Claim code is invalid or unavailable",
        ) from None
    except DBAPIError as exc:
        if is_lock_failure(exc):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Please retry the request",
            ) from None
        raise

    return TokenResponse(
        access_token=issue_access_token(user),
        user=user,
    )


@router.post("/login", response_model=TokenResponse)
def login(
    request: LoginRequest,
    db: Annotated[Session, Depends(get_db)],
) -> TokenResponse:
    user = authenticate_user(db, str(request.email), request.password)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return TokenResponse(
        access_token=issue_access_token(user),
        user=user,
    )
