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

    user_id: UUID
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
    language: str
    created_at: datetime
