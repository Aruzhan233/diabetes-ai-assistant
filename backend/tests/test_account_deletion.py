"""Stage 4: account deletion keeps medical history.

Covers patient deletion (adult and minor), parent, doctor and admin deletion,
the last-guardian rule (account deletion and DELETE /links/{id}), concurrent
deletions, alert recipients and transaction rollback. Every profile id here
differs from its owner's user id.
"""

import hashlib
import random
import time as clock
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
import test_auth_users as shared
from app.api.dependencies import _check_access
from app.core.security import create_access_token, hash_password
from app.models.alert import Alert
from app.models.alert_delivery import AlertDelivery
from app.models.audit_log import AuditLog
from app.models.care_link import CareLink
from app.models.device_token import DeviceToken
from app.models.glucose_reading import GlucoseReading
from app.models.health_record_revision import HealthRecordRevision
from app.models.invite_code import InviteCode
from app.models.log_entry import LogEntry
from app.models.patient_profile import PatientProfile
from app.models.reminder import Reminder
from app.models.risk_prediction import RiskPrediction
from app.models.user import DOCTOR_PENDING_VERIFICATION, DOCTOR_VERIFIED, User
from app.services import account_deletion, guardianship
from app.services.admin import bootstrap_admin
from app.services.alert_routing import alert_recipients
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

api_engine = shared.api_engine
client = shared.client
configured_jwt_secret = shared.configured_jwt_secret

PASSWORD = "correct-horse-battery"
PASSWORD_HASH = hash_password(PASSWORD)
TODAY = date.today()
ADULT_DOB = date(1990, 1, 1)
MINOR_DOB = TODAY.replace(year=TODAY.year - 12, day=min(TODAY.day, 28))

ALL_TABLES = [
    "user",
    "patient_profile",
    "care_link",
    "invite_code",
    "device_token",
    "glucose_reading",
    "log_entry",
    "risk_prediction",
    "reminder",
    "alert",
    "alert_delivery",
    "audit_log",
    "health_record_revision",
]
MEDICAL_TABLES = [
    "glucose_reading",
    "log_entry",
    "risk_prediction",
    "reminder",
    "alert",
    "alert_delivery",
    "health_record_revision",
]

# Same body as migration 7bc852a31982: the API test schema is built with
# create_all, so the append-only trigger is installed here.
AUDIT_TRIGGER_SQL = [
    """
    CREATE FUNCTION reject_audit_log_mutation()
    RETURNS trigger AS $$
    BEGIN
        IF TG_OP = 'UPDATE'
            AND pg_trigger_depth() > 1
            AND OLD.actor_id IS NOT NULL
            AND NEW.actor_id IS NULL
            AND (to_jsonb(NEW) - 'actor_id')
                IS NOT DISTINCT FROM (to_jsonb(OLD) - 'actor_id')
            AND NOT EXISTS (
                SELECT 1 FROM "user" AS referenced_user
                WHERE referenced_user.id = OLD.actor_id
            )
        THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'audit_log is append-only; % is not allowed', TG_OP
            USING ERRCODE = '55000';
    END;
    $$ LANGUAGE plpgsql
    """,
    """
    CREATE TRIGGER trg_audit_log_append_only
    BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION reject_audit_log_mutation()
    """,
]


@pytest.fixture(autouse=True)
def audit_trigger(api_engine) -> None:
    with api_engine.begin() as connection:
        for statement in AUDIT_TRIGGER_SQL:
            connection.execute(text(statement))


# --- helpers -----------------------------------------------------------------


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def add_user(engine, role: str, *, status: str | None = None) -> UUID:
    with Session(engine) as db:
        user = User(
            email=f"{role}-{uuid4().hex[:10]}@example.com",
            password_hash=PASSWORD_HASH,
            role=role,
        )
        db.add(user)
        db.flush()
        if role == "doctor":
            user.doctor_verification_status = status or DOCTOR_VERIFIED
        db.commit()
        return user.id


def add_patient(engine, dob: date | None) -> tuple[UUID, UUID]:
    user_id = add_user(engine, "patient")
    with Session(engine) as db:
        profile = PatientProfile(
            user_id=user_id, created_by_id=user_id, date_of_birth=dob
        )
        db.add(profile)
        db.commit()
        assert profile.id != user_id
        return user_id, profile.id


def add_ownerless_child(engine, creator_id: UUID, dob: date | None = MINOR_DOB) -> UUID:
    """A profile without an account (as left by a minor's account deletion)."""
    with Session(engine) as db:
        profile = PatientProfile(
            user_id=None, created_by_id=creator_id, date_of_birth=dob
        )
        db.add(profile)
        db.commit()
        return profile.id


