from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from app.api.readings import _mmol, _validate_value
from app.schemas.readings import GlucoseReadingCreate
from fastapi import HTTPException
from pydantic import ValidationError


def payload(**overrides):
    value = {
        "value": Decimal("6.4"),
        "unit": "mmol/L",
        "tag": "before_meal",
        "context": {"stress": True, "sport": False, "sleep": True},
        "measured_at": "2026-12-20T22:00:00+05:00",
        "client_uuid": str(uuid4()),
    }
    value.update(overrides)
    return value


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (Decimal("1.0"), False),
        (Decimal("1.1"), True),
        (Decimal("33.3"), True),
        (Decimal("33.4"), False),
    ],
)
def test_mmol_boundaries(value, expected):
    if expected:
        assert _validate_value(value, "mmol/L") == value.quantize(Decimal("0.01"))
    else:
        with pytest.raises(HTTPException) as exc:
            _validate_value(value, "mmol/L")
        assert exc.value.status_code == 422
        assert exc.value.detail["code"] == "glucose_out_of_range"


def test_mgdl_conversion_uses_decimal_and_half_up():
    assert _mmol(Decimal("115.31648"), "mg/dL") == Decimal("6.40")
    assert _mmol(Decimal("115.406571"), "mg/dL") == Decimal("6.41")


def test_probable_mmol_unit_mixup_has_specific_code():
    with pytest.raises(HTTPException) as exc:
        _validate_value(Decimal(120), "mmol/L")
    assert exc.value.detail["code"] == "likely_unit_mixup"


@pytest.mark.parametrize(
    "tag", ["fasting", "before_meal", "after_meal", "bedtime", "night"]
)
def test_supported_tags(tag):
    assert GlucoseReadingCreate.model_validate(payload(tag=tag)).tag == tag


def test_invalid_tag_and_unknown_fields_are_rejected():
    with pytest.raises(ValidationError):
        GlucoseReadingCreate.model_validate(payload(tag="random"))
    with pytest.raises(ValidationError):
        GlucoseReadingCreate.model_validate(payload(profile_id=str(uuid4())))


def test_context_is_strict_and_only_supports_fr19_fields():
    GlucoseReadingCreate.model_validate(
        payload(context={"stress": True, "sport": False, "sleep": True})
    )
    with pytest.raises(ValidationError):
        GlucoseReadingCreate.model_validate(payload(context={"stress": "yes"}))
    with pytest.raises(ValidationError):
        GlucoseReadingCreate.model_validate(payload(context={"carbs": 20}))


def test_naive_timestamp_is_rejected():
    with pytest.raises(ValidationError, match="timezone"):
        GlucoseReadingCreate.model_validate(
            payload(measured_at=datetime(2026, 12, 20, 22))
        )
