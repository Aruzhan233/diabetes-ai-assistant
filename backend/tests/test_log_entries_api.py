"""DIP-25 Phase 4: log entries API (meal, insulin, activity, symptom, medication).

Endpoints under /api/v1/patients/{patient_id}/log-entries (patient_id is a
PatientProfile id). Covers every kind end to end, authorization, author
tracking, revisions, metadata-only audit rows, atomic rollback, soft delete,
account deletion, and migration b6d2f8a1c9e4 (details JSON -> JSONB).
"""

import importlib.util
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import test_account_deletion as td
import test_health_log_foundation as tf
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from app.core.database import Base
from app.models.audit_log import AuditLog
from app.models.health_record_revision import HealthRecordRevision
from app.models.log_entry import LogEntry
from app.services import health_records
from sqlalchemy import func, inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session
from test_log_entry_schemas import MINIMAL, OPTIONAL

api_engine = td.api_engine
client = td.client
configured_jwt_secret = td.configured_jwt_secret
audit_trigger = td.audit_trigger
migration_connection = tf.migration_connection

KINDS = list(MINIMAL)
AT = datetime(2026, 12, 20, 12, 30, tzinfo=UTC)
# A changed value for one field of each kind, for PATCH tests.
CHANGE = {
    "meal": {"carbs_g": 60},
    "insulin": {"dose_units": 5},
    "activity": {"duration_minutes": 45},
    "symptom": {"severity": "moderate"},
    "medication": {"dose": 850},
}
# Text that appears only inside details, never in audit rows or logs.
SECRETS = ["Rice with chicken", "Metformin", "Shakiness", "Walking", "Pen A"]


# --- helpers -----------------------------------------------------------------


def url(profile_id: UUID, entry_id=None) -> str:
    base = f"/api/v1/patients/{profile_id}/log-entries"
    return base if entry_id is None else f"{base}/{entry_id}"


def bearer(engine, user_id: UUID) -> dict[str, str]:
    return td.auth(td.token(engine, user_id))


def payload(kind: str, at: datetime = AT, **details) -> dict:
    return {
        "kind": kind,
        "at": at.isoformat(),
        "details": {**MINIMAL[kind], **details},
    }


def create(client, engine, actor, target, kind="meal", at=AT, **details):
    """POST an entry for profile ``target`` as user ``actor``."""
    return client.post(
        url(target), json=payload(kind, at, **details), headers=bearer(engine, actor)
    )


def revisions(engine, record_id) -> list[HealthRecordRevision]:
    with Session(engine) as db:
        return db.scalars(
            select(HealthRecordRevision)
            .where(HealthRecordRevision.record_id == UUID(str(record_id)))
            .order_by(HealthRecordRevision.at)
        ).all()


def audit(engine, prefix: str) -> list[AuditLog]:
    with Session(engine) as db:
        return db.scalars(
            select(AuditLog)
            .where(AuditLog.action.like(f"{prefix}%"))
            .order_by(AuditLog.at)
        ).all()


def entries(engine) -> list[LogEntry]:
    with Session(engine) as db:
        return db.scalars(select(LogEntry)).all()


def count(engine, model) -> int:
    with Session(engine) as db:
        return db.scalar(select(func.count()).select_from(model))


@pytest.fixture
def family(api_engine):
    """A minor patient with a consented full parent, an alerts-only parent
    and a verified doctor."""
    patient, profile = td.add_patient(api_engine, td.MINOR_DOB)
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