def add_link(
    engine,
    profile_id: UUID,
    member_id: UUID,
    role: str = "parent",
    *,
    consent: bool = False,
    visibility: str = "full",
) -> UUID:
    with Session(engine) as db:
        link = CareLink(
            profile_id=profile_id,
            member_id=member_id,
            role=role,
            visibility=visibility,
            legal_representative_consent=consent,
        )
        db.add(link)
        db.commit()
        return link.id


def add_history(engine, profile_id: UUID, recipient_id: UUID) -> None:
    """One row of every medical table, with an alert delivered to ``recipient_id``.

    ``recipient_id`` also entered the reading and soft-deleted the log entry
    (DIP-25 metadata and revisions), so deleting that account must keep them.
    """
    with Session(engine) as db:
        now = datetime.now(UTC)
        reading = GlucoseReading(
            profile_id=profile_id,
            client_uuid=uuid4(),
            value_mmol=Decimal("3.10"),
            measured_at=now,
            created_by_id=recipient_id,
        )
        entry = LogEntry(
            profile_id=profile_id,
            kind="meal",
            value="stage-4",
            created_by_id=recipient_id,
            deleted_at=now,
            deleted_by_id=recipient_id,
        )
        db.add_all([reading, entry])
        db.flush()
        db.add_all(
            [
                HealthRecordRevision(
                    record_type="glucose_reading",
                    record_id=reading.id,
                    profile_id=profile_id,
                    operation="create",
                    actor_id=recipient_id,
                    after={"value_mmol": "3.10"},
                ),
                HealthRecordRevision(
                    record_type="log_entry",
                    record_id=entry.id,
                    profile_id=profile_id,
                    operation="delete",
                    actor_id=recipient_id,
                    before={"deleted_at": None},
                    after={"deleted_at": now.isoformat()},
                ),
                RiskPrediction(
                    profile_id=profile_id,
                    night_date=TODAY,
                    risk_level="high",
                    model_version="test",
                ),
                Reminder(profile_id=profile_id, kind="medication", time=time(8, 0)),
            ]
        )
        db.flush()
        alert = Alert(reading_id=reading.id, level="low")
        db.add(alert)
        db.flush()
        db.add(AlertDelivery(alert_id=alert.id, recipient_id=recipient_id))
        db.commit()


def add_device(engine, user_id: UUID) -> None:
    with Session(engine) as db:
        db.add(DeviceToken(user_id=user_id, token=f"device-{uuid4()}", platform="ios"))
        db.commit()


def token(engine, user_id: UUID) -> str:
    with Session(engine) as db:
        return create_access_token(user_id, db.get(User, user_id).role)


def delete_me(client: TestClient, bearer: str, password: str = PASSWORD):
    return client.request(
        "DELETE", "/api/v1/users/me", headers=auth(bearer), json={"password": password}
    )


def snapshot(engine, tables: list[str]) -> dict[str, list]:
    """Every row of each table as JSON, for byte-level before/after comparison."""
    with engine.connect() as connection:
        return {
            table: connection.execute(
                text(
                    "SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY t.id), '[]') "
                    f'FROM "{table}" t'
                )
            ).scalar_one()
            for table in tables
        }


def audit_rows(engine) -> list[dict]:
    return snapshot(engine, ["audit_log"])["audit_log"]


def new_audit_actions(engine, before: list[dict]) -> list[str]:
    known = {row["id"] for row in before}
    return sorted(row["action"] for row in audit_rows(engine) if row["id"] not in known)


def can_read(engine, member_id: UUID, profile_id: UUID, resource: str = "glucose"):
    with Session(engine) as db:
        actor = db.get(User, member_id)
        try:
            _check_access(db, actor, profile_id, resource=resource)
        except HTTPException as exc:
            assert exc.status_code == 403
            return False
        finally:
            db.rollback()
        return True


def link_status(engine, link_id: UUID) -> str:
    with Session(engine) as db:
        return db.get(CareLink, link_id).status


def recipients(engine, profile_id: UUID) -> set[UUID]:
    with Session(engine) as db:
        return {
            user.id for user in alert_recipients(db, db.get(PatientProfile, profile_id))
        }


def active_guardians(engine, profile_id: UUID) -> list[UUID]:
    with Session(engine) as db:
        return [link.member_id for link in guardianship.guardian_links(db, profile_id)]


def trigger_definitions(engine) -> tuple[str, str]:
    with engine.connect() as connection:
        return (
            connection.execute(
                text("SELECT pg_get_functiondef('reject_audit_log_mutation'::regproc)")
            ).scalar_one(),
            connection.execute(
                text(
                    "SELECT pg_get_triggerdef(oid) FROM pg_trigger "
                    "WHERE tgname = 'trg_audit_log_append_only' "
                    "AND tgrelid = 'audit_log'::regclass"
                )
            ).scalar_one(),
        )


