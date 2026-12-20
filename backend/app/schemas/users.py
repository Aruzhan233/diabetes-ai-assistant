from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

DiabetesType = Literal["1", "2"]
TreatmentType = Literal["insulin", "tablets"]
DisplayUnits = Literal["mmol/L", "mg/dL"]


class PatientProfileFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    diabetes_type: DiabetesType | None = None
    treatment_type: TreatmentType | None = None
    units: DisplayUnits = "mmol/L"
    language: str = Field(default="ru", min_length=2, max_length=5)
    thresholds: dict[str, float] | None = None
    quiet_hours: dict[str, str] | None = None
    date_of_birth: date | None = None


class PatientProfilePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    diabetes_type: DiabetesType | None = None
    treatment_type: TreatmentType | None = None
    units: DisplayUnits = "mmol/L"
    language: str = Field(default="ru", min_length=2, max_length=5)
    thresholds: dict[str, float] | None = None
    quiet_hours: dict[str, str] | None = None
    date_of_birth: date | None = None


class PatientProfileRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID | None
    diabetes_type: DiabetesType | None
    treatment_type: TreatmentType | None
    units: DisplayUnits
    language: str
    thresholds: dict[str, float] | None
    quiet_hours: dict[str, str] | None
    date_of_birth: date | None


class UserPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    role: Literal["patient", "parent", "doctor", "admin"]
    doctor_verification_status: (
        Literal["PENDING_VERIFICATION", "VERIFIED", "REJECTED"] | None
    ) = None
    language: str
    created_at: datetime


class AccountDeletionRequest(BaseModel):
    """Body of DELETE /users/me: the current password, re-entered (D4)."""

    model_config = ConfigDict(extra="forbid")

    password: str = Field(min_length=1, max_length=128)


class DoctorVerificationRead(BaseModel):
    """Admin view of a doctor account awaiting or holding a verification decision."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    doctor_verification_status: Literal["PENDING_VERIFICATION", "VERIFIED", "REJECTED"]
    created_at: datetime


class DoctorDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Optional operator note kept in the audit log. Must not contain patient data.
    reason: str | None = Field(default=None, max_length=500)
