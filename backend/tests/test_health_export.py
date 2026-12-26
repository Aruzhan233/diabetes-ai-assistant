"""DIP-25 Phase 5: health data in the user export (1.3) and safe 422 responses.

Export 1.3 adds record authors, update and soft-delete metadata, and the
revision history of the exporting user's own profile. Revisions are scoped by
profile, never by actor. Validation errors of the readings and log-entries
APIs name fields and error codes but never echo the submitted values.
"""

import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest
import test_account_deletion as td
from app.services.data_export import EXPORT_VERSION
from test_log_entry_schemas import MINIMAL

api_engine = td.api_engine
client = td.client
configured_jwt_secret = td.configured_jwt_secret
audit_trigger = td.audit_trigger

AT = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
EXPORT = "/api/v1/users/me/export"
METADATA = {"created_by_id", "updated_at", "deleted_at", "deleted_by_id"}
REVISION_FIELDS = {
    "id",
    "record_type",
    "record_id",
    "profile_id",
    "operation",
    "actor_id",
    "actor_relationship",
    "before",
    "after",
    "at",
}


def bearer(engine, user_id) -> dict[str, str]:
    return td.auth(td.token(engine, user_id))


def readings_url(profile_id, reading_id=None) -> str:
    base = f"/api/v1/patients/{profile_id}/readings"
    return base if reading_id is None else f"{base}/{reading_id}"


def logs_url(profile_id, entry_id=None) -> str:
    base = f"/api/v1/patients/{profile_id}/log-entries"
    return base if entry_id is None else f"{base}/{entry_id}"


def add_reading(client, engine, actor, profile_id, value=6.4) -> dict:
    response = client.post(
        readings_url(profile_id),
        json={
            "value": value,
            "unit": "mmol/L",
            "tag": "before_meal",
            "measured_at": AT.isoformat(),
            "client_uuid": str(uuid4()),
        },
        headers=bearer(engine, actor),
    )
    assert response.status_code == 201
    return response.json()


def add_log(client, engine, actor, profile_id, kind="meal", **details) -> dict:
    response = client.post(
        logs_url(profile_id),
        json={
            "kind": kind,
            "at": AT.isoformat(),
            "details": {**MINIMAL[kind], **details},
        },
        headers=bearer(engine, actor),
    )
    assert response.status_code == 201
    return response.json()


def export(client, engine, user_id) -> tuple[dict, str]:
    response = client.get(EXPORT, headers=bearer(engine, user_id))
    assert response.status_code == 200
    return response.json(), response.text


@pytest.fixture
def family(api_engine):
    """A minor patient with an account, a consented full parent and a doctor."""
    patient, profile = td.add_patient(api_engine, td.MINOR_DOB)
    parent = td.add_user(api_engine, "parent")
    td.add_link(api_engine, profile, parent, consent=True)
    doctor = td.add_user(api_engine, "doctor")
    td.add_link(api_engine, profile, doctor, role="doctor")
    return {"patient": patient, "profile": profile, "parent": parent, "doctor": doctor}


# --- export contents --------------------------------------------------------------


def test_export_version_is_1_3(client, api_engine, family) -> None:
    exported, _ = export(client, api_engine, family["patient"])
    assert EXPORT_VERSION == "1.3"
    assert exported["export_version"] == "1.3"
    assert exported["health_record_revisions"] == []