def wait_for_lock_waiters(engine, count: int, timeout: float = 15.0) -> None:
    """Block until ``count`` other sessions are waiting for a row lock."""
    deadline = clock.monotonic() + timeout
    with engine.connect() as connection:
        while clock.monotonic() < deadline:
            waiting = connection.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE datname = current_database() AND pid <> pg_backend_pid() "
                    "AND wait_event_type = 'Lock' AND query ILIKE '%FOR UPDATE%'"
                )
            ).scalar_one()
            if waiting >= count:
                return
            connection.rollback()
            clock.sleep(0.05)
    pytest.fail(f"expected {count} sessions waiting for a lock")


class RowLock:
    """Hold FOR UPDATE locks from a separate connection until released."""

    def __init__(self, engine, sql: str, **params) -> None:
        self.connection = engine.connect()
        self.connection.execute(text(sql), params).all()

    def release(self) -> None:
        self.connection.commit()
        self.connection.close()


def lock_profile_rows(engine, *profile_ids: UUID) -> RowLock:
    return RowLock(
        engine,
        "SELECT id FROM patient_profile WHERE id = ANY(:ids) ORDER BY id FOR UPDATE",
        ids=list(profile_ids),
    )


def run_concurrently(calls, holder: RowLock, engine) -> list:
    """Start all calls, prove they wait for ``holder``'s lock, then release it."""
    calls = list(calls)
    random.shuffle(calls)
    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        futures = [pool.submit(call) for call in calls]
        try:
            wait_for_lock_waiters(engine, len(calls))
            assert not any(future.done() for future in futures)
        finally:
            holder.release()
        return [future.result(timeout=30) for future in futures]


# --- patient: adult ------------------------------------------------------------


def test_adult_patient_deletion_keeps_history_and_revokes_every_link(
    client: TestClient, api_engine
) -> None:
    patient_id, profile_id = add_patient(api_engine, ADULT_DOB)
    consented = add_user(api_engine, "parent")
    unconsented = add_user(api_engine, "parent")
    doctor = add_user(api_engine, "doctor")
    links = [
        add_link(api_engine, profile_id, consented, consent=True),
        add_link(api_engine, profile_id, unconsented, visibility="alerts_only"),
        add_link(api_engine, profile_id, doctor, "doctor"),
    ]
    add_history(api_engine, profile_id, consented)
    add_device(api_engine, patient_id)
    add_device(api_engine, consented)
    with Session(api_engine) as db:
        db.add_all(
            [
                InviteCode(
                    profile_id=profile_id,
                    code=f"unused-{uuid4()}",
                    for_role="parent",
                    expires_at=datetime.now(UTC) + timedelta(hours=5),
                ),
                InviteCode(
                    profile_id=profile_id,
                    code=f"used-{uuid4()}",
                    for_role="doctor",
                    used=True,
                    expires_at=datetime.now(UTC) + timedelta(hours=5),
                ),
            ]
        )
        db.add(
            AuditLog(actor_id=patient_id, action="test.history", target_id=profile_id)
        )
        db.commit()
    assert recipients(api_engine, profile_id) == {patient_id, consented, unconsented}

    medical_before = snapshot(api_engine, MEDICAL_TABLES)
    audit_before = audit_rows(api_engine)
    triggers_before = trigger_definitions(api_engine)
    bearer = token(api_engine, patient_id)
    with Session(api_engine) as db:
        email = db.get(User, patient_id).email

    assert delete_me(client, bearer).status_code == 204

    # The account can no longer be used.
    assert client.get("/api/v1/users/me", headers=auth(bearer)).status_code == 401
    login = client.post(
        "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
    )
    assert login.status_code == 401
    assert delete_me(client, bearer).status_code == 401

    with Session(api_engine) as db:
        placeholder = db.get(User, patient_id)
        assert placeholder.deleted_at is not None
        assert placeholder.password_hash is None
        assert placeholder.email == f"deleted-{patient_id}@deleted.invalid"
        assert placeholder.language == "ru"
        assert placeholder.role == "patient"
        profile = db.get(PatientProfile, profile_id)
        assert profile.user_id is None
        assert profile.created_by_id == patient_id
        assert profile.date_of_birth == ADULT_DOB

        invites = {row.used: row for row in db.scalars(select(InviteCode)).all()}
        assert invites[False].expires_at <= datetime.now(UTC)
        assert invites[True].expires_at > datetime.now(UTC)
        tokens = db.scalars(select(DeviceToken.user_id)).all()
        assert tokens == [consented]

    # Medical history, including alert deliveries, is byte-identical.
    assert snapshot(api_engine, MEDICAL_TABLES) == medical_before
    # Every link is revoked and kept; nobody can read the profile any more.
    assert [link_status(api_engine, link) for link in links] == ["revoked"] * 3
    for member in (consented, unconsented, doctor):
        assert not can_read(api_engine, member, profile_id, "alerts")
    assert recipients(api_engine, profile_id) == set()

    # Audit: earlier rows unchanged (actor_id included); new rows appended.
    after = audit_rows(api_engine)
    assert all(row in after for row in audit_before)
    assert len(after) == len(audit_before) + 5
    assert new_audit_actions(api_engine, audit_before) == [
        "account.deleted",
        "profile.detached",
        "sharing.revoked",
        "sharing.revoked",
        "sharing.revoked",
    ]
    assert trigger_definitions(api_engine) == triggers_before
    with api_engine.connect() as connection:
        for statement in (
            "UPDATE audit_log SET action = 'tampered'",
            "UPDATE audit_log SET actor_id = NULL",
            "DELETE FROM audit_log",
        ):
            with pytest.raises(DBAPIError, match="append-only"):
                connection.execute(text(statement))
            connection.rollback()

    # The same email can register again: a new account with no access to the
    # kept profile.
    again = client.post(
        "/api/v1/auth/register", json={"email": email, "password": PASSWORD}
    )
    assert again.status_code == 201
    new_id = UUID(again.json()["id"])
    assert new_id != patient_id
    assert not can_read(api_engine, new_id, profile_id)


