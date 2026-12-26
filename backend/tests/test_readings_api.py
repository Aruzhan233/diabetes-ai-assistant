"""DIP-25 Phase 3: glucose readings API.

Endpoints under /api/v1/patients/{patient_id}/readings (patient_id is a
PatientProfile id): create, list, detail, update, soft delete. Covers
authorization, unit conversion and validation, idempotency (including a real
concurrent race), author tracking, revisions, metadata-only audit rows and
the absence of classification.
"""

import json
import logging
import threading
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
import test_account_deletion as td
from app.api import readings as readings_api
from app.models.audit_log import AuditLog
from app.models.glucose_reading import GlucoseReading
from app.models.health_record_revision import HealthRecordRevision
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

api_engine = td.api_engine
client = td.client
configured_jwt_secret = td.configured_jwt_secret
audit_trigger = td.audit_trigger

ADULT_DOB = td.ADULT_DOB
MINOR_DOB = td.MINOR_DOB
MEASURED = datetime(2026, 12, 20, 7, 30, tzinfo=UTC)


# --- helpers -----------------------------------------------------------------


def url(profile_id: UUID, reading_id: UUID | None = None) -> str:
    base = f"/api/v1/patients/{profile_id}/readings"
    return base if reading_id is None else f"{base}/{reading_id}"


def bearer(engine, user_id: UUID) -> dict[str, str]:
    return td.auth(td.token(engine, user_id))


def body(**overrides) -> dict:
    values = {
        "value": 6.4,
        "unit": "mmol/L",
        "tag": "before_meal",
        "context": {"stress": True},
        "measured_at": MEASURED.isoformat(),
        "client_uuid": str(uuid4()),
    }
    values.update(overrides)
    return values


def post(client: TestClient, engine, actor, target, **overrides):
    """POST a reading for profile ``target`` as user ``actor``."""
    return client.post(
        url(target), json=body(**overrides), headers=bearer(engine, actor)
    )


def rows(engine, profile_id: UUID) -> list[GlucoseReading]:
    with Session(engine) as db:
        return db.scalars(
            select(GlucoseReading).where(GlucoseReading.profile_id == profile_id)
        ).all()


def revisions(engine, record_id) -> list[HealthRecordRevision]:
    with Session(engine) as db:
        return db.scalars(
            select(HealthRecordRevision)
            .where(HealthRecordRevision.record_id == UUID(str(record_id)))
            .order_by(HealthRecordRevision.at)
        ).all()


def actions(engine, prefix: str) -> list[AuditLog]:
    with Session(engine) as db:
        return db.scalars(
            select(AuditLog)
            .where(AuditLog.action.like(f"{prefix}%"))
            .order_by(AuditLog.at)
        ).all()


def count_readings(engine) -> int:
    with Session(engine) as db:
        return db.scalar(select(func.count()).select_from(GlucoseReading))


@pytest.fixture
def family(api_engine):
    """A minor patient, a consented full parent, an alerts-only parent and a
    verified doctor, all linked to the patient's profile."""
    patient, profile = td.add_patient(api_engine, MINOR_DOB)
    parent = td.add_user(api_engine, "parent")
    td.add_link(api_engine, profile, parent, consent=True)
    alerts_parent = td.add_user(api_engine, "parent")
    td.add_link(
        api_engine, profile, alerts_parent, consent=True, visibility="alerts_only"
    )
    doctor = td.add_user(api_engine, "doctor")
    td.add_link(api_engine, profile, doctor, role="doctor")
    return {
        "patient": patient,
        "profile": profile,
        "parent": parent,
        "alerts_parent": alerts_parent,
        "doctor": doctor,
    }


# --- create --------------------------------------------------------------------


def test_patient_creates_a_reading_in_mmol(client, api_engine, family) -> None:
    response = post(client, api_engine, family["patient"], family["profile"])

    assert response.status_code == 201
    data = response.json()
    assert Decimal(data["value_mmol"]) == Decimal("6.40")
    assert data["tag"] == "before_meal"
    assert data["context"] == {"stress": True}
    assert data["profile_id"] == str(family["profile"])
    assert data["created_by_id"] == str(family["patient"])
    assert datetime.fromisoformat(data["measured_at"]) == MEASURED
    assert "level" not in data  # no classification (DIP-26)

    [stored] = rows(api_engine, family["profile"])
    assert stored.level is None
    assert stored.value_mmol == Decimal("6.40")
    [revision] = revisions(api_engine, data["id"])
    assert revision.operation == "create" and revision.before is None
    assert [a.action for a in actions(api_engine, "health.")] == [
        "health.reading_created"
    ]