def test_export_carries_authors_timestamps_and_soft_deletes(
    client, api_engine, family
) -> None:
    patient, parent, profile = family["patient"], family["parent"], family["profile"]
    reading = add_reading(client, api_engine, parent, profile)
    kept = add_log(client, api_engine, patient, profile, "insulin")
    gone = add_log(client, api_engine, parent, profile, "symptom")
    patched = client.patch(
        readings_url(profile, reading["id"]),
        json={"tag": "after_meal"},
        headers=bearer(api_engine, patient),
    )
    assert patched.status_code == 200
    assert (
        client.delete(
            logs_url(profile, gone["id"]), headers=bearer(api_engine, patient)
        ).status_code
        == 204
    )

    exported, _ = export(client, api_engine, patient)
    [exported_reading] = exported["glucose_readings"]
    assert METADATA <= set(exported_reading)
    assert exported_reading["id"] == reading["id"]
    assert exported_reading["created_by_id"] == str(parent)
    assert exported_reading["tag"] == "after_meal"
    assert exported_reading["updated_at"] > exported_reading["created_at"]
    assert exported_reading["deleted_at"] is None
    assert exported_reading["deleted_by_id"] is None

    logs = {row["id"]: row for row in exported["log_entries"]}
    assert set(logs) == {kept["id"], gone["id"]}
    for row in logs.values():
        assert METADATA <= set(row)
        # 1.2 fields keep their names and meaning.
        assert row["patient_id"] == row["profile_id"] == str(profile)
    assert logs[kept["id"]]["created_by_id"] == str(patient)
    assert logs[kept["id"]]["details"] == MINIMAL["insulin"]
    assert logs[kept["id"]]["deleted_at"] is None
    # A soft-deleted entry is exported, marked by deleted_at and deleted_by_id.
    assert logs[gone["id"]]["created_by_id"] == str(parent)
    assert logs[gone["id"]]["deleted_at"] is not None
    assert logs[gone["id"]]["deleted_by_id"] == str(patient)
    assert logs[gone["id"]]["details"] == MINIMAL["symptom"]


def test_export_contains_every_revision_with_snapshots_and_actors(
    client, api_engine, family
) -> None:
    patient, parent, profile = family["patient"], family["parent"], family["profile"]
    entry = add_log(client, api_engine, parent, profile, "meal", notes="Lunch")
    client.patch(
        logs_url(profile, entry["id"]),
        json={"details": {"carbs_g": 60}},
        headers=bearer(api_engine, patient),
    )
    client.delete(logs_url(profile, entry["id"]), headers=bearer(api_engine, parent))
    reading = add_reading(client, api_engine, patient, profile)

    exported, _ = export(client, api_engine, patient)
    revisions = exported["health_record_revisions"]
    assert [set(row) for row in revisions] == [REVISION_FIELDS] * 4
    assert [(r["record_type"], r["operation"]) for r in revisions] == [
        ("log_entry", "create"),
        ("log_entry", "update"),
        ("log_entry", "delete"),
        ("glucose_reading", "create"),
    ]
    assert [r["record_id"] for r in revisions] == [entry["id"]] * 3 + [reading["id"]]
    assert {r["profile_id"] for r in revisions} == {str(profile)}
    assert [r["actor_id"] for r in revisions] == [
        str(parent),
        str(patient),
        str(parent),
        str(patient),
    ]
    assert [r["actor_relationship"] for r in revisions] == [
        "parent",
        "self",
        "parent",
        "self",
    ]
    create, update, delete, reading_create = revisions
    assert create["before"] is None
    assert create["after"]["details"] == {**MINIMAL["meal"], "notes": "Lunch"}
    assert update["before"] == create["after"]
    assert update["after"]["details"]["carbs_g"] == 60
    assert delete["before"] == update["after"]
    # The record is soft-deleted, yet its whole history is still exported.
    assert delete["after"]["deleted_by_id"] == str(parent)
    assert delete["after"]["deleted_at"] is not None
    assert reading_create["after"]["value_mmol"] == "6.40"
    times = [r["at"] for r in revisions]
    assert times == sorted(times)


def test_no_op_patches_add_no_exported_revisions(client, api_engine, family) -> None:
    entry = add_log(client, api_engine, family["patient"], family["profile"])
    client.patch(
        logs_url(family["profile"], entry["id"]),
        json={"details": MINIMAL["meal"]},
        headers=bearer(api_engine, family["patient"]),
    )
    exported, _ = export(client, api_engine, family["patient"])
    assert [r["operation"] for r in exported["health_record_revisions"]] == ["create"]


# --- scope -------------------------------------------------------------------------