def test_deleted_account_audit_rows_record_the_deletion(
    client: TestClient, api_engine
) -> None:
    patient_id, profile_id = add_patient(api_engine, ADULT_DOB)
    parent = add_user(api_engine, "parent")
    add_link(api_engine, profile_id, parent, consent=True)
    add_device(api_engine, patient_id)

    assert delete_me(client, token(api_engine, patient_id)).status_code == 204

    with Session(api_engine) as db:
        rows = {
            row.action: row
            for row in db.scalars(
                select(AuditLog).where(AuditLog.actor_id == patient_id)
            )
        }
    deleted = rows["account.deleted"]
    assert deleted.target_id == patient_id
    assert deleted.details == {
        "role": "patient",
        "links_revoked": 1,
        "guardian_links_preserved": 0,
        "device_tokens_removed": 1,
        "invites_expired": 0,
        "profile_detached": True,
    }
    assert rows["profile.detached"].target_id == profile_id
    assert rows["sharing.revoked"].details["reason"] == "account_deleted"
    # No personal data (email) in the audit details.
    assert "@" not in str(deleted.details)


def test_deletion_requires_the_current_password(client: TestClient, api_engine) -> None:
    patient_id, _ = add_patient(api_engine, ADULT_DOB)
    bearer = token(api_engine, patient_id)
    before = snapshot(api_engine, ALL_TABLES)

    assert delete_me(client, bearer, "wrong-password-123").status_code == 403
    missing = client.request("DELETE", "/api/v1/users/me", headers=auth(bearer))
    assert missing.status_code == 422
    extra = client.request(
        "DELETE",
        "/api/v1/users/me",
        headers=auth(bearer),
        json={"password": PASSWORD, "user_id": str(uuid4())},
    )
    assert extra.status_code == 422
    assert (
        client.request(
            "DELETE", "/api/v1/users/me", json={"password": PASSWORD}
        ).status_code
        == 401
    )

    assert snapshot(api_engine, ALL_TABLES) == before


# --- patient: minor --------------------------------------------------------------


def test_minor_deletion_makes_the_profile_guardian_managed(
    client: TestClient, api_engine
) -> None:
    minor_id, profile_id = add_patient(api_engine, MINOR_DOB)
    full = add_user(api_engine, "parent")
    alerts_only = add_user(api_engine, "parent")
    unconsented = add_user(api_engine, "parent")
    doctor = add_user(api_engine, "doctor")
    kept_full = add_link(api_engine, profile_id, full, consent=True)
    kept_alerts = add_link(
        api_engine, profile_id, alerts_only, consent=True, visibility="alerts_only"
    )
    dropped_parent = add_link(api_engine, profile_id, unconsented)
    dropped_doctor = add_link(api_engine, profile_id, doctor, "doctor")
    add_history(api_engine, profile_id, full)
    medical_before = snapshot(api_engine, MEDICAL_TABLES)
    audit_before = audit_rows(api_engine)

    assert delete_me(client, token(api_engine, minor_id)).status_code == 204

    # Consented parents keep their links, untouched by the generic revoke step.
    with Session(api_engine) as db:
        for link_id in (kept_full, kept_alerts):
            link = db.get(CareLink, link_id)
            assert link.status == "active" and link.revoked_at is None
        assert db.get(PatientProfile, profile_id).user_id is None
    assert link_status(api_engine, dropped_parent) == "revoked"
    assert link_status(api_engine, dropped_doctor) == "revoked"

    assert can_read(api_engine, full, profile_id, "glucose")
    assert can_read(api_engine, alerts_only, profile_id, "alerts")
    assert not can_read(api_engine, alerts_only, profile_id, "glucose")
    assert not can_read(api_engine, unconsented, profile_id, "alerts")
    assert not can_read(api_engine, doctor, profile_id, "glucose")

    assert recipients(api_engine, profile_id) == {full, alerts_only}
    assert snapshot(api_engine, MEDICAL_TABLES) == medical_before
    assert new_audit_actions(api_engine, audit_before) == [
        "account.deleted",
        "profile.detached",
        "profile.guardian_managed",
        "sharing.revoked",
        "sharing.revoked",
    ]


