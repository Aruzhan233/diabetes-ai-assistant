"""Log entry request and response schemas (DIP-25 Phase 4).

Five categories share one table (``log_entry``); ``kind`` selects the schema
of ``details``:

* meal: description, carbohydrates in grams; optional calories, protein,
  fat, fiber, notes. Bread units are out of MVP scope.
* insulin: the dose actually administered, its type; optional name, notes.
  Nothing here calculates, recommends or adjusts a dose.
* activity: type, duration, intensity; optional notes.
* symptom: name, severity; optional duration, notes. A symptom is its own
  entry; no link to glucose is inferred.
* medication: name, dose and its unit; optional notes. Separate from insulin;
  no recommendation or prescription logic.

Numeric limits are basic sanity bounds (positive, finite, not absurd), not
clinical rules: no clinical limit or precision has been approved.

Every schema forbids unknown fields. Text is trimmed and may not be blank;
numbers must be JSON numbers (not strings or booleans); ``at`` must be an
ISO 8601 date-time with a timezone.
"""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from app.schemas.readings import AwareDateTime
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
)
from pydantic_core import PydanticCustomError

LogKind = Literal["meal", "insulin", "activity", "symptom", "medication"]
LOG_KINDS: tuple[str, ...] = ("meal", "insulin", "activity", "symptom", "medication")


def _number_only(value: Any) -> Any:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise PydanticCustomError("number_type", "must be a number")
    return value


def _integer_only(value: Any) -> Any:
    if isinstance(value, bool) or not isinstance(value, int):
        raise PydanticCustomError("int_type", "must be a whole number")
    return value


def _text(max_length: int) -> Any:
    return Annotated[
        str,
        StringConstraints(
            strict=True, strip_whitespace=True, min_length=1, max_length=max_length
        ),
    ]


def _amount(*, gt: float | None = None, ge: float | None = None, le: float) -> Any:
    return Annotated[
        float,
        BeforeValidator(_number_only),
        Field(gt=gt, ge=ge, le=le, allow_inf_nan=False),
    ]


Name = _text(200)
ShortText = _text(100)
Notes = _text(1000)
Grams = _amount(ge=0, le=1000)
Minutes = Annotated[int, BeforeValidator(_integer_only), Field(ge=1, le=1440)]


class _Details(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MealDetails(_Details):
    description: Name
    carbs_g: Grams
    calories_kcal: _amount(ge=0, le=10000) | None = None
    protein_g: Grams | None = None
    fat_g: Grams | None = None
    fiber_g: Grams | None = None
    notes: Notes | None = None


# Pharmacological classes of insulin by action profile. A classification of
# the product, not a dosing rule.
InsulinType = Literal[
    "rapid_acting",
    "short_acting",
    "intermediate_acting",
    "long_acting",
    "ultra_long_acting",
    "premixed",
    "other",
]


class InsulinDetails(_Details):
    # The dose actually administered, in insulin units. Positive and finite
    # only; no clinical maximum or step has been approved.
    dose_units: _amount(gt=0, le=1000)
    insulin_type: InsulinType
    insulin_name: ShortText | None = None
    notes: Notes | None = None


ActivityIntensity = Literal["low", "moderate", "high"]


class ActivityDetails(_Details):
    activity_type: ShortText
    duration_minutes: Minutes
    intensity: ActivityIntensity
    notes: Notes | None = None


SymptomSeverity = Literal["mild", "moderate", "severe"]


class SymptomDetails(_Details):
    name: ShortText
    severity: SymptomSeverity
    duration_minutes: Minutes | None = None
    notes: Notes | None = None


class MedicationDetails(_Details):
    name: Name
    # The dose as taken, in the unit written on the prescription or package
    # (for example "mg" or "tablet"). Units are not standardised: no
    # approved list exists.
    dose: _amount(gt=0, le=100000)
    dose_unit: _text(20)
    notes: Notes | None = None


DETAILS_MODELS: dict[str, type[_Details]] = {
    "meal": MealDetails,
    "insulin": InsulinDetails,
    "activity": ActivityDetails,
    "symptom": SymptomDetails,
    "medication": MedicationDetails,
}


class _CreateBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    at: AwareDateTime


class MealCreate(_CreateBase):
    kind: Literal["meal"]
    details: MealDetails


class InsulinCreate(_CreateBase):
    kind: Literal["insulin"]
    details: InsulinDetails


class ActivityCreate(_CreateBase):
    kind: Literal["activity"]
    details: ActivityDetails


class SymptomCreate(_CreateBase):
    kind: Literal["symptom"]
    details: SymptomDetails


class MedicationCreate(_CreateBase):
    kind: Literal["medication"]
    details: MedicationDetails


LogEntryCreate = Annotated[
    MealCreate | InsulinCreate | ActivityCreate | SymptomCreate | MedicationCreate,
    Field(discriminator="kind"),
]


class LogEntryPatch(BaseModel):
    """Partial update. ``kind`` cannot change.

    ``details`` holds only the fields to change; a field set to null is
    removed (allowed only for optional fields). The merged result is
    validated against the entry's kind.
    """

    model_config = ConfigDict(extra="forbid")

    at: AwareDateTime | None = None
    details: dict[str, Any] | None = None


class LogEntryRead(BaseModel):
    """A log entry as returned by the API.

    ``legacy_value`` is the free-text value of entries written before
    DIP-25; entries created through this API never set it.
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    profile_id: UUID
    kind: str
    at: datetime
    details: dict[str, Any] | None
    legacy_value: str | None = Field(default=None, validation_alias="value")
    created_at: datetime
    created_by_id: UUID | None
    updated_at: datetime