@pytest.mark.parametrize(
    ("value", "expected"),
    [(115.3, "6.40"), (115.4, "6.40"), (115.5, "6.41"), (20, "1.11"), (600, "33.30")],
)
def test_mg_dl_is_converted_with_decimal_half_up(
    client, api_engine, family, value, expected
) -> None:
    response = post(
        client,
        api_engine,
        family["patient"],
        family["profile"],
        value=value,
        unit="mg/dL",
    )
    assert response.status_code == 201
    assert Decimal(response.json()["value_mmol"]) == Decimal(expected)


@pytest.mark.parametrize(
    ("value", "unit", "code"),
    [
        (1.0, "mmol/L", "glucose_out_of_range"),
        (33.4, "mmol/L", "glucose_out_of_range"),
        (0.5, "mg/dL", "glucose_out_of_range"),
        (19, "mg/dL", "likely_unit_mixup"),
        (601, "mg/dL", "glucose_out_of_range"),
        (120, "mmol/L", "likely_unit_mixup"),
        (6.4, "mg/dL", "likely_unit_mixup"),
        (5000, "mmol/L", "glucose_out_of_range"),
    ],
)
def test_out_of_range_and_unit_mixups_are_refused(
    client, api_engine, family, value, unit, code
) -> None:
    response = post(
        client, api_engine, family["patient"], family["profile"], value=value, unit=unit
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == code
    assert count_readings(api_engine) == 0


@pytest.mark.parametrize(
    "overrides",
    [
        {"tag": "lunch"},
        {"unit": "mmol"},
        {"value": -1},
        {"value": 0},
        {"value": "NaN"},
        {"value": True},
        {"measured_at": "2026-12-20T07:30:00"},
        {"context": {"stress": "yes"}},
        {"context": {"carbs": 20}},
        {"client_uuid": "not-a-uuid"},
        {"profile_id": str(uuid4())},
        {"created_by_id": str(uuid4())},
        {"level": "urgent_low"},
        {"value_mmol": 6.4},
    ],
)
def test_invalid_payloads_are_refused(client, api_engine, family, overrides) -> None:
    response = post(
        client, api_engine, family["patient"], family["profile"], **overrides
    )
    assert response.status_code == 422
    assert count_readings(api_engine) == 0


def test_missing_required_fields_are_refused(client, api_engine, family) -> None:
    for field in ("value", "unit", "measured_at", "client_uuid"):
        payload = body()
        del payload[field]
        response = client.post(
            url(family["profile"]),
            json=payload,
            headers=bearer(api_engine, family["patient"]),
        )
        assert response.status_code == 422
    assert count_readings(api_engine) == 0


def test_empty_context_is_stored_as_none(client, api_engine, family) -> None:
    response = post(
        client, api_engine, family["patient"], family["profile"], context={}
    )
    assert response.status_code == 201
    assert response.json()["context"] is None


def test_parent_enters_a_reading_for_the_child(client, api_engine, family) -> None:
    response = post(client, api_engine, family["parent"], family["profile"])
    assert response.status_code == 201
    assert response.json()["created_by_id"] == str(family["parent"])

    [audit] = actions(api_engine, "health.")
    assert audit.actor_id == family["parent"]
    assert audit.details["relationship"] == "parent"
    listed = client.get(
        url(family["profile"]), headers=bearer(api_engine, family["patient"])
    )
    assert [r["created_by_id"] for r in listed.json()] == [str(family["parent"])]


# --- authorization -----------------------------------------------------------------


def test_who_may_read_and_write(client, api_engine, family) -> None:
    created = post(client, api_engine, family["patient"], family["profile"]).json()
    admin = td.add_user(api_engine, "admin")
    pending = td.add_user(api_engine, "doctor", status="PENDING_VERIFICATION")
    td.add_link(api_engine, family["profile"], pending, role="doctor")
    stranger, _ = td.add_patient(api_engine, ADULT_DOB)

    expected = {
        "patient": (200, 201),
        "parent": (200, 201),
        "alerts_parent": (403, 403),
        "doctor": (200, 403),
    }
    for name, (read, write) in expected.items():
        headers = bearer(api_engine, family[name])
        assert client.get(url(family["profile"]), headers=headers).status_code == read
        assert (
            client.get(
                url(family["profile"], created["id"]), headers=headers
            ).status_code
            == read
        )
        assert (
            post(client, api_engine, family[name], family["profile"]).status_code
            == write
        )

    for user_id in (admin, pending, stranger):
        headers = bearer(api_engine, user_id)
        assert client.get(url(family["profile"]), headers=headers).status_code == 403
        assert post(client, api_engine, user_id, family["profile"]).status_code == 403

    # Doctors never change a reading.
    doctor = bearer(api_engine, family["doctor"])
    patch = client.patch(
        url(family["profile"], created["id"]),
        json={"tag": "night"},
        headers=doctor,
    )
    assert patch.status_code == 403
    assert (
        client.delete(url(family["profile"], created["id"]), headers=doctor).status_code
        == 403
    )
    assert client.get(url(family["profile"])).status_code == 401


def test_parent_reads_but_does_not_write_for_an_adult(client, api_engine) -> None:
    patient, profile = td.add_patient(api_engine, ADULT_DOB)
    parent = td.add_user(api_engine, "parent")
    td.add_link(api_engine, profile, parent, consent=True)
    assert post(client, api_engine, patient, profile).status_code == 201

    headers = bearer(api_engine, parent)
    assert client.get(url(profile), headers=headers).status_code == 200
    assert post(client, api_engine, parent, profile).status_code == 403


def test_revoked_link_stops_reads_and_writes(client, api_engine, family) -> None:
    with Session(api_engine) as db:
        db.execute(
            text("UPDATE care_link SET status = 'revoked' WHERE member_id = :member"),
            {"member": family["parent"]},
        )
        db.commit()
    headers = bearer(api_engine, family["parent"])
    assert client.get(url(family["profile"]), headers=headers).status_code == 403
    assert (
        post(client, api_engine, family["parent"], family["profile"]).status_code == 403
    )


def test_non_owner_reads_are_audited_and_owner_reads_are_not(
    client, api_engine, family
) -> None:
    created = post(client, api_engine, family["patient"], family["profile"]).json()
    client.get(url(family["profile"]), headers=bearer(api_engine, family["patient"]))
    assert actions(api_engine, "medical.read") == []

    client.get(url(family["profile"]), headers=bearer(api_engine, family["doctor"]))
    client.get(
        url(family["profile"], created["id"]),
        headers=bearer(api_engine, family["parent"]),
    )
    reads = actions(api_engine, "medical.read")
    assert [(r.actor_id, r.details["resource"]) for r in reads] == [
        (family["doctor"], "glucose"),
        (family["parent"], "glucose"),
    ]


# --- idempotency ---------------------------------------------------------------------


def test_resending_the_same_reading_returns_it(client, api_engine, family) -> None:
    payload = body()
    headers = bearer(api_engine, family["patient"])
    first = client.post(url(family["profile"]), json=payload, headers=headers)
    # Same instant written in another timezone, value as a string: same reading.
    resend = dict(
        payload,
        value="6.40",
        measured_at=MEASURED.astimezone(timezone(timedelta(hours=5))).isoformat(),
    )
    second = client.post(url(family["profile"]), json=resend, headers=headers)

    assert first.status_code == 201 and second.status_code == 200
    assert second.json() == first.json()
    assert count_readings(api_engine) == 1
    assert len(revisions(api_engine, first.json()["id"])) == 1
    assert len(actions(api_engine, "health.")) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"value": 6.5},
        {"value": 6.4, "unit": "mg/dL", "_expect": "likely_unit_mixup"},
        {"tag": "fasting"},
        {"tag": None},
        {"context": {"stress": False}},
        {"measured_at": (MEASURED + timedelta(minutes=1)).isoformat()},
    ],
)
def test_resending_a_client_uuid_with_other_data_conflicts(
    client, api_engine, family, change
) -> None:
    payload = body()
    headers = bearer(api_engine, family["patient"])
    original = client.post(url(family["profile"]), json=payload, headers=headers)
    expected_code = change.pop("_expect", "idempotency_conflict")

    response = client.post(
        url(family["profile"]), json=dict(payload, **change), headers=headers
    )
    assert response.status_code in (409, 422)
    assert response.json()["detail"]["code"] == expected_code
    [stored] = rows(api_engine, family["profile"])
    assert str(stored.id) == original.json()["id"]
    assert stored.value_mmol == Decimal("6.40")