def test_ownerless_profile_takes_no_new_links_from_invitations(
    client: TestClient, api_engine
) -> None:
    minor_id, profile_id = add_patient(api_engine, MINOR_DOB)
    guardian = add_user(api_engine, "parent")
    add_link(api_engine, profile_id, guardian, consent=True)
    assert delete_me(client, token(api_engine, minor_id)).status_code == 204

    raw = {"parent": uuid4().hex * 2, "register": uuid4().hex * 2}
    with Session(api_engine) as db:
        for code in raw.values():
            db.add(
                InviteCode(
                    profile_id=profile_id,
                    code=hashlib.sha256(code.encode()).hexdigest(),
                    for_role="parent",
                    expires_at=datetime.now(UTC) + timedelta(hours=1),
                )
            )
        db.commit()
    newcomer = add_user(api_engine, "parent")
    accepted = client.post(
        "/api/v1/invites/accept",
        headers=auth(token(api_engine, newcomer)),
        json={"code": raw["parent"], "legal_representative_consent": True},
    )
    assert accepted.status_code == 403
    registered = client.post(
        "/api/v1/auth/register-with-invitation",
        json={
            "email": "late-parent@example.com",
            "password": PASSWORD,
            "code": raw["register"],
            "legal_representative_consent": True,
        },
    )
    assert registered.status_code == 403
    assert active_guardians(api_engine, profile_id) == [guardian]


def test_unknown_birth_date_counts_as_minor(client: TestClient, api_engine) -> None:
    patient_id, profile_id = add_patient(api_engine, None)
    guardian = add_user(api_engine, "parent")
    link_id = add_link(api_engine, profile_id, guardian, consent=True)

    assert delete_me(client, token(api_engine, patient_id)).status_code == 204

    assert link_status(api_engine, link_id) == "active"
    assert recipients(api_engine, profile_id) == {guardian}


def test_minor_without_a_consented_parent_is_treated_like_an_adult(
    client: TestClient, api_engine
) -> None:
    minor_id, profile_id = add_patient(api_engine, MINOR_DOB)
    parent = add_user(api_engine, "parent")
    link_id = add_link(api_engine, profile_id, parent, consent=False)
    audit_before = audit_rows(api_engine)

    assert delete_me(client, token(api_engine, minor_id)).status_code == 204

    assert link_status(api_engine, link_id) == "revoked"
    assert recipients(api_engine, profile_id) == set()
    assert "profile.guardian_managed" not in new_audit_actions(api_engine, audit_before)


# --- parent ----------------------------------------------------------------------


def test_parent_with_three_children_revokes_only_their_own_links(
    client: TestClient, api_engine
) -> None:
    parent = add_user(api_engine, "parent")
    other = add_user(api_engine, "parent")
    doctor = add_user(api_engine, "doctor")
    child1_user, child1 = add_patient(api_engine, MINOR_DOB)
    child2_user, child2 = add_patient(api_engine, ADULT_DOB)
    child3 = add_ownerless_child(api_engine, parent)
    mine = [
        add_link(api_engine, child1, parent, consent=True),
        add_link(api_engine, child2, parent),
        add_link(api_engine, child3, parent, consent=True),
    ]
    theirs = [
        add_link(api_engine, child1, other, consent=True),
        add_link(api_engine, child3, other, consent=True),
        add_link(api_engine, child1, doctor, "doctor"),
    ]
    for child in (child1, child2, child3):
        add_history(api_engine, child, parent)
    add_device(api_engine, parent)
    assert recipients(api_engine, child1) == {child1_user, parent, other}
    assert recipients(api_engine, child2) == {child2_user, parent}
    assert recipients(api_engine, child3) == {parent, other}
    kept_before = snapshot(api_engine, ["patient_profile", *MEDICAL_TABLES])

    assert delete_me(client, token(api_engine, parent)).status_code == 204

    assert [link_status(api_engine, link) for link in mine] == ["revoked"] * 3
    assert [link_status(api_engine, link) for link in theirs] == ["active"] * 3
    assert snapshot(api_engine, ["patient_profile", *MEDICAL_TABLES]) == kept_before
    assert recipients(api_engine, child1) == {child1_user, other}
    assert recipients(api_engine, child2) == {child2_user}
    assert recipients(api_engine, child3) == {other}
    assert can_read(api_engine, other, child3)
    assert can_read(api_engine, doctor, child1)
    assert not can_read(api_engine, parent, child1)