# --- full lifecycle per kind ------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_lifecycle_of_each_kind(client, api_engine, family, kind) -> None:
    patient = bearer(api_engine, family["patient"])
    created = create(
        client, api_engine, family["parent"], family["profile"], kind, **OPTIONAL[kind]
    )
    assert created.status_code == 201
    data = created.json()
    assert data["kind"] == kind
    assert data["details"] == {**MINIMAL[kind], **OPTIONAL[kind]}
    assert data["created_by_id"] == str(family["parent"])
    assert data["profile_id"] == str(family["profile"])
    assert data["legacy_value"] is None
    assert datetime.fromisoformat(data["at"]) == AT

    detail = client.get(url(family["profile"], data["id"]), headers=patient)
    assert detail.status_code == 200 and detail.json() == data
    listed = client.get(url(family["profile"]), headers=patient).json()
    assert [e["id"] for e in listed] == [data["id"]]

    patched = client.patch(
        url(family["profile"], data["id"]),
        json={"details": CHANGE[kind]},
        headers=patient,
    )
    assert patched.status_code == 200
    updated = patched.json()
    assert updated["details"] == {**MINIMAL[kind], **OPTIONAL[kind], **CHANGE[kind]}
    assert updated["created_by_id"] == str(family["parent"])  # author unchanged
    assert updated["updated_at"] > data["updated_at"]

    deleted = client.delete(url(family["profile"], data["id"]), headers=patient)
    assert deleted.status_code == 204 and deleted.content == b""

    assert (
        client.get(url(family["profile"], data["id"]), headers=patient).status_code
        == 404
    )
    assert client.get(url(family["profile"]), headers=patient).json() == []
    [row] = entries(api_engine)
    assert row.deleted_by_id == family["patient"] and row.deleted_at is not None

    create_rev, update_rev, delete_rev = revisions(api_engine, data["id"])
    assert [r.operation for r in (create_rev, update_rev, delete_rev)] == [
        "create",
        "update",
        "delete",
    ]
    assert [r.actor_id for r in (create_rev, update_rev, delete_rev)] == [
        family["parent"],
        family["patient"],
        family["patient"],
    ]
    assert create_rev.before is None
    assert create_rev.after["details"] == data["details"]
    assert update_rev.before == create_rev.after
    assert update_rev.after["details"] == updated["details"]
    assert delete_rev.before == update_rev.after
    assert delete_rev.after["deleted_by_id"] == str(family["patient"])
    assert [a.action for a in audit(api_engine, "health.")] == [
        "health.log_created",
        "health.log_updated",
        "health.log_deleted",
    ]


# --- create validation ----------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "glucose", "at": AT.isoformat(), "details": {}},
        {"kind": "meal", "at": AT.isoformat(), "details": {"description": "x"}},
        {"kind": "meal", "at": AT.isoformat(), "details": MINIMAL["insulin"]},
        {"kind": "meal", "at": "2026-12-20T12:30:00", "details": MINIMAL["meal"]},
        {"kind": "meal", "details": MINIMAL["meal"]},
        {"kind": "meal", "at": AT.isoformat()},
        {"kind": "meal", "at": AT.isoformat(), "details": None},
        {**payload("meal"), "value": "free text"},
        {**payload("meal"), "profile_id": str(uuid4())},
        {**payload("meal"), "created_by_id": str(uuid4())},
        {**payload("insulin"), "details": {**MINIMAL["insulin"], "dose_units": "4"}},
        {**payload("insulin"), "details": {**MINIMAL["insulin"], "recommended": 3}},
        {
            **payload("activity"),
            "details": {**MINIMAL["activity"], "glucose_before": 5},
        },
        [],
    ],
)
def test_invalid_entries_are_refused(client, api_engine, family, body) -> None:
    response = client.post(
        url(family["profile"]), json=body, headers=bearer(api_engine, family["patient"])
    )
    assert response.status_code == 422
    assert count(api_engine, LogEntry) == 0
    assert count(api_engine, HealthRecordRevision) == 0


# --- authorization ------------------------------------------------------------------------


def test_who_may_read_and_write(client, api_engine, family) -> None:
    created = create(client, api_engine, family["patient"], family["profile"]).json()
    admin = td.add_user(api_engine, "admin")
    pending = td.add_user(api_engine, "doctor", status="PENDING_VERIFICATION")
    td.add_link(api_engine, family["profile"], pending, role="doctor")
    stranger, _ = td.add_patient(api_engine, td.ADULT_DOB)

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
            create(client, api_engine, family[name], family["profile"]).status_code
            == write
        )

    for user_id in (admin, pending, stranger):
        headers = bearer(api_engine, user_id)
        assert client.get(url(family["profile"]), headers=headers).status_code == 403
        assert create(client, api_engine, user_id, family["profile"]).status_code == 403

    for name in ("doctor", "alerts_parent"):
        headers = bearer(api_engine, family[name])
        patch = client.patch(
            url(family["profile"], created["id"]),
            json={"details": {"notes": "x"}},
            headers=headers,
        )
        assert patch.status_code == 403
        delete = client.delete(url(family["profile"], created["id"]), headers=headers)
        assert delete.status_code == 403
    assert client.get(url(family["profile"])).status_code == 401
    assert len(revisions(api_engine, created["id"])) == 1


