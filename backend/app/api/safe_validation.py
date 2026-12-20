"""Validation errors that never echo submitted values (DIP-25 Phase 5).

FastAPI's default 422 response repeats the rejected input (``input``) and,
for some errors, puts it into ``msg`` or ``ctx`` as well (for example the
unknown ``kind`` tag of a discriminated union). For health records that input
can be a medical value, so the readings and log-entries routers use
``SafeValidationRoute``: a request-validation failure is answered with

    {"detail": [{"loc": [...], "type": "<pydantic error code>", "ctx": {...}}]}

``loc`` names the field (keys only, never values), ``type`` is Pydantic's
machine-readable error code and ``ctx`` keeps only the schema's own limits
(``gt``, ``le``, ``max_length``, allowed values...). This applies only to
routers that opt in; every other endpoint keeps FastAPI's default response.
"""

from collections.abc import Callable, Iterable
from typing import Any

from fastapi import Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

# Context entries that describe the schema, never the submitted input.
SAFE_CONTEXT_KEYS = frozenset(
    {
        "gt",
        "ge",
        "lt",
        "le",
        "min_length",
        "max_length",
        "multiple_of",
        "expected",
        "expected_tags",
        "discriminator",
    }
)


def _safe(value: Any) -> Any:
    return value if isinstance(value, str | int | float | bool) else str(value)


def safe_errors(errors: Iterable[dict[str, Any]], prefix: tuple = ()) -> list[dict]:
    """Field location, error code and schema limits; no input, no message."""
    result = []
    for error in errors:
        item: dict[str, Any] = {
            "loc": [*prefix, *error.get("loc", ())],
            "type": error["type"],
        }
        context = {
            key: _safe(value)
            for key, value in (error.get("ctx") or {}).items()
            if key in SAFE_CONTEXT_KEYS
        }
        if context:
            item["ctx"] = context
        result.append(item)
    return result


def safe_validation_response(errors: Iterable[dict[str, Any]]) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={"detail": safe_errors(errors)},
    )


class SafeValidationRoute(APIRoute):
    """An APIRoute whose request-validation errors omit the submitted values."""

    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def safe_handler(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as exc:
                return safe_validation_response(exc.errors())

        return safe_handler