def test_sole_guardian_of_a_child_without_an_account_cannot_delete(
    client: TestClient, api_engine
) -> None:
    parent = add_user(api_engine, "parent")
    unconsented = add_user(api_engine, "parent")
    _owned_user, owned = add_patient(api_engine, MINOR_DOB)
    child = add_ownerless_child(api_engine, parent)
    add_link(api_engine, child, parent, consent=True)
    # An unconsented parent link does not count as a guardian.
    add_link(api_engine, child, unconsented, consent=False)
    add_link(api_engine, owned, parent, consent=True)
    add_device(api_engine, parent)
    add_history(api_engine, child, parent)
    before = snapshot(api_engine, ALL_TABLES)

    response = delete_me(client, token(api_engine, parent))

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert set(detail) == {"message", "profile_ids"}
    assert detail["profile_ids"] == [str(child)]
    assert snapshot(api_engine, ALL_TABLES) == before


def test_parent_may_delete_when_the_child_has_their_own_account(
    client: TestClient, api_engine
) -> None:
    parent = add_user(api_engine, "parent")
    child_user, child = add_patient(api_engine, MINOR_DOB)
    add_link(api_engine, child, parent, consent=True)

    assert delete_me(client, token(api_engine, parent)).status_code == 204

    assert recipients(api_engine, child) == {child_user}
    with Session(api_engine) as db:
        assert db.get(PatientProfile, child).user_id == child_user


def test_last_guardian_cannot_revoke_their_link_on_an_ownerless_profile(
    client: TestClient, api_engine
) -> None:
    first = add_user(api_engine, "parent")
    second = add_user(api_engine, "parent")
    child = add_ownerless_child(api_engine, first)
    first_link = add_link(api_engine, child, first, consent=True)
    second_link = add_link(api_engine, child, second, consent=True)

    assert (
        client.delete(
            f"/api/v1/links/{second_link}", headers=auth(token(api_engine, second))
        ).status_code
        == 204
    )
    refused = client.delete(
        f"/api/v1/links/{first_link}", headers=auth(token(api_engine, first))
    )
    assert refused.status_code == 409
    assert refused.json()["detail"]["profile_ids"] == [str(child)]
    assert link_status(api_engine, first_link) == "active"


def test_minor_owner_cannot_revoke_their_last_guardian(
    client: TestClient, api_engine
) -> None:
    # Stage 6 (D8) replaces the earlier rule that let a minor owner revoke any
    # parent link: the last consented guardian of a minor stays linked.
    patient_id, profile_id = add_patient(api_engine, MINOR_DOB)
    parent = add_user(api_engine, "parent")
    link_id = add_link(api_engine, profile_id, parent, consent=True)

    response = client.delete(
        f"/api/v1/links/{link_id}", headers=auth(token(api_engine, patient_id))
    )

    assert response.status_code == 409
    assert link_status(api_engine, link_id) == "active"


def test_adult_patient_owner_still_revokes_parent_links_freely(
    client: TestClient, api_engine
) -> None:
    patient_id, profile_id = add_patient(api_engine, ADULT_DOB)
    parent = add_user(api_engine, "parent")
    link_id = add_link(api_engine, profile_id, parent, consent=True)

    response = client.delete(
        f"/api/v1/links/{link_id}", headers=auth(token(api_engine, patient_id))
    )

    assert response.status_code == 204
    assert link_status(api_engine, link_id) == "revoked"


# --- doctor and admin ------------------------------------------------------------


@pytest.mark.parametrize("status", [DOCTOR_VERIFIED, DOCTOR_PENDING_VERIFICATION])
def test_doctor_deletion_revokes_links_and_leaves_admin_lists(
    client: TestClient, api_engine, status: str
) -> None:
    doctor = add_user(api_engine, "doctor", status=status)
    patient_id, profile_id = add_patient(api_engine, ADULT_DOB)
    link_id = add_link(api_engine, profile_id, doctor, "doctor")
    admin = add_user(api_engine, "admin")
    admin_auth = auth(token(api_engine, admin))

    assert delete_me(client, token(api_engine, doctor)).status_code == 204

    assert link_status(api_engine, link_id) == "revoked"
    listed = client.get("/api/v1/admin/doctors", headers=admin_auth).json()
    assert str(doctor) not in {row["id"] for row in listed}
    for action in ("verify", "reject"):
        response = client.post(
            f"/api/v1/admin/doctors/{doctor}/{action}", headers=admin_auth
        )
        assert response.status_code == 404
    with Session(api_engine) as db:
        placeholder = db.get(User, doctor)
        assert placeholder.doctor_verification_status == status
        assert db.get(PatientProfile, profile_id).user_id == patient_id