def test_revoked_link_and_adult_patient(client, api_engine, family) -> None:
    with Session(api_engine) as db:
        db.execute(
            text("UPDATE care_link SET status = 'revoked' WHERE member_id = :m"),
            {"m": family["parent"]},
        )
        db.commit()
    headers = bearer(api_engine, family["parent"])
    assert client.get(url(family["profile"]), headers=headers).status_code == 403
    assert (
        create(client, api_engine, family["parent"], family["profile"]).status_code
        == 403
    )

    patient, profile = td.add_patient(api_engine, td.ADULT_DOB)
    parent = td.add_user(api_engine, "parent")
    td.add_link(api_engine, profile, parent, consent=True)
    assert create(client, api_engine, patient, profile).status_code == 201
    assert (
        client.get(url(profile), headers=bearer(api_engine, parent)).status_code == 200
    )
    assert create(client, api_engine, parent, profile).status_code == 403


def test_non_owner_reads_are_audited(client, api_engine, family) -> None:
    create(client, api_engine, family["patient"], family["profile"])
    client.get(url(family["profile"]), headers=bearer(api_engine, family["patient"]))
    assert audit(api_engine, "medical.read") == []
    client.get(url(family["profile"]), headers=bearer(api_engine, family["doctor"]))
    [read] = audit(api_engine, "medical.read")
    assert read.actor_id == family["doctor"]
    assert read.details["resource"] == "logs"


def test_entries_of_another_profile_are_never_returned(
    client, api_engine, family
) -> None:
    other_patient, other_profile = td.add_patient(api_engine, td.ADULT_DOB)
    foreign = create(client, api_engine, other_patient, other_profile).json()
    headers = bearer(api_engine, family["patient"])
    assert client.get(url(family["profile"]), headers=headers).json() == []
    assert (
        client.get(url(family["profile"], foreign["id"]), headers=headers).status_code
        == 404
    )
    assert (
        client.patch(
            url(family["profile"], foreign["id"]),
            json={"details": {"notes": "x"}},
            headers=headers,
        ).status_code
        == 404
    )
    assert (
        client.delete(
            url(family["profile"], foreign["id"]), headers=headers
        ).status_code
        == 404
    )
    assert len(revisions(api_engine, foreign["id"])) == 1


# --- list --------------------------------------------------------------------------------


def _seed(client, api_engine, family, plan) -> list[dict]:
    return [
        create(
            client,
            api_engine,
            family["patient"],
            family["profile"],
            kind,
            AT + timedelta(minutes=minutes),
        ).json()
        for kind, minutes in plan
    ]


def test_list_filters_sorting_and_pagination(client, api_engine, family) -> None:
    created = _seed(
        client,
        api_engine,
        family,
        [("meal", 0), ("insulin", 10), ("meal", 20), ("activity", 20), ("symptom", 30)],
    )
    headers = bearer(api_engine, family["patient"])

    def ids(**params):
        response = client.get(url(family["profile"]), params=params, headers=headers)
        assert response.status_code == 200
        return [e["id"] for e in response.json()]

    tied = sorted([created[2]["id"], created[3]["id"]], reverse=True)
    newest_first = [created[4]["id"], *tied, created[1]["id"], created[0]["id"]]
    assert ids() == newest_first
    assert ids(limit=2) == newest_first[:2]
    assert ids(limit=2, offset=2) == newest_first[2:4]
    assert ids(offset=5) == []
    assert ids(kind="meal") == [created[2]["id"], created[0]["id"]]
    assert ids(kind="medication") == []
    assert ids(
        at_from=(AT + timedelta(minutes=10)).isoformat(),
        at_to=(AT + timedelta(minutes=20)).isoformat(),
    ) == [*tied, created[1]["id"]]
    assert ids(kind="meal", at_from=(AT + timedelta(minutes=1)).isoformat()) == [
        created[2]["id"]
    ]


@pytest.mark.parametrize(
    "params",
    [
        {"kind": "glucose"},
        {"kind": "MEAL"},
        {"at_from": "2026-12-20T12:00:00"},
        {"at_to": "2026-12-20T12:00:00"},
        {"at_from": "2026-12-21T00:00:00+00:00", "at_to": "2026-12-20T00:00:00+00:00"},
        {"limit": 0},
        {"limit": 201},
        {"offset": -1},
    ],
)
def test_invalid_list_parameters_are_refused(
    client, api_engine, family, params
) -> None:
    response = client.get(
        url(family["profile"]),
        params=params,
        headers=bearer(api_engine, family["patient"]),
    )
    assert response.status_code == 422