def test_export_is_scoped_to_the_users_own_profile(client, api_engine, family) -> None:
    patient, parent, profile = family["patient"], family["parent"], family["profile"]
    child_entry = add_log(client, api_engine, parent, profile, "medication")
    child_reading = add_reading(client, api_engine, parent, profile, value=11.1)
    other_patient, other_profile = td.add_patient(api_engine, td.ADULT_DOB)
    other_entry = add_log(client, api_engine, other_patient, other_profile, "activity")

    # The parent wrote the child's records, but exports none of them: not the
    # records, not the revisions, not the snapshots.
    for user_id in (parent, family["doctor"]):
        exported, raw = export(client, api_engine, user_id)
        assert exported["glucose_readings"] == []
        assert exported["log_entries"] == []
        assert exported["health_record_revisions"] == []
        for value in (child_entry["id"], child_reading["id"], "Metformin", "11.10"):
            assert value not in raw

    exported, raw = export(client, api_engine, patient)
    assert {r["record_id"] for r in exported["health_record_revisions"]} == {
        child_entry["id"],
        child_reading["id"],
    }
    assert other_entry["id"] not in raw
    assert "Walking" not in raw

    exported, raw = export(client, api_engine, other_patient)
    assert [r["record_id"] for r in exported["health_record_revisions"]] == [
        other_entry["id"]
    ]
    assert child_entry["id"] not in raw and "Metformin" not in raw


def test_export_holds_no_secrets(client, api_engine, family) -> None:
    add_log(client, api_engine, family["parent"], family["profile"])
    token = td.token(api_engine, family["patient"])
    parent_token = td.token(api_engine, family["parent"])
    response = client.get(EXPORT, headers=td.auth(token))
    raw = response.text
    for secret in (td.PASSWORD, td.PASSWORD_HASH, token, parent_token):
        assert secret not in raw
    for key in ("password", "password_hash", "claim_code", "code_hash", "token"):
        assert f'"{key}"' not in raw
    # Ordinary audit rows stay metadata only: no details, so no medical values.
    for row in response.json()["audit_logs"]:
        assert set(row) == {"id", "action", "target_id", "timestamp"}


# --- validation errors never echo medical values ----------------------------------------


SECRET = "SECRET-7319"


def _assert_safe(response) -> list[dict]:
    assert response.status_code == 422
    assert SECRET not in response.text
    detail = response.json()["detail"]
    assert isinstance(detail, list) and detail
    for error in detail:
        assert set(error) <= {"loc", "type", "ctx"}
        assert isinstance(error["loc"], list) and isinstance(error["type"], str)
    return detail


def _reading_body(**overrides) -> dict:
    return {
        "value": 6.4,
        "unit": "mmol/L",
        "tag": "before_meal",
        "measured_at": AT.isoformat(),
        "client_uuid": str(uuid4()),
        **overrides,
    }


@pytest.mark.parametrize(
    ("overrides", "loc", "code"),
    [
        ({"value": SECRET}, ["body", "value"], "decimal_parsing"),
        ({"unit": SECRET}, ["body", "unit"], "literal_error"),
        ({"tag": SECRET}, ["body", "tag"], "literal_error"),
        ({"measured_at": SECRET}, ["body", "measured_at"], None),
        ({"client_uuid": SECRET}, ["body", "client_uuid"], "uuid_parsing"),
        ({"context": {"stress": SECRET}}, ["body", "context", "stress"], "bool_type"),
        ({"notes": SECRET}, ["body", "notes"], "extra_forbidden"),
    ],
)
def test_reading_validation_errors_do_not_echo_values(
    client, api_engine, family, overrides, loc, code
) -> None:
    response = client.post(
        readings_url(family["profile"]),
        json=_reading_body(**overrides),
        headers=bearer(api_engine, family["patient"]),
    )
    [error] = _assert_safe(response)
    assert error["loc"] == loc
    if code:
        assert error["type"] == code