def test_last_active_admin_cannot_be_deleted(client: TestClient, api_engine) -> None:
    first = add_user(api_engine, "admin")
    assert delete_me(client, token(api_engine, first)).status_code == 409

    second = add_user(api_engine, "admin")
    assert delete_me(client, token(api_engine, first)).status_code == 204
    response = delete_me(client, token(api_engine, second))
    assert response.status_code == 409
    with Session(api_engine) as db:
        assert db.get(User, second).deleted_at is None


def test_bootstrap_ignores_deleted_admins(api_engine) -> None:
    with Session(api_engine) as db:
        placeholder_id = uuid4()
        db.add(
            User(
                id=placeholder_id,
                email=f"deleted-{placeholder_id}@deleted.invalid",
                password_hash=None,
                role="admin",
                deleted_at=datetime.now(UTC),
            )
        )
        db.commit()
        admin = bootstrap_admin(db, "new-admin@example.com", "a-long-admin-password")
        assert admin.role == "admin"


# --- concurrency -----------------------------------------------------------------


def test_two_guardians_deleting_at_once_leave_exactly_one(
    client: TestClient, api_engine
) -> None:
    for _ in range(10):
        first = add_user(api_engine, "parent")
        second = add_user(api_engine, "parent")
        child = add_ownerless_child(api_engine, first)
        add_link(api_engine, child, first, consent=True)
        add_link(api_engine, child, second, consent=True)
        tokens = {first: token(api_engine, first), second: token(api_engine, second)}

        holder = lock_profile_rows(api_engine, child)
        results = run_concurrently(
            [
                lambda member=member, tokens=tokens: (
                    member,
                    delete_me(client, tokens[member]).status_code,
                )
                for member in (first, second)
            ],
            holder,
            api_engine,
        )

        statuses = dict(results)
        assert sorted(statuses.values()) == [204, 409]
        survivor = next(member for member, code in statuses.items() if code == 409)
        assert active_guardians(api_engine, child) == [survivor]
        with Session(api_engine) as db:
            assert db.get(User, survivor).deleted_at is None


def test_account_deletion_races_with_link_revocation(
    client: TestClient, api_engine
) -> None:
    first = add_user(api_engine, "parent")
    second = add_user(api_engine, "parent")
    child = add_ownerless_child(api_engine, first)
    add_link(api_engine, child, first, consent=True)
    second_link = add_link(api_engine, child, second, consent=True)
    first_token, second_token = token(api_engine, first), token(api_engine, second)

    holder = lock_profile_rows(api_engine, child)
    results = run_concurrently(
        [
            lambda: ("delete", delete_me(client, first_token).status_code),
            lambda: (
                "revoke",
                client.delete(
                    f"/api/v1/links/{second_link}", headers=auth(second_token)
                ).status_code,
            ),
        ],
        holder,
        api_engine,
    )

    assert sorted(code for _, code in results) == [204, 409]
    assert len(active_guardians(api_engine, child)) == 1


def test_minor_deletion_races_with_their_only_guardian_leaving(
    client: TestClient, api_engine
) -> None:
    minor_id, profile_id = add_patient(api_engine, MINOR_DOB)
    guardian = add_user(api_engine, "parent")
    add_link(api_engine, profile_id, guardian, consent=True)
    minor_token, guardian_token = (
        token(api_engine, minor_id),
        token(api_engine, guardian),
    )
    audit_before = audit_rows(api_engine)

    holder = lock_profile_rows(api_engine, profile_id)
    results = dict(
        run_concurrently(
            [
                lambda: ("minor", delete_me(client, minor_token).status_code),
                lambda: ("guardian", delete_me(client, guardian_token).status_code),
            ],
            holder,
            api_engine,
        )
    )

    assert results["minor"] == 204
    guardians = active_guardians(api_engine, profile_id)
    managed = "profile.guardian_managed" in new_audit_actions(api_engine, audit_before)
    if results["guardian"] == 409:
        # The minor went first: the profile is guardian-managed and keeps them.
        assert managed and guardians == [guardian]
    else:
        # The guardian went first: no guardian remained, adult-like outcome.
        assert results["guardian"] == 204
        assert not managed and guardians == []


def test_double_deletion_of_one_account_succeeds_once(
    client: TestClient, api_engine
) -> None:
    patient_id, _ = add_patient(api_engine, ADULT_DOB)
    bearer = token(api_engine, patient_id)

    holder = RowLock(
        api_engine, 'SELECT id FROM "user" WHERE id = :id FOR UPDATE', id=patient_id
    )
    results = run_concurrently(
        [lambda: delete_me(client, bearer).status_code] * 2, holder, api_engine
    )

    assert sorted(results) == [204, 401]
    with Session(api_engine) as db:
        deleted_rows = db.scalars(
            select(AuditLog).where(AuditLog.action == "account.deleted")
        ).all()
        assert len(deleted_rows) == 1