# --- patch -------------------------------------------------------------------------------


def test_patch_merges_details_and_clears_optional_fields(
    client, api_engine, family
) -> None:
    created = create(
        client,
        api_engine,
        family["patient"],
        family["profile"],
        "meal",
        **OPTIONAL["meal"],
    ).json()
    headers = bearer(api_engine, family["patient"])
    new_at = AT + timedelta(hours=1)
    response = client.patch(
        url(family["profile"], created["id"]),
        json={
            "at": new_at.isoformat(),
            "details": {"notes": None, "fat_g": None, "carbs_g": 50},
        },
        headers=headers,
    )
    assert response.status_code == 200
    details = response.json()["details"]
    assert "notes" not in details and "fat_g" not in details
    assert details["carbs_g"] == 50
    assert details["protein_g"] == OPTIONAL["meal"]["protein_g"]
    assert datetime.fromisoformat(response.json()["at"]) == new_at
    assert response.json()["kind"] == "meal"


@pytest.mark.parametrize(
    "patch",
    [
        {"kind": "insulin"},
        {"at": None},
        {"at": "2026-12-20T12:30:00"},
        {"details": None},
        {"details": {"carbs_g": None}},
        {"details": {"description": None}},
        {"details": {"carbs_g": "50"}},
        {"details": {"carbs_g": -1}},
        {"details": {"dose_units": 4}},
        {"details": {"unknown": 1}},
        {"value": "free text"},
        {"profile_id": str(uuid4())},
        {"created_by_id": str(uuid4())},
        {"deleted_at": AT.isoformat()},
    ],
)
def test_invalid_patches_change_nothing(client, api_engine, family, patch) -> None:
    created = create(client, api_engine, family["patient"], family["profile"]).json()
    headers = bearer(api_engine, family["patient"])
    response = client.patch(
        url(family["profile"], created["id"]), json=patch, headers=headers
    )
    assert response.status_code == 422
    assert (
        client.get(url(family["profile"], created["id"]), headers=headers).json()
        == created
    )
    assert len(revisions(api_engine, created["id"])) == 1


def test_patch_errors_name_fields_but_not_values(client, api_engine, family) -> None:
    created = create(client, api_engine, family["patient"], family["profile"]).json()
    response = client.patch(
        url(family["profile"], created["id"]),
        json={"details": {"carbs_g": "Metformin-secret"}},
        headers=bearer(api_engine, family["patient"]),
    )
    assert response.status_code == 422
    assert "Metformin-secret" not in response.text
    assert "Rice with chicken" not in response.text
    assert response.json()["detail"][0]["loc"] == ["body", "details", "carbs_g"]


@pytest.mark.parametrize("kind", KINDS)
def test_unchanged_patches_record_nothing(client, api_engine, family, kind) -> None:
    created = create(
        client, api_engine, family["patient"], family["profile"], kind
    ).json()
    headers = bearer(api_engine, family["patient"])
    for patch in (
        {},
        {"details": {}},
        {"details": MINIMAL[kind]},
        {"at": AT.isoformat()},
    ):
        response = client.patch(
            url(family["profile"], created["id"]), json=patch, headers=headers
        )
        assert response.status_code == 200
        assert response.json() == created
    assert len(revisions(api_engine, created["id"])) == 1
    assert len(audit(api_engine, "health.")) == 1


def test_a_legacy_entry_is_readable_and_needs_valid_details_to_change(
    client, api_engine, family
) -> None:
    # Rows written before DIP-25 may have free text and arbitrary details.
    with Session(api_engine) as db:
        legacy = LogEntry(
            profile_id=family["profile"],
            kind="meal",
            value="porridge",
            details={"bread_units": 3},
            at=AT,
        )
        db.add(legacy)
        db.commit()
        legacy_id = legacy.id
    headers = bearer(api_engine, family["patient"])
    read = client.get(url(family["profile"], legacy_id), headers=headers).json()
    assert read["legacy_value"] == "porridge"
    assert read["details"] == {"bread_units": 3}
    assert read["created_by_id"] is None

    refused = client.patch(
        url(family["profile"], legacy_id),
        json={"details": MINIMAL["meal"]},
        headers=headers,
    )
    assert refused.status_code == 422  # bread_units is not part of the schema
    fixed = client.patch(
        url(family["profile"], legacy_id),
        json={"details": {**MINIMAL["meal"], "bread_units": None}},
        headers=headers,
    )
    assert fixed.status_code == 200
    assert fixed.json()["details"] == MINIMAL["meal"]
    assert fixed.json()["legacy_value"] == "porridge"


# --- delete --------------------------------------------------------------------------------


def test_deleted_entries_stay_hidden_and_unchangeable(
    client, api_engine, family
) -> None:
    kept = create(
        client, api_engine, family["patient"], family["profile"], "symptom"
    ).json()
    gone = create(
        client, api_engine, family["patient"], family["profile"], "meal"
    ).json()
    headers = bearer(api_engine, family["parent"])
    assert (
        client.delete(url(family["profile"], gone["id"]), headers=headers).status_code
        == 204
    )

    for kind in (None, "meal"):
        params = {"kind": kind} if kind else {}
        listed = client.get(
            url(family["profile"]), params=params, headers=headers
        ).json()
        assert gone["id"] not in {e["id"] for e in listed}
    assert (
        client.get(url(family["profile"], gone["id"]), headers=headers).status_code
        == 404
    )
    assert (
        client.patch(
            url(family["profile"], gone["id"]),
            json={"details": {"notes": "x"}},
            headers=headers,
        ).status_code
        == 404
    )
    assert (
        client.delete(url(family["profile"], gone["id"]), headers=headers).status_code
        == 404
    )
    assert count(api_engine, LogEntry) == 2
    assert [r.operation for r in revisions(api_engine, gone["id"])] == [
        "create",
        "delete",
    ]
    assert [r.operation for r in revisions(api_engine, kept["id"])] == ["create"]


def test_unknown_entry_is_404(client, api_engine, family) -> None:
    headers = bearer(api_engine, family["patient"])
    missing = url(family["profile"], uuid4())
    assert client.get(missing, headers=headers).status_code == 404
    assert (
        client.patch(missing, json={"details": {}}, headers=headers).status_code == 404
    )
    assert client.delete(missing, headers=headers).status_code == 404


# --- atomicity -------------------------------------------------------------------------------


def _break_revisions(monkeypatch) -> None:
    def invalid(**fields):
        return HealthRecordRevision(**{**fields, "operation": "purge"})

    monkeypatch.setattr(health_records, "HealthRecordRevision", invalid)


def _break_audit(monkeypatch) -> None:
    def invalid(**fields):
        return AuditLog(**{**fields, "action": "health." + "x" * 200})

    monkeypatch.setattr(health_records, "AuditLog", invalid)


@pytest.mark.parametrize("breaker", [_break_revisions, _break_audit])
def test_a_failed_revision_or_audit_rolls_the_request_back(
    client, api_engine, family, monkeypatch, breaker
) -> None:
    created = create(client, api_engine, family["patient"], family["profile"]).json()
    headers = bearer(api_engine, family["patient"])
    breaker(monkeypatch)

    with pytest.raises((IntegrityError, DBAPIError)):
        create(client, api_engine, family["patient"], family["profile"], "insulin")
    with pytest.raises((IntegrityError, DBAPIError)):
        client.patch(
            url(family["profile"], created["id"]),
            json={"details": {"carbs_g": 99}},
            headers=headers,
        )
    with pytest.raises((IntegrityError, DBAPIError)):
        client.delete(url(family["profile"], created["id"]), headers=headers)
    monkeypatch.undo()

    [row] = entries(api_engine)
    assert row.deleted_at is None
    assert row.details == MINIMAL["meal"]
    assert [r.operation for r in revisions(api_engine, created["id"])] == ["create"]
    assert len(audit(api_engine, "health.")) == 1


# --- privacy and account deletion ---------------------------------------------------------------


def test_audit_rows_and_logs_hold_no_medical_values(
    client, api_engine, family, caplog
) -> None:
    caplog.set_level(logging.DEBUG)
    for kind in KINDS:
        created = create(
            client,
            api_engine,
            family["parent"],
            family["profile"],
            kind,
            **OPTIONAL[kind],
        ).json()
        client.patch(
            url(family["profile"], created["id"]),
            json={"details": CHANGE[kind]},
            headers=bearer(api_engine, family["parent"]),
        )
        client.delete(
            url(family["profile"], created["id"]),
            headers=bearer(api_engine, family["parent"]),
        )

    rows = audit(api_engine, "health.")
    assert len(rows) == 15
    for row in rows:
        assert set(row.details) == {
            "record_type",
            "record_id",
            "revision_id",
            "relationship",
        }
        serialised = json.dumps(row.details)
        for secret in [*SECRETS, "rapid_acting", "carbs", "dose"]:
            assert secret not in serialised
    for secret in SECRETS:
        assert secret not in caplog.text

    history = client.get(
        "/api/v1/me/access-history", headers=bearer(api_engine, family["patient"])
    )
    assert (
        len([e for e in history.json() if e["action"].startswith("health.log_")]) == 15
    )
    for secret in SECRETS:
        assert secret not in history.text


def test_account_deletion_keeps_entries_and_revisions(client, api_engine) -> None:
    patient, profile = td.add_patient(api_engine, td.ADULT_DOB)
    for kind in KINDS:
        assert create(client, api_engine, patient, profile, kind).status_code == 201
    created = client.get(url(profile), headers=bearer(api_engine, patient)).json()
    client.delete(url(profile, created[0]["id"]), headers=bearer(api_engine, patient))
    before = td.snapshot(api_engine, ["log_entry", "health_record_revision"])

    response = td.delete_me(
        client, bearer(api_engine, patient)["Authorization"].split()[1]
    )
    assert response.status_code == 204
    assert td.snapshot(api_engine, ["log_entry", "health_record_revision"]) == before
    assert count(api_engine, LogEntry) == 5
    assert count(api_engine, HealthRecordRevision) == 6


# --- migration b6d2f8a1c9e4 ---------------------------------------------------------------------


MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "b6d2f8a1c9e4_log_entry_details_jsonb.py"
)


def _run(connection, step: str) -> None:
    spec = importlib.util.spec_from_file_location(
        "migration_b6d2f8a1c9e4", MIGRATION_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, step)()


def _details_type(connection) -> str:
    return connection.scalar(
        text(
            "SELECT data_type FROM information_schema.columns WHERE table_schema ="
            " current_schema() AND table_name = 'log_entry' AND column_name = 'details'"
        )
    )


def test_details_migration_keeps_every_value(migration_connection) -> None:
    connection = migration_connection
    assert _details_type(connection) == "jsonb"
    _run(connection, "downgrade")
    assert _details_type(connection) == "json"

    owner_id, profile_id = uuid4(), uuid4()
    connection.execute(
        text(
            'INSERT INTO "user" (id, email, password_hash, role, language, created_at)'
            " VALUES (:id, :email, 'x', 'patient', 'ru', now())"
        ),
        {"id": owner_id, "email": f"{owner_id}@example.test"},
    )
    connection.execute(
        text(
            "INSERT INTO patient_profile (id, user_id, units, language, updated_at)"
            " VALUES (:id, :user, 'mmol/L', 'ru', now())"
        ),
        {"id": profile_id, "user": owner_id},
    )
    documents = [
        None,
        "null",
        '{"carbs_g": 45, "description": "Rice", "nested": {"a": [1, 2.5, true]}}',
        '{"text": "Привет \\u00e9", "empty": {}, "list": []}',
        '{"b": 1,   "a": 2}',
    ]
    ids = []
    for document in documents:
        entry_id = uuid4()
        ids.append(entry_id)
        connection.execute(
            text(
                "INSERT INTO log_entry (id, profile_id, kind, value, details, at,"
                " created_at, updated_at) VALUES (:id, :profile, 'meal', 'legacy',"
                " CAST(:details AS json), now(), now(), now())"
            ),
            {"id": entry_id, "profile": profile_id, "details": document},
        )

    def values():
        return [
            connection.execute(
                text(
                    "SELECT details::text, details IS NULL, value FROM log_entry WHERE id = :id"
                ),
                {"id": entry_id},
            ).one()
            for entry_id in ids
        ]

    def as_jsonb():
        return [
            connection.scalar(
                text("SELECT details::jsonb FROM log_entry WHERE id = :id"),
                {"id": entry_id},
            )
            for entry_id in ids
        ]

    before = as_jsonb()
    nulls_before = [row[1] for row in values()]
    _run(connection, "upgrade")
    assert _details_type(connection) == "jsonb"
    assert as_jsonb() == before
    assert [row[1] for row in values()] == nulls_before
    assert all(row[2] == "legacy" for row in values())

    context = MigrationContext.configure(connection, opts={"compare_type": True})
    assert compare_metadata(context, Base.metadata) == []

    # Round trip back to JSON keeps the content too.
    _run(connection, "downgrade")
    assert as_jsonb() == before
    _run(connection, "upgrade")
    assert as_jsonb() == before
    assert inspect(connection).has_table("health_record_revision")