@pytest.mark.parametrize(
    ("body", "loc", "code"),
    [
        (
            {
                "kind": "medication",
                "details": {**MINIMAL["medication"], "dose": SECRET},
            },
            ["body", "medication", "details", "dose"],
            "number_type",
        ),
        (
            {"kind": "medication", "details": {**MINIMAL["medication"], "name": 7319}},
            ["body", "medication", "details", "name"],
            "string_type",
        ),
        (
            {"kind": "symptom", "details": {**MINIMAL["symptom"], "severity": SECRET}},
            ["body", "symptom", "details", "severity"],
            "literal_error",
        ),
        (
            {"kind": "meal", "details": {**MINIMAL["meal"], "carbs_g": -7319}},
            ["body", "meal", "details", "carbs_g"],
            "greater_than_equal",
        ),
        (
            {"kind": "insulin", "details": {**MINIMAL["insulin"], "note": SECRET}},
            ["body", "insulin", "details", "note"],
            "extra_forbidden",
        ),
        ({"kind": SECRET, "details": {}}, ["body"], "union_tag_invalid"),
        (
            {"kind": "meal", "at": SECRET, "details": MINIMAL["meal"]},
            ["body", "meal", "at"],
            None,
        ),
    ],
)
def test_log_entry_validation_errors_do_not_echo_values(
    client, api_engine, family, body, loc, code
) -> None:
    response = client.post(
        logs_url(family["profile"]),
        json={"at": AT.isoformat(), **body},
        headers=bearer(api_engine, family["patient"]),
    )
    [error] = _assert_safe(response)
    assert error["loc"] == loc
    if code:
        assert error["type"] == code


def test_safe_errors_keep_schema_limits_only(client, api_engine, family) -> None:
    response = client.post(
        logs_url(family["profile"]),
        json={
            "kind": "insulin",
            "at": AT.isoformat(),
            "details": {**MINIMAL["insulin"], "dose_units": 7319},
        },
        headers=bearer(api_engine, family["patient"]),
    )
    [error] = _assert_safe(response)
    assert error["type"] == "less_than_equal"
    assert error["ctx"] == {"le": 1000.0}
    assert "7319" not in response.text

    tag = client.post(
        logs_url(family["profile"]),
        json={"kind": SECRET, "at": AT.isoformat(), "details": {}},
        headers=bearer(api_engine, family["patient"]),
    )
    [error] = _assert_safe(tag)
    assert set(error["ctx"]) == {"discriminator", "expected_tags"}


def test_patch_and_query_errors_do_not_echo_values(client, api_engine, family) -> None:
    headers = bearer(api_engine, family["patient"])
    reading = add_reading(client, api_engine, family["patient"], family["profile"])
    entry = add_log(client, api_engine, family["patient"], family["profile"])

    _assert_safe(
        client.patch(
            readings_url(family["profile"], reading["id"]),
            json={"value": SECRET, "unit": "mmol/L"},
            headers=headers,
        )
    )
    _assert_safe(
        client.patch(
            logs_url(family["profile"], entry["id"]),
            json={"details": {"carbs_g": SECRET}},
            headers=headers,
        )
    )
    _assert_safe(
        client.patch(
            logs_url(family["profile"], entry["id"]),
            json={"at": SECRET},
            headers=headers,
        )
    )
    _assert_safe(
        client.get(
            logs_url(family["profile"]), params={"kind": SECRET}, headers=headers
        )
    )
    _assert_safe(
        client.get(
            readings_url(family["profile"]),
            params={"measured_from": SECRET},
            headers=headers,
        )
    )


def test_malformed_json_is_refused_without_echo(client, api_engine, family) -> None:
    response = client.post(
        logs_url(family["profile"]),
        content=f'{{"kind": "meal", "details": {{"description": "{SECRET}"',
        headers={
            **bearer(api_engine, family["patient"]),
            "content-type": "application/json",
        },
    )
    [error] = _assert_safe(response)
    assert error["type"] == "json_invalid"


def test_other_endpoints_keep_the_default_validation_response(client) -> None:
    response = client.post(
        "/api/v1/auth/login", json={"email": SECRET, "password": SECRET}
    )
    assert response.status_code == 422
    assert all("msg" in error for error in response.json()["detail"])


def test_a_rejected_body_leaves_no_record_and_no_log_line(
    client, api_engine, family, caplog
) -> None:
    caplog.set_level("DEBUG")
    client.post(
        logs_url(family["profile"]),
        json={
            "kind": "medication",
            "at": AT.isoformat(),
            "details": {**MINIMAL["medication"], "dose": SECRET},
        },
        headers=bearer(api_engine, family["patient"]),
    )
    assert SECRET not in caplog.text
    exported, _ = export(client, api_engine, family["patient"])
    assert exported["log_entries"] == []
    assert SECRET not in json.dumps(exported)
