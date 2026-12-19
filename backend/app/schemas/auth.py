from typing import Literal

from app.schemas.users import PatientProfileFields, UserPublic
from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

# Roles a member of the public may choose. "admin" is deliberately absent:
# admins are created only by the operator bootstrap command.
PublicRegistrationRole = Literal["patient", "parent", "doctor"]


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=8)
    role: PublicRegistrationRole = "patient"
    # Account language for parents and doctors; patients set it in profile.
    language: str | None = Field(default=None, min_length=2, max_length=5)
    profile: PatientProfileFields = Field(default_factory=PatientProfileFields)

    @model_validator(mode="after")
    def profile_only_for_patients(self) -> "RegisterRequest":
        if self.role != "patient" and "profile" in self.model_fields_set:
            raise ValueError("Only patient registration accepts a profile")
        return self

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().lower()

    @field_validator("password")
    @classmethod
    def enforce_bcrypt_byte_limit(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Password exceeds bcrypt's 72-byte input limit")
        return value


class InvitationRegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=8)
    code: str = Field(min_length=32, max_length=128)
    legal_representative_consent: bool = False
    language: str = Field(default="ru", min_length=2, max_length=5)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().lower()

    @field_validator("password")
    @classmethod
    def enforce_bcrypt_byte_limit(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Password exceeds bcrypt's 72-byte input limit")
        return value


class ClaimRegisterRequest(BaseModel):
    """Register a patient account that claims an existing child profile.

    The claim code alone identifies the profile: no profile id, user id, role
    or profile fields are accepted (extra fields are rejected).
    """

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=8)
    code: str = Field(min_length=32, max_length=128)
    language: str = Field(default="ru", min_length=2, max_length=5)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().lower()

    @field_validator("password")
    @classmethod
    def enforce_bcrypt_byte_limit(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Password exceeds bcrypt's 72-byte input limit")
        return value


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=8)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().lower()

    @field_validator("password")
    @classmethod
    def enforce_bcrypt_byte_limit(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Password exceeds bcrypt's 72-byte input limit")
        return value


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserPublic
