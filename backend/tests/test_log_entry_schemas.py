"""DIP-25 Phase 4: log entry schemas (no database).

One discriminated schema per kind. Unknown fields, wrong types, blank text,
invalid enumerations and timestamps without a timezone are refused.
"""

import math

import pytest
from app.api.log_entries import LogEntryCreateBody
from app.schemas.log_entries import DETAILS_MODELS, LOG_KINDS, LogEntryPatch
from pydantic import ValidationError

AT = "2026-12-20T12:30:00+05:00"

MINIMAL = {
    "meal": {"description": "Rice with chicken", "carbs_g": 45},
    "insulin": {"dose_units": 4.5, "insulin_type": "rapid_acting"},
    "activity": {
        "activity_type": "Walking",
        "duration_minutes": 30,
        "intensity": "low",
    },
    "symptom": {"name": "Shakiness", "severity": "mild"},
    "medication": {"name": "Metformin", "dose": 500, "dose_unit": "mg"},
}
OPTIONAL = {
    "meal": {
        "calories_kcal": 520,
        "protein_g": 30,
        "fat_g": 12.5,
        "fiber_g": 3,
        "notes": "Lunch",
    },
    "insulin": {"insulin_name": "Pen A", "notes": "Before lunch"},
    "activity": {"notes": "Park"},
    "symptom": {"duration_minutes": 15, "notes": "After school"},
    "medication": {"notes": "With food"},
}
REQUIRED = {
    "meal": ["description", "carbs_g"],
    "insulin": ["dose_units", "insulin_type"],
    "activity": ["activity_type", "duration_minutes", "intensity"],
    "symptom": ["name", "severity"],
    "medication": ["name", "dose", "dose_unit"],
}


def entry(kind: str, **details) -> dict:
    return {"kind": kind, "at": AT, "details": {**MINIMAL[kind], **details}}


def parse(data: dict):
    return LogEntryCreateBody.model_validate(data).root


@pytest.mark.parametrize("kind", LOG_KINDS)
def test_minimal_and_full_entries_are_accepted(kind) -> None:
    minimal = parse(entry(kind))
    assert minimal.kind == kind
    assert type(minimal.details) is DETAILS_MODELS[kind]
    full = parse(entry(kind, **OPTIONAL[kind]))
    assert full.details.model_dump(exclude_none=True) == {
        **MINIMAL[kind],
        **OPTIONAL[kind],
    }


@pytest.mark.parametrize(
    ("kind", "field"),
    [(kind, field) for kind, fields in REQUIRED.items() for field in fields],
)
def test_required_fields_are_required(kind, field) -> None:
    data = entry(kind)
    del data["details"][field]
    with pytest.raises(ValidationError):
        parse(data)


@pytest.mark.parametrize("kind", LOG_KINDS)
def test_unknown_fields_are_refused(kind) -> None:
    with pytest.raises(ValidationError):
        parse(entry(kind, unexpected=1))
    with pytest.raises(ValidationError):
        parse({**entry(kind), "profile_id": "x"})
    with pytest.raises(ValidationError):
        parse({**entry(kind), "created_by_id": "x"})


@pytest.mark.parametrize("kind", ["", "glucose", "Meal", "bread", None])
def test_unknown_kinds_are_refused(kind) -> None:
    with pytest.raises(ValidationError):
        parse({"kind": kind, "at": AT, "details": MINIMAL["meal"]})


def test_details_must_match_the_kind() -> None:
    with pytest.raises(ValidationError):
        parse({"kind": "insulin", "at": AT, "details": MINIMAL["meal"]})


@pytest.mark.parametrize(
    ("kind", "field", "value"),
    [
        ("meal", "carbs_g", "45"),
        ("meal", "carbs_g", True),
        ("meal", "carbs_g", -1),
        ("meal", "carbs_g", 1001),
        ("meal", "carbs_g", math.inf),
        ("meal", "carbs_g", math.nan),
        ("meal", "description", ""),
        ("meal", "description", "   "),
        ("meal", "description", 42),
        ("meal", "description", "x" * 201),
        ("meal", "calories_kcal", -5),
        ("meal", "fiber_g", "3"),
        ("insulin", "dose_units", 0),
        ("insulin", "dose_units", -2),
        ("insulin", "dose_units", "4"),
        ("insulin", "dose_units", 1001),
        ("insulin", "insulin_type", "fast"),
        ("insulin", "insulin_name", ""),
        ("activity", "duration_minutes", 0),
        ("activity", "duration_minutes", 30.5),
        ("activity", "duration_minutes", "30"),
        ("activity", "duration_minutes", 1441),
        ("activity", "intensity", "extreme"),
        ("activity", "activity_type", ""),
        ("symptom", "severity", "unbearable"),
        ("symptom", "severity", 3),
        ("symptom", "duration_minutes", 0),
        ("symptom", "name", ""),
        ("medication", "dose", 0),
        ("medication", "dose", "500"),
        ("medication", "dose_unit", ""),
        ("medication", "dose_unit", "x" * 21),
        ("medication", "notes", "x" * 1001),
    ],
)
def test_invalid_values_are_refused(kind, field, value) -> None:
    with pytest.raises(ValidationError):
        parse(entry(kind, **{field: value}))


def test_text_is_trimmed() -> None:
    parsed = parse(entry("symptom", name="  Headache  ", notes=" mild "))
    assert parsed.details.name == "Headache"
    assert parsed.details.notes == "mild"


@pytest.mark.parametrize(
    "at", ["2026-12-20T12:30:00", "yesterday", 1766226600, None, ""]
)
def test_timestamps_need_iso_format_and_timezone(at) -> None:
    with pytest.raises(ValidationError):
        parse({**entry("meal"), "at": at})


def test_missing_timestamp_is_refused() -> None:
    data = entry("meal")
    del data["at"]
    with pytest.raises(ValidationError):
        parse(data)


def test_patch_accepts_only_at_and_details() -> None:
    assert LogEntryPatch.model_validate({}).model_fields_set == set()
    LogEntryPatch.model_validate({"at": AT, "details": {"notes": None}})
    for extra in ({"kind": "meal"}, {"profile_id": "x"}, {"value": "x"}):
        with pytest.raises(ValidationError):
            LogEntryPatch.model_validate(extra)
    with pytest.raises(ValidationError):
        LogEntryPatch.model_validate({"at": "2026-12-20T12:30:00"})