def test_concurrent_admin_deletions_keep_one_admin(
    client: TestClient, api_engine
) -> None:
    first, second = add_user(api_engine, "admin"), add_user(api_engine, "admin")
    tokens = [token(api_engine, first), token(api_engine, second)]

    holder = RowLock(
        api_engine, """SELECT id FROM "user" WHERE role = 'admin' FOR UPDATE"""
    )
    results = run_concurrently(
        [
            lambda bearer=bearer: delete_me(client, bearer).status_code
            for bearer in tokens
        ],
        holder,
        api_engine,
    )

    assert sorted(results) == [204, 409]
    with Session(api_engine) as db:
        active = db.scalars(
            select(User).where(User.role == "admin", User.deleted_at.is_(None))
        ).all()
        assert len(active) == 1


def test_a_held_lock_times_out_cleanly(
    client: TestClient, api_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(guardianship, "LOCK_TIMEOUT_MS", 700)
    parent = add_user(api_engine, "parent")
    child = add_ownerless_child(api_engine, parent)
    other = add_user(api_engine, "parent")
    add_link(api_engine, child, parent, consent=True)
    add_link(api_engine, child, other, consent=True)
    before = snapshot(api_engine, ALL_TABLES)

    holder = lock_profile_rows(api_engine, child)
    try:
        started = clock.monotonic()
        response = delete_me(client, token(api_engine, parent))
        waited = clock.monotonic() - started
    finally:
        holder.release()

    assert response.status_code == 503
    assert waited >= 0.6
    assert snapshot(api_engine, ALL_TABLES) == before


# --- rollback --------------------------------------------------------------------


def test_a_failure_mid_deletion_changes_nothing(
    client: TestClient, api_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    minor_id, profile_id = add_patient(api_engine, MINOR_DOB)
    guardian = add_user(api_engine, "parent")
    doctor = add_user(api_engine, "doctor")
    add_link(api_engine, profile_id, guardian, consent=True)
    add_link(api_engine, profile_id, doctor, "doctor")
    add_device(api_engine, minor_id)
    add_history(api_engine, profile_id, guardian)
    with Session(api_engine) as db:
        db.add(
            InviteCode(
                profile_id=profile_id,
                code=f"pending-{uuid4()}",
                for_role="doctor",
                expires_at=datetime.now(UTC) + timedelta(hours=3),
            )
        )
        db.commit()
    before = snapshot(api_engine, ALL_TABLES)
    real_audit = account_deletion._audit

    def failing_audit(db, actor_id, action, target_id, details=None):
        if action == "account.deleted":
            raise RuntimeError("simulated failure at the final audit step")
        real_audit(db, actor_id, action, target_id, details)

    monkeypatch.setattr(account_deletion, "_audit", failing_audit)

    with pytest.raises(RuntimeError, match="simulated failure"):
        delete_me(client, token(api_engine, minor_id))

    assert snapshot(api_engine, ALL_TABLES) == before


# --- alert recipients ------------------------------------------------------------


def test_alert_recipients_include_only_active_authorised_people(api_engine) -> None:
    patient_id, minor = add_patient(api_engine, MINOR_DOB)
    consented = add_user(api_engine, "parent")
    alerts_only = add_user(api_engine, "parent")
    unconsented = add_user(api_engine, "parent")
    revoked = add_user(api_engine, "parent")
    doctor = add_user(api_engine, "doctor")
    add_link(api_engine, minor, consented, consent=True)
    add_link(api_engine, minor, alerts_only, consent=True, visibility="alerts_only")
    add_link(api_engine, minor, unconsented)
    add_link(api_engine, minor, doctor, "doctor")
    revoked_link = add_link(api_engine, minor, revoked, consent=True)
    with Session(api_engine) as db:
        link = db.get(CareLink, revoked_link)
        link.status, link.revoked_at = "revoked", datetime.now(UTC)
        db.commit()

    assert recipients(api_engine, minor) == {patient_id, consented, alerts_only}

    # For an adult, consent is not required; doctors are still excluded.
    adult_id, adult = add_patient(api_engine, ADULT_DOB)
    add_link(api_engine, adult, unconsented)
    add_link(api_engine, adult, doctor, "doctor")
    assert recipients(api_engine, adult) == {adult_id, unconsented}

    # A deleted account is never a recipient, even with a link left active.
    with Session(api_engine) as db:
        user = db.get(User, consented)
        user.email = f"deleted-{consented}@deleted.invalid"
        user.password_hash = None
        user.deleted_at = datetime.now(UTC)
        db.commit()
    assert recipients(api_engine, minor) == {patient_id, alerts_only}