def test_a_deleted_client_uuid_is_not_recreated(client, api_engine, family) -> None:
    payload = body()
    headers = bearer(api_engine, family["patient"])
    created = client.post(url(family["profile"]), json=payload, headers=headers).json()
    assert (
        client.delete(
            url(family["profile"], created["id"]), headers=headers
        ).status_code
        == 204
    )
    again = client.post(url(family["profile"]), json=payload, headers=headers)
    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "reading_deleted"
    assert count_readings(api_engine) == 1


def test_the_same_client_uuid_may_exist_in_another_profile(client, api_engine) -> None:
    payload = body()
    for _ in range(2):
        patient, profile = td.add_patient(api_engine, ADULT_DOB)
        response = client.post(
            url(profile), json=payload, headers=bearer(api_engine, patient)
        )
        assert response.status_code == 201


def test_a_lost_insert_race_returns_the_winner(
    client, api_engine, family, monkeypatch
) -> None:
    # Simulate the race deterministically: the first lookup misses the row
    # that another request has already committed.
    payload = body()
    headers = bearer(api_engine, family["patient"])
    winner = client.post(url(family["profile"]), json=payload, headers=headers)
    original_lookup = readings_api._by_client_uuid
    calls = []

    def stale_lookup(db, profile_id, client_uuid):
        calls.append(client_uuid)
        return None if len(calls) == 1 else original_lookup(db, profile_id, client_uuid)

    monkeypatch.setattr(readings_api, "_by_client_uuid", stale_lookup)
    same = client.post(url(family["profile"]), json=payload, headers=headers)
    calls.clear()
    other = client.post(
        url(family["profile"]), json=dict(payload, value=7.0), headers=headers
    )

    assert same.status_code == 200 and same.json()["id"] == winner.json()["id"]
    assert other.status_code == 409
    assert other.json()["detail"]["code"] == "idempotency_conflict"
    assert count_readings(api_engine) == 1
    assert len(revisions(api_engine, winner.json()["id"])) == 1


