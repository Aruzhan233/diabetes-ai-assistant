"""Glucose reading request and response schemas (DIP-25 Phase 3).

Values arrive in mmol/L or mg/dL and are stored in mmol/L (see
``app.api.readings``). No classification ("level") is produced here: that is
DIP-26.

Strictness is per field rather than model-wide: FastAPI validates request
bodies in Python mode, where a model-wide ``strict=True`` would also refuse
ISO date strings and UUID strings. Context flags must be real booleans, a
value must be a number (or numeric string, never a boolean), and a timestamp
must be an ISO 8601 string with a timezone.
"""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    model_validator,
)
from pydantic_core import PydanticCustomError

GlucoseUnit = Literal["mmol/L", "mg/dL"]
# FR-02 tags.
GlucoseTag = Literal["fasting", "before_meal", "after_meal", "bedtime", "night"]


def _no_bool(value: Any) -> Any:
    if isinstance(value, bool):
        raise PydanticCustomError("number_type", "value must be a number")
    return value


def _iso_with_timezone(value: Any) -> Any:
    """Accept an ISO 8601 string (or datetime) that carries a timezone."""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            raise ValueError("must be an ISO 8601 date-time") from None
    else:
        raise PydanticCustomError(
            "datetime_type", "must be an ISO 8601 date-time string"
        )
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("must include a timezone")
    return parsed


# Input bounds only stop absurd numbers early; the clinical range check
# (1.1-33.3 mmol/L) and the unit mix-up check happen after conversion.
GlucoseValue = Annotated[
    Decimal,
    BeforeValidator(_no_bool),
    Field(gt=0, le=Decimal(10000), allow_inf_nan=False),
]
AwareDateTime = Annotated[datetime, BeforeValidator(_iso_with_timezone)]

# Fields that may be omitted from a PATCH but never set to null.
_NOT_NULLABLE = ("value", "unit", "measured_at")


class ReadingContext(BaseModel):
    """FR-19 context flags; the requirement names the fields, not their types."""

    model_config = ConfigDict(extra="forbid")

    stress: StrictBool | None = None
    sport: StrictBool | None = None
    sleep: StrictBool | None = None


class GlucoseReadingCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: GlucoseValue
    unit: GlucoseUnit
    tag: GlucoseTag | None = None
    context: ReadingContext | None = None
    measured_at: AwareDateTime
    client_uuid: UUID


class GlucoseReadingPatch(BaseModel):
    """Partial update. ``tag`` and ``context`` may be cleared with null;
    ``value``, ``unit`` and ``measured_at`` may only be omitted, and ``value``
    and ``unit`` are always sent together."""

    model_config = ConfigDict(extra="forbid")

    value: GlucoseValue | None = None
    unit: GlucoseUnit | None = None
    tag: GlucoseTag | None = None
    context: ReadingContext | None = None
    measured_at: AwareDateTime | None = None

    @model_validator(mode="after")
    def required_fields_are_not_null(self) -> "GlucoseReadingPatch":
        cleared = [
            name
            for name in _NOT_NULLABLE
            if name in self.model_fields_set and getattr(self, name) is None
        ]
        if cleared:
            raise ValueError(f"{', '.join(cleared)} cannot be null")
        # A value is never interpreted in an assumed unit.
        if ("unit" in self.model_fields_set) != ("value" in self.model_fields_set):
            raise ValueError("value and unit must be sent together")
        return self


class GlucoseReadingRead(BaseModel):
    """A reading as returned by the API; ``value_mmol`` is the stored value."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    profile_id: UUID
    client_uuid: UUID
    value_mmol: Decimal
    tag: str | None
    context: dict | None
    measured_at: datetime
    created_at: datetime
    created_by_id: UUID | None
    updated_at: datetime
