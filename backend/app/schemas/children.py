"""Request and response models for parent-managed child profiles (Stage 5).

A child profile is a PatientProfile without a login account (``user_id``
NULL) created by a parent. None of these models accepts a profile id, a user
id, a role or a doctor-set field (``carb_ratio``, ``max_single_dose``) from the
client: the profile is always named by the URL and the actor by the token.
"""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from app.schemas.users import DiabetesType, DisplayUnits, TreatmentType
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

ADULT_AGE = 18

# Trimmed; blank names are refused (NULL clears the name instead).
DisplayName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)
]

# How the caller may currently use a linked profile:
# - full: profile and full history;
# - alerts_only: alerts only;
# - consent_required: nothing until legal-representative consent is recorded.
ChildAccess = Literal["full", "alerts_only", "consent_required"]


def _age_on(dob: date, today: date) -> int:
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def validate_child_date_of_birth(value: date | None) -> date | None:
    """Unknown is allowed; a future date or an adult (18+) is refused (D3).

    Age 11 is a product milestone, not a legal rule, so ages 11-17 are allowed.
    """
    if value is None:
        return None
    today = date.today()
    if value > today:
        raise ValueError("Date of birth cannot be in the future")
    if _age_on(value, today) >= ADULT_AGE:
        raise ValueError(
            "A child profile is for a minor; an adult registers their own account"
        )
    return value


class ChildProfileCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: DisplayName | None = None
    diabetes_type: DiabetesType | None = None
    treatment_type: TreatmentType | None = None
    units: DisplayUnits = "mmol/L"
    language: str = Field(default="ru", min_length=2, max_length=5)
    thresholds: dict[str, float] | None = None
    quiet_hours: dict[str, str] | None = None
    date_of_birth: date | None = None
    # The creating parent confirms they are the child's legal representative.
    # Required: a profile without an account is reachable only through a
    # consented parent link.
    legal_representative_consent: Literal[True]

    _dob = field_validator("date_of_birth")(validate_child_date_of_birth)


class ChildProfilePatch(BaseModel):
    """Partial update; only fields present in the request are changed."""

    model_config = ConfigDict(extra="forbid")

    display_name: DisplayName | None = None
    diabetes_type: DiabetesType | None = None
    treatment_type: TreatmentType | None = None
    units: DisplayUnits = "mmol/L"
    language: str = Field(default="ru", min_length=2, max_length=5)
    thresholds: dict[str, float] | None = None
    quiet_hours: dict[str, str] | None = None
    date_of_birth: date | None = None

    _dob = field_validator("date_of_birth")(validate_child_date_of_birth)


class ChildRelationship(BaseModel):
    """The caller's own link to the profile."""

    link_id: UUID
    visibility: Literal["alerts_only", "full"]
    legal_representative_consent: bool
    # The parent who created this account-less profile, while their account
    # and consented link are active. Only the primary parent edits the profile.
    is_primary: bool
    access: ChildAccess


class ChildSummary(BaseModel):
    """One entry of GET /children. Carries no medical fields."""

    profile_id: UUID
    # Omitted (null) while the caller's access is consent_required.
    display_name: str | None
    has_own_account: bool
    relationship: ChildRelationship


class ChildProfileRead(BaseModel):
    profile_id: UUID
    display_name: str | None
    has_own_account: bool
    diabetes_type: DiabetesType | None
    treatment_type: TreatmentType | None
    units: DisplayUnits
    language: str
    thresholds: dict[str, float] | None
    quiet_hours: dict[str, str] | None
    date_of_birth: date | None
    relationship: ChildRelationship


class ClaimCodeCreated(BaseModel):
    """A new claim code. The plaintext ``code`` appears only in this response;
    the server stores its SHA-256 hash."""

    code: str
    expires_at: datetime