def test_concurrent_identical_requests_store_one_reading(
    client, api_engine, family
) -> None:
    payload = body()
    headers = bearer(api_engine, family["patient"])
    statuses: list[int] = []
    barrier = threading.Barrier(4)

    def send() -> None:
        barrier.wait()
        statuses.append(
            client.post(
                url(family["profile"]), json=payload, headers=headers
            ).status_code
        )

    threads = [threading.Thread(target=send) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert sorted(statuses) == [200, 200, 200, 201]
    assert count_readings(api_engine) == 1
    [stored] = rows(api_engine, family["profile"])
    assert len(revisions(api_engine, stored.id)) == 1


# --- list and detail -------------------------------------------------------------------


def _seed(client, api_engine, family, offsets_minutes) -> list[dict]:
    created = []
    for minutes in offsets_minutes:
        response = post(
            client,
            api_engine,
            family["patient"],
            family["profile"],
            measured_at=(MEASURED + timedelta(minutes=minutes)).isoformat(),
        )
        assert response.status_code == 201
        created.append(response.json())
    return created


def test_list_is_newest_first_with_a_stable_tiebreak(
    client, api_engine, family
) -> None:
    created = _seed(client, api_engine, family, [0, 30, 30, 10])
    listed = client.get(
        url(family["profile"]), headers=bearer(api_engine, family["patient"])
    ).json()

    tied = sorted(
        (c["id"] for c in created if c["measured_at"] == created[1]["measured_at"]),
        reverse=True,
    )
    expected = [*tied, created[3]["id"], created[0]["id"]]
    assert [r["id"] for r in listed] == expected


def test_list_pagination_and_inclusive_date_filters(client, api_engine, family) -> None:
    _seed(client, api_engine, family, [0, 10, 20, 30, 40])
    headers = bearer(api_engine, family["patient"])

    def listed(**params):
        response = client.get(url(family["profile"]), params=params, headers=headers)
        assert response.status_code == 200
        return [
            int(
                (datetime.fromisoformat(r["measured_at"]) - MEASURED).total_seconds()
                // 60
            )
            for r in response.json()
        ]

    assert listed() == [40, 30, 20, 10, 0]
    assert listed(limit=2) == [40, 30]
    assert listed(limit=2, offset=2) == [20, 10]
    assert listed(limit=2, offset=4) == [0]
    assert listed(offset=10) == []
    assert listed(
        measured_from=(MEASURED + timedelta(minutes=10)).isoformat(),
        measured_to=(MEASURED + timedelta(minutes=30)).isoformat(),
    ) == [30, 20, 10]


@pytest.mark.parametrize(
    ("params", "code"),
    [
        ({"measured_from": "2026-12-20T07:00:00"}, "timezone_required"),
        ({"measured_to": "2026-12-20T07:00:00"}, "timezone_required"),
        (
            {
                "measured_from": "2026-12-21T00:00:00+00:00",
                "measured_to": "2026-12-20T00:00:00+00:00",
            },
            "invalid_range",
        ),
        ({"limit": 0}, None),
        ({"limit": 201}, None),
        ({"offset": -1}, None),
    ],
)
def test_invalid_list_parameters_are_refused(
    client, api_engine, family, params, code
) -> None:
    response = client.get(
        url(family["profile"]),
        params=params,
        headers=bearer(api_engine, family["patient"]),
    )
    assert response.status_code == 422
    if code:
        assert response.json()["detail"]["code"] == code


def test_readings_of_another_profile_are_never_returned(
    client, api_engine, family
) -> None:
    other_patient, other_profile = td.add_patient(api_engine, ADULT_DOB)
    foreign = post(client, api_engine, other_patient, other_profile).json()
    post(client, api_engine, family["patient"], family["profile"])
    headers = bearer(api_engine, family["patient"])

    listed = client.get(url(family["profile"]), headers=headers).json()
    assert foreign["id"] not in {r["id"] for r in listed}
    for method in ("get", "patch", "delete"):
        kwargs = {"json": {"tag": "night"}} if method == "patch" else {}
        response = getattr(client, method)(
            url(family["profile"], foreign["id"]), headers=headers, **kwargs
        )
        assert response.status_code == 404
    [stored] = rows(api_engine, other_profile)
    assert stored.deleted_at is None and stored.tag == "before_meal"


# --- update ------------------------------------------------------------------------------


def test_patch_updates_with_revision_and_author(client, api_engine, family) -> None:
    created = post(client, api_engine, family["patient"], family["profile"]).json()
    response = client.patch(
        url(family["profile"], created["id"]),
        json={"value": 180, "unit": "mg/dL", "tag": None, "context": {"sport": True}},
        headers=bearer(api_engine, family["parent"]),
    )

    assert response.status_code == 200
    data = response.json()
    assert Decimal(data["value_mmol"]) == Decimal("9.99")
    assert data["tag"] is None
    assert data["context"] == {"sport": True}
    assert data["created_by_id"] == str(family["patient"])  # author unchanged
    assert data["client_uuid"] == created["client_uuid"]
    assert data["updated_at"] > created["updated_at"]

    create, update = revisions(api_engine, created["id"])
    assert update.operation == "update"
    assert update.actor_id == family["parent"]
    assert update.before == create.after
    assert update.after["value_mmol"] == "9.99"
    assert [a.action for a in actions(api_engine, "health.")] == [
        "health.reading_created",
        "health.reading_updated",
    ]


@pytest.mark.parametrize(
    "patch",
    [
        {"value": None, "unit": "mmol/L"},
        {"value": 6.0},
        {"unit": "mg/dL"},
        {"measured_at": None},
        {"measured_at": "2026-12-20T08:00:00"},
        {"client_uuid": str(uuid4())},
        {"profile_id": str(uuid4())},
        {"created_by_id": str(uuid4())},
        {"deleted_at": "2026-12-20T08:00:00+00:00"},
        {"level": "low"},
        {"tag": "lunch"},
        {"context": {"carbs": 1}},
        {"value": 120, "unit": "mmol/L"},
        {"value": 50, "unit": "mmol/L"},
    ],
)
def test_invalid_patches_change_nothing(client, api_engine, family, patch) -> None:
    created = post(client, api_engine, family["patient"], family["profile"]).json()
    response = client.patch(
        url(family["profile"], created["id"]),
        json=patch,
        headers=bearer(api_engine, family["patient"]),
    )
    assert response.status_code == 422
    assert len(revisions(api_engine, created["id"])) == 1
    current = client.get(
        url(family["profile"], created["id"]),
        headers=bearer(api_engine, family["patient"]),
    ).json()
    assert current == created


def test_an_empty_or_unchanged_patch_records_nothing(
    client, api_engine, family
) -> None:
    created = post(client, api_engine, family["patient"], family["profile"]).json()
    headers = bearer(api_engine, family["patient"])
    for patch in ({}, {"tag": "before_meal"}, {"value": 6.4, "unit": "mmol/L"}):
        response = client.patch(
            url(family["profile"], created["id"]), json=patch, headers=headers
        )
        assert response.status_code == 200
        assert response.json() == created
    assert len(revisions(api_engine, created["id"])) == 1


# --- delete ------------------------------------------------------------------------------


def test_delete_is_soft_and_hides_the_reading(client, api_engine, family) -> None:
    kept = post(client, api_engine, family["patient"], family["profile"]).json()
    created = post(client, api_engine, family["patient"], family["profile"]).json()
    headers = bearer(api_engine, family["parent"])

    response = client.delete(url(family["profile"], created["id"]), headers=headers)
    assert response.status_code == 204
    assert response.content == b""

    stored = {str(r.id): r for r in rows(api_engine, family["profile"])}
    assert stored[created["id"]].deleted_by_id == family["parent"]
    assert stored[created["id"]].deleted_at is not None
    assert stored[kept["id"]].deleted_at is None

    patient = bearer(api_engine, family["patient"])
    listed = client.get(url(family["profile"]), headers=patient).json()
    assert [r["id"] for r in listed] == [kept["id"]]
    for method in ("get", "delete"):
        response = getattr(client, method)(
            url(family["profile"], created["id"]), headers=patient
        )
        assert response.status_code == 404
    patch = client.patch(
        url(family["profile"], created["id"]), json={"tag": "night"}, headers=patient
    )
    assert patch.status_code == 404

    create, delete = revisions(api_engine, created["id"])
    assert delete.operation == "delete"
    assert delete.before == create.after
    assert delete.after["deleted_by_id"] == str(family["parent"])


def test_unknown_reading_is_404(client, api_engine, family) -> None:
    headers = bearer(api_engine, family["patient"])
    missing = url(family["profile"], uuid4())
    assert client.get(missing, headers=headers).status_code == 404
    assert (
        client.patch(missing, json={"tag": "night"}, headers=headers).status_code == 404
    )
    assert client.delete(missing, headers=headers).status_code == 404


# --- privacy ---------------------------------------------------------------------------------


def test_audit_rows_and_logs_hold_no_glucose_values(
    client, api_engine, family, caplog
) -> None:
    caplog.set_level(logging.DEBUG)
    created = post(
        client, api_engine, family["parent"], family["profile"], value=7.77
    ).json()
    client.patch(
        url(family["profile"], created["id"]),
        json={"value": 8.88, "unit": "mmol/L"},
        headers=bearer(api_engine, family["parent"]),
    )
    client.delete(
        url(family["profile"], created["id"]),
        headers=bearer(api_engine, family["parent"]),
    )

    audit = actions(api_engine, "health.")
    assert [a.action for a in audit] == [
        "health.reading_created",
        "health.reading_updated",
        "health.reading_deleted",
    ]
    for row in audit:
        serialised = json.dumps(row.details)
        for value in ("7.77", "8.88", "before_meal", "stress"):
            assert value not in serialised
    for value in ("7.77", "8.88"):
        assert value not in caplog.text

    history = client.get(
        "/api/v1/me/access-history", headers=bearer(api_engine, family["patient"])
    )
    assert history.status_code == 200
    health_events = [e for e in history.json() if e["action"].startswith("health.")]
    assert len(health_events) == 3
    assert "7.77" not in history.text and "8.88" not in history.text
