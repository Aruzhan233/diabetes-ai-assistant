from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Annotated
from uuid import UUID, uuid4

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from jose import jwt
from pydantic import SecretStr
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.orm import Session, sessionmaker

from app.api.dependencies import (
    _check_access,
    get_current_user,
    get_db,
    require_access,
    require_roles,
)
from app.core.config import settings
from app.core.database import Base
from app.core.security import create_access_token, decode_access_token
from app.models.alert import Alert
from app.models.alert_delivery import AlertDelivery
from app.models.audit_log import AuditLog
from app.models.care_link import CareLink
from app.models.device_token import DeviceToken
from app.models.glucose_reading import GlucoseReading
from app.models.invite_code import InviteCode
from app.models.log_entry import LogEntry
from app.models.patient_profile import PatientProfile
from app.models.reminder import Reminder
from app.models.risk_prediction import RiskPrediction
from app.models.user import User
from main import app

TEST_JWT_SECRET = "api-test-only-secret-key-with-more-than-32-bytes"


@pytest.fixture(autouse=True)
def configured_jwt_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", SecretStr(TEST_JWT_SECRET))


@pytest.fixture
def api_engine():
    test_url = settings.TEST_DATABASE_URL
    if not test_url:
        pytest.fail(
            "TEST_DATABASE_URL is required; refusing to use DATABASE_URL",
            pytrace=False,
        )
    try:
        parsed_url = make_url(test_url)
    except ArgumentError:
        pytest.fail("TEST_DATABASE_URL is malformed; details hidden", pytrace=False)
    if parsed_url.database != "diabetes_test":
        pytest.fail(
            "TEST_DATABASE_URL must target the dedicated 'diabetes_test' database",
            pytrace=False,
        )
    if parsed_url.drivername != "postgresql+psycopg":
        pytest.fail(
            "TEST_DATABASE_URL must use the postgresql+psycopg driver",
            pytrace=False,
        )

    schema = f"test_auth_{uuid4().hex}"
    setup_engine = create_engine(parsed_url)
    with setup_engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    setup_engine.dispose()

    engine = create_engine(parsed_url)

    @event.listens_for(engine, "connect")
    def set_search_path(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute(f'SET search_path TO "{schema}"')
        cursor.close()
        dbapi_connection.commit()

    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        engine.dispose()
        cleanup_engine = create_engine(parsed_url)
        with cleanup_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        cleanup_engine.dispose()


@pytest.fixture
def client(api_engine):
    test_session = sessionmaker(
        bind=api_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )

    def override_get_db():
        db = test_session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_db, None)


def register(client: TestClient, email: str, **fields):
    body = {"email": email, "password": "correct-horse-battery"}
    body.update(fields)
    return client.post("/api/v1/auth/register", json=body)


def login(client: TestClient, email: str, password: str = "correct-horse-battery"):
    return client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )


def test_registration_creates_patient_and_hashes_password(
    client: TestClient,
    api_engine,
) -> None:
    response = register(
        client,
        "Patient@Example.com",
        profile={
            "diabetes_type": "1",
            "treatment_type": "insulin",
            "units": "mg/dL",
            "language": "kk",
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["email"] == "patient@example.com"
    assert body["role"] == "patient"
    assert "password_hash" not in body
    assert "password" not in body

    with Session(api_engine) as db:
        user = db.scalar(select(User).where(User.email == body["email"]))
        profile = db.get(PatientProfile, user.id)
        assert user.password_hash != "correct-horse-battery"
        assert profile.diabetes_type == "1"
        assert profile.treatment_type == "insulin"
        assert profile.units == "mg/dL"
        assert profile.language == "kk"


def test_duplicate_email_is_rejected(client: TestClient) -> None:
    email = "duplicate@example.com"
    assert register(client, email).status_code == 201

    response = register(client, email.upper())

    assert response.status_code == 409
    assert response.json()["detail"] == "An account with this email already exists"


def test_public_registration_rejects_privileged_role(client: TestClient) -> None:
    response = register(client, "role@example.com", role="admin")

    assert response.status_code == 422


def test_successful_login_returns_token_and_safe_user(client: TestClient) -> None:
    register(client, "login@example.com")

    response = login(client, "login@example.com")

    assert response.status_code == 200
    body = response.json()
    claims = decode_access_token(body["access_token"])
    assert body["token_type"] == "bearer"
    assert claims["sub"] == body["user"]["id"]
    assert claims["role"] == "patient"
    assert "password_hash" not in body["user"]
    assert "password" not in body["user"]


@pytest.mark.parametrize(
    "email,password",
    [
        ("unknown@example.com", "correct-horse-battery"),
        ("existing@example.com", "wrong-password"),
    ],
)
def test_invalid_login_uses_generic_unauthorized_response(
    client: TestClient,
    email: str,
    password: str,
) -> None:
    register(client, "existing@example.com")

    response = login(client, email, password)

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid email or password"


@pytest.mark.parametrize("path", ["/api/v1/users/me", "/api/v1/users/me/profile"])
def test_protected_endpoints_reject_missing_token(
    client: TestClient,
    path: str,
) -> None:
    response = client.get(path)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("token_kind", ["malformed", "expired"])
def test_protected_endpoint_rejects_invalid_or_expired_token(
    client: TestClient,
    token_kind: str,
) -> None:
    if token_kind == "malformed":
        token = "not.a.valid-token"
    else:
        now = datetime.now(UTC)
        token = jwt.encode(
            {
                "sub": str(uuid4()),
                "role": "patient",
                "iat": now - timedelta(minutes=10),
                "exp": now - timedelta(minutes=1),
            },
            TEST_JWT_SECRET,
            algorithm="HS256",
        )

    response = client.get(
        "/api/v1/users/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401


def test_current_user_returns_safe_public_fields(client: TestClient) -> None:
    register(client, "me@example.com")
    token = login(client, "me@example.com").json()["access_token"]

    response = client.get(
        "/api/v1/users/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json()["email"] == "me@example.com"
    assert response.json()["role"] == "patient"
    assert "password_hash" not in response.json()
    assert "password" not in response.json()


def test_missing_user_for_valid_token_is_rejected(client: TestClient) -> None:
    now = datetime.now(UTC)
    token = jwt.encode(
        {
            "sub": str(uuid4()),
            "role": "patient",
            "iat": now,
            "exp": now + timedelta(minutes=5),
        },
        TEST_JWT_SECRET,
        algorithm="HS256",
    )

    response = client.get(
        "/api/v1/users/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401


def test_database_role_is_authoritative_over_jwt_role(
    client: TestClient,
    api_engine,
) -> None:
    registration = register(client, "role-claim@example.com").json()
    now = datetime.now(UTC)
    token = jwt.encode(
        {
            "sub": registration["id"],
            "role": "admin",
            "iat": now,
            "exp": now + timedelta(minutes=5),
        },
        TEST_JWT_SECRET,
        algorithm="HS256",
    )

    response = client.get(
        "/api/v1/users/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json()["role"] == "patient"


def test_patient_profile_can_be_retrieved(client: TestClient) -> None:
    register(
        client,
        "profile@example.com",
        profile={"diabetes_type": "2", "units": "mmol/L"},
    )
    token = login(client, "profile@example.com").json()["access_token"]

    response = client.get(
        "/api/v1/users/me/profile",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json()["diabetes_type"] == "2"
    assert response.json()["units"] == "mmol/L"
    assert "password_hash" not in response.json()


def test_patient_profile_can_be_updated(client: TestClient) -> None:
    register(client, "profile-update@example.com")
    token = login(client, "profile-update@example.com").json()["access_token"]

    response = client.patch(
        "/api/v1/users/me/profile",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "diabetes_type": "1",
            "treatment_type": "tablets",
            "units": "mg/dL",
            "thresholds": {"low": 70, "high": 180},
            "quiet_hours": {"start": "22:00", "end": "07:00"},
        },
    )

    assert response.status_code == 200
    assert response.json()["diabetes_type"] == "1"
    assert response.json()["treatment_type"] == "tablets"
    assert response.json()["units"] == "mg/dL"
    assert response.json()["thresholds"] == {"low": 70, "high": 180}
    assert response.json()["quiet_hours"] == {"start": "22:00", "end": "07:00"}


def test_profile_partial_update_preserves_unspecified_fields(
    client: TestClient,
) -> None:
    register(
        client,
        "partial-profile@example.com",
        profile={
            "diabetes_type": "1",
            "treatment_type": "insulin",
            "units": "mmol/L",
            "thresholds": {"low": 3.9},
        },
    )
    token = login(client, "partial-profile@example.com").json()["access_token"]

    response = client.patch(
        "/api/v1/users/me/profile",
        headers={"Authorization": f"Bearer {token}"},
        json={"units": "mg/dL"},
    )

    assert response.status_code == 200
    assert response.json()["units"] == "mg/dL"
    assert response.json()["diabetes_type"] == "1"
    assert response.json()["treatment_type"] == "insulin"
    assert response.json()["thresholds"] == {"low": 3.9}


def test_empty_profile_patch_preserves_all_existing_fields(
    client: TestClient,
) -> None:
    register(
        client,
        "empty-patch-profile@example.com",
        profile={
            "diabetes_type": "2",
            "treatment_type": "tablets",
            "units": "mg/dL",
            "language": "kk",
            "thresholds": {"low": 70, "high": 180},
            "quiet_hours": {"start": "22:00", "end": "07:00"},
        },
    )
    token = login(client, "empty-patch-profile@example.com").json()["access_token"]

    response = client.patch(
        "/api/v1/users/me/profile",
        headers={"Authorization": f"Bearer {token}"},
        json={},
    )

    assert response.status_code == 200
    assert response.json()["diabetes_type"] == "2"
    assert response.json()["treatment_type"] == "tablets"
    assert response.json()["units"] == "mg/dL"
    assert response.json()["language"] == "kk"
    assert response.json()["thresholds"] == {"low": 70, "high": 180}
    assert response.json()["quiet_hours"] == {
        "start": "22:00",
        "end": "07:00",
    }


def test_user_data_export_is_scoped_and_redacts_secrets(
    client: TestClient,
    api_engine,
) -> None:
    register(
        client,
        "export-owner@example.com",
        profile={
            "diabetes_type": "1",
            "treatment_type": "insulin",
            "units": "mmol/L",
            "thresholds": {"low": 3.9, "high": 10.0},
        },
    )
    register(client, "export-outsider@example.com")
    register(client, "export-caregiver@example.com")
    token = login(client, "export-owner@example.com").json()["access_token"]

    now = datetime.now(UTC)
    with Session(api_engine) as db:
        owner = db.scalar(select(User).where(User.email == "export-owner@example.com"))
        outsider = db.scalar(
            select(User).where(User.email == "export-outsider@example.com")
        )
        caregiver = db.scalar(
            select(User).where(User.email == "export-caregiver@example.com")
        )
        assert owner is not None and outsider is not None and caregiver is not None

        owner_reading = GlucoseReading(
            patient_id=owner.id,
            client_uuid=uuid4(),
            value_mmol=Decimal("5.60"),
            measured_at=now,
        )
        outsider_reading = GlucoseReading(
            patient_id=outsider.id,
            client_uuid=uuid4(),
            value_mmol=Decimal("15.20"),
            measured_at=now,
        )
        db.add_all([owner_reading, outsider_reading])
        db.flush()

        owner_alert = Alert(reading_id=owner_reading.id, level="in_range")
        outsider_alert = Alert(reading_id=outsider_reading.id, level="high")
        db.add_all([owner_alert, outsider_alert])
        db.flush()

        owner_delivery_to_owner = AlertDelivery(
            alert_id=owner_alert.id,
            recipient_id=owner.id,
            status="delivered",
        )
        owner_delivery_to_caregiver = AlertDelivery(
            alert_id=owner_alert.id,
            recipient_id=caregiver.id,
            status="pending",
        )
        outsider_alert_delivery_to_owner = AlertDelivery(
            alert_id=outsider_alert.id,
            recipient_id=owner.id,
            status="delivered",
        )
        outsider_alert_delivery_to_caregiver = AlertDelivery(
            alert_id=outsider_alert.id,
            recipient_id=caregiver.id,
            status="failed",
        )
        owner_log = LogEntry(
            patient_id=owner.id,
            kind="meal",
            value="owner-private-meal",
            at=now,
        )
        outsider_log = LogEntry(
            patient_id=outsider.id,
            kind="meal",
            value="outsider-private-meal",
            at=now,
        )
        owner_risk = RiskPrediction(
            patient_id=owner.id,
            night_date=date.today(),
            risk_level="low",
            probability=Decimal("0.1250"),
            model_version="test-model",
        )
        outsider_risk = RiskPrediction(
            patient_id=outsider.id,
            night_date=date.today(),
            risk_level="high",
            model_version="outsider-model",
        )
        owner_reminder = Reminder(
            user_id=owner.id,
            kind="medication",
            time=time(8, 30),
        )
        outsider_reminder = Reminder(
            user_id=outsider.id,
            kind="medication",
            time=time(9, 0),
        )
        owner_link = CareLink(
            patient_id=owner.id,
            member_id=caregiver.id,
            role="parent",
        )
        outsider_link = CareLink(
            patient_id=outsider.id,
            member_id=owner.id,
            role="doctor",
        )
        owner_invite = InviteCode(
            patient_id=owner.id,
            code="owner-secret-invite-code",
            for_role="parent",
            expires_at=now + timedelta(days=1),
        )
        outsider_invite = InviteCode(
            patient_id=outsider.id,
            code="outsider-secret-invite-code",
            for_role="doctor",
            expires_at=now + timedelta(days=1),
        )
        owner_device = DeviceToken(
            user_id=owner.id,
            token="owner-secret-device-token",
            platform="ios",
        )
        outsider_device = DeviceToken(
            user_id=outsider.id,
            token="outsider-secret-device-token",
            platform="android",
        )
        owner_audit = AuditLog(
            actor_id=owner.id,
            action="profile.updated",
            details={"private": "owner-secret-audit-detail"},
        )
        outsider_audit = AuditLog(
            actor_id=outsider.id,
            action="profile.updated",
            details={"private": "outsider-secret-audit-detail"},
        )
        db.add_all(
            [
                owner_delivery_to_owner,
                owner_delivery_to_caregiver,
                outsider_alert_delivery_to_owner,
                outsider_alert_delivery_to_caregiver,
                owner_log,
                outsider_log,
                owner_risk,
                outsider_risk,
                owner_reminder,
                outsider_reminder,
                owner_link,
                outsider_link,
                owner_invite,
                outsider_invite,
                owner_device,
                outsider_device,
                owner_audit,
                outsider_audit,
            ]
        )
        db.commit()
        expected_owner_reading_id = str(owner_reading.id)
        expected_outsider_reading_id = str(outsider_reading.id)
        expected_owner_alert_id = str(owner_alert.id)
        expected_owner_delivery_ids = {
            str(owner_delivery_to_owner.id),
            str(owner_delivery_to_caregiver.id),
            str(outsider_alert_delivery_to_owner.id),
        }
        expected_owner_link_ids = {str(owner_link.id), str(outsider_link.id)}

    response = client.get(
        "/api/v1/users/me/export",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.headers["content-disposition"].startswith("attachment;")
    assert "diabetes-data-export-" in response.headers["content-disposition"]
    exported = response.json()
    assert set(exported) == {
        "export_version",
        "exported_at",
        "user",
        "patient_profile",
        "glucose_readings",
        "log_entries",
        "risk_predictions",
        "alerts",
        "alert_deliveries",
        "reminders",
        "care_links",
        "invite_codes",
        "device_tokens",
        "audit_logs",
    }
    assert exported["user"]["email"] == "export-owner@example.com"
    assert "password_hash" not in exported["user"]
    assert exported["patient_profile"]["thresholds"] == {
        "low": 3.9,
        "high": 10.0,
    }
    assert [row["id"] for row in exported["glucose_readings"]] == [
        expected_owner_reading_id
    ]
    assert [row["id"] for row in exported["alerts"]] == [expected_owner_alert_id]
    assert {
        row["id"] for row in exported["alert_deliveries"]
    } == expected_owner_delivery_ids
    assert all("recipient_id" not in row for row in exported["alert_deliveries"])
    assert {row["id"] for row in exported["care_links"]} == expected_owner_link_ids
    assert all(
        row["reading_id"] != expected_outsider_reading_id for row in exported["alerts"]
    )
    assert [row["value"] for row in exported["log_entries"]] == ["owner-private-meal"]
    assert len(exported["risk_predictions"]) == 1
    assert len(exported["reminders"]) == 1
    assert len(exported["invite_codes"]) == 1
    assert len(exported["device_tokens"]) == 1
    assert len(exported["audit_logs"]) == 1
    assert exported["invite_codes"][0]["role"] == "parent"
    assert "code" not in exported["invite_codes"][0]
    assert "token" not in exported["device_tokens"][0]
    assert "details" not in exported["audit_logs"][0]

    serialized = response.text
    for secret in (
        "owner-secret-invite-code",
        "owner-secret-device-token",
        "owner-secret-audit-detail",
        "outsider-private-meal",
        "outsider-secret-invite-code",
        "outsider-secret-device-token",
        "outsider-secret-audit-detail",
    ):
        assert secret not in serialized


def test_user_data_export_requires_authentication(client: TestClient) -> None:
    response = client.get("/api/v1/users/me/export")

    assert response.status_code == 401


def test_user_data_export_returns_empty_collections(
    client: TestClient,
) -> None:
    register(client, "empty-export@example.com")
    token = login(client, "empty-export@example.com").json()["access_token"]

    response = client.get(
        "/api/v1/users/me/export",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    exported = response.json()
    for collection in (
        "glucose_readings",
        "log_entries",
        "risk_predictions",
        "alerts",
        "alert_deliveries",
        "reminders",
        "care_links",
        "invite_codes",
        "device_tokens",
        "audit_logs",
    ):
        assert exported[collection] == []


def test_account_deletion_removes_owned_data_and_preserves_audit_log(
    client: TestClient,
    api_engine,
) -> None:
    register(client, "delete-owner@example.com")
    register(client, "delete-member@example.com")
    token = login(client, "delete-owner@example.com").json()["access_token"]

    with Session(api_engine) as db:
        owner = db.scalar(select(User).where(User.email == "delete-owner@example.com"))
        member = db.scalar(
            select(User).where(User.email == "delete-member@example.com")
        )
        assert owner is not None and member is not None
        owner_id = owner.id
        member_id = member.id

        reading = GlucoseReading(
            patient_id=owner_id,
            client_uuid=uuid4(),
            value_mmol=Decimal("5.60"),
            measured_at=datetime.now(UTC),
        )
        log_entry = LogEntry(
            patient_id=owner_id,
            kind="meal",
            value="account-deletion-test",
        )
        risk = RiskPrediction(
            patient_id=owner_id,
            night_date=date.today(),
            risk_level="low",
            model_version="test-model",
        )
        reminder = Reminder(user_id=owner_id, kind="medication", time=time(8, 0))
        care_link = CareLink(
            patient_id=owner_id,
            member_id=member_id,
            role="parent",
        )
        invite = InviteCode(
            patient_id=owner_id,
            code=f"delete-test-{uuid4()}",
            for_role="parent",
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )
        device = DeviceToken(
            user_id=owner_id,
            token=f"delete-test-{uuid4()}",
            platform="ios",
        )
        audit_time = datetime.now(UTC)
        audit_target_id = uuid4()
        audit_details = {"retained": True}
        audit = AuditLog(
            actor_id=owner_id,
            action="account.deletion.test",
            target_id=audit_target_id,
            details=audit_details,
            at=audit_time,
        )
        db.add_all(
            [reading, log_entry, risk, reminder, care_link, invite, device, audit]
        )
        db.flush()

        alert = Alert(reading_id=reading.id, level="in_range")
        db.add(alert)
        db.flush()
        delivery = AlertDelivery(
            alert_id=alert.id,
            recipient_id=member_id,
            status="pending",
        )
        db.add(delivery)
        db.commit()
        audit_id = audit.id
        reading_id = reading.id
        alert_id = alert.id

    response = client.delete(
        "/api/v1/users/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 204
    assert response.content == b""
    assert (
        client.get(
            "/api/v1/users/me",
            headers={"Authorization": f"Bearer {token}"},
        ).status_code
        == 401
    )

    with Session(api_engine) as db:
        assert db.get(User, owner_id) is None
        assert db.get(User, member_id) is not None
        retained_audit = db.get(AuditLog, audit_id)
        assert retained_audit is not None
        assert retained_audit.actor_id is None
        assert retained_audit.action == "account.deletion.test"
        assert retained_audit.target_id == audit_target_id
        assert retained_audit.details == audit_details
        assert retained_audit.at == audit_time

        for model, predicate in (
            (PatientProfile, PatientProfile.user_id == owner_id),
            (GlucoseReading, GlucoseReading.patient_id == owner_id),
            (LogEntry, LogEntry.patient_id == owner_id),
            (RiskPrediction, RiskPrediction.patient_id == owner_id),
            (Alert, Alert.reading_id == reading_id),
            (AlertDelivery, AlertDelivery.alert_id == alert_id),
            (Reminder, Reminder.user_id == owner_id),
            (CareLink, CareLink.patient_id == owner_id),
            (InviteCode, InviteCode.patient_id == owner_id),
            (DeviceToken, DeviceToken.user_id == owner_id),
        ):
            assert db.scalars(select(model).where(predicate)).all() == []


def test_account_deletion_requires_authentication(client: TestClient) -> None:
    response = client.delete("/api/v1/users/me")

    assert response.status_code == 401


def test_account_deletion_does_not_delete_another_user(
    client: TestClient,
    api_engine,
) -> None:
    register(client, "delete-caller@example.com")
    target = register(client, "delete-target@example.com").json()
    token = login(client, "delete-caller@example.com").json()["access_token"]

    response = client.delete(
        "/api/v1/users/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 204
    with Session(api_engine) as db:
        assert db.get(User, UUID(target["id"])) is not None


def test_profile_patch_accepts_null_for_nullable_model_fields(
    client: TestClient,
) -> None:
    register(
        client,
        "nullable-profile@example.com",
        profile={
            "diabetes_type": "1",
            "treatment_type": "insulin",
            "units": "mg/dL",
            "thresholds": {"low": 70},
            "quiet_hours": {"start": "22:00", "end": "07:00"},
        },
    )
    token = login(client, "nullable-profile@example.com").json()["access_token"]

    response = client.patch(
        "/api/v1/users/me/profile",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "diabetes_type": None,
            "treatment_type": None,
            "thresholds": None,
            "quiet_hours": None,
        },
    )

    assert response.status_code == 200
    assert response.json()["diabetes_type"] is None
    assert response.json()["treatment_type"] is None
    assert response.json()["thresholds"] is None
    assert response.json()["quiet_hours"] is None
    assert response.json()["units"] == "mg/dL"


@pytest.mark.parametrize("field", ["units", "language"])
def test_profile_patch_rejects_null_for_nonnullable_model_fields(
    client: TestClient,
    field: str,
) -> None:
    register(client, "required-profile-fields@example.com")
    token = login(client, "required-profile-fields@example.com").json()["access_token"]

    response = client.patch(
        "/api/v1/users/me/profile",
        headers={"Authorization": f"Bearer {token}"},
        json={field: None},
    )

    assert response.status_code == 422


def test_profile_update_rejects_role_or_credential_fields(
    client: TestClient,
) -> None:
    register(client, "safe-patch@example.com")
    token = login(client, "safe-patch@example.com").json()["access_token"]

    response = client.patch(
        "/api/v1/users/me/profile",
        headers={"Authorization": f"Bearer {token}"},
        json={"role": "admin", "password_hash": "attacker-value"},
    )

    assert response.status_code == 422


def test_profile_update_validates_supported_field_values(
    client: TestClient,
) -> None:
    register(client, "invalid-profile@example.com")
    token = login(client, "invalid-profile@example.com").json()["access_token"]

    response = client.patch(
        "/api/v1/users/me/profile",
        headers={"Authorization": f"Bearer {token}"},
        json={"units": "unsupported", "thresholds": {"low": "not-a-number"}},
    )

    assert response.status_code == 422


def test_user_cannot_access_or_modify_another_users_profile(
    client: TestClient,
    api_engine,
) -> None:
    own = register(client, "owner@example.com").json()
    other = register(
        client,
        "other@example.com",
        profile={"diabetes_type": "2", "units": "mg/dL"},
    ).json()
    token = login(client, "owner@example.com").json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    own_profile = client.get("/api/v1/users/me/profile", headers=headers)
    cross_user_get = client.get(f"/api/v1/users/{other['id']}/profile", headers=headers)
    cross_user_patch = client.patch(
        f"/api/v1/users/{other['id']}/profile",
        headers=headers,
        json={"units": "mmol/L"},
    )

    assert own_profile.status_code == 200
    assert own_profile.json()["user_id"] == own["id"]
    assert cross_user_get.status_code == 404
    assert cross_user_patch.status_code == 404
    with Session(api_engine) as db:
        other_profile = db.get(PatientProfile, other["id"])
        assert other_profile.units == "mg/dL"


def test_role_dependency_uses_current_database_role(
    client: TestClient,
    api_engine,
) -> None:
    registered = register(client, "role-check@example.com").json()
    with Session(api_engine) as db:
        user = db.get(User, registered["id"])
        admin_only = require_roles("admin")

        with pytest.raises(HTTPException) as exc_info:
            admin_only(user=user)

    assert exc_info.value.status_code == 403


def test_invite_acceptance_is_single_use_and_revocation_is_immediate(
    client: TestClient,
    api_engine,
) -> None:
    register(
        client,
        "dip24-patient@example.com",
        profile={"date_of_birth": "1990-01-01"},
    )

    with Session(api_engine) as db:
        parent = User(
            email="dip24-parent@example.com",
            password_hash="test",
            role="parent",
        )
        db.add(parent)
        db.commit()
        parent_id = parent.id

    patient_token = login(client, "dip24-patient@example.com").json()["access_token"]

    patient_headers = {"Authorization": f"Bearer {patient_token}"}

    invite_response = client.post(
        "/api/v1/invites",
        headers=patient_headers,
        json={"for_role": "parent"},
    )

    assert invite_response.status_code == 201
    raw_code = invite_response.json()["code"]

    with Session(api_engine) as db:
        stored_invite = db.scalar(select(InviteCode))
        assert stored_invite.code != raw_code
        assert stored_invite.expires_at - stored_invite.created_at <= timedelta(
            hours=24,
            seconds=2,
        )

    parent_headers = {
        "Authorization": f"Bearer {create_access_token(parent_id, 'parent')}"
    }

    # First invitation acceptance.
    accepted = client.post(
        "/api/v1/invites/accept",
        headers=parent_headers,
        json={"code": raw_code},
    )

    assert accepted.status_code == 201
    link_id = accepted.json()["id"]

    # The same invitation cannot be accepted twice.
    duplicate = client.post(
        "/api/v1/invites/accept",
        headers=parent_headers,
        json={"code": raw_code},
    )
    assert duplicate.status_code == 403

    # Revoke the active link.
    revoked = client.delete(
        f"/api/v1/links/{link_id}",
        headers=parent_headers,
    )
    assert revoked.status_code == 204

    links = client.get(
        "/api/v1/links",
        headers=parent_headers,
    ).json()

    assert any(link["id"] == link_id and link["status"] == "revoked" for link in links)

    # Create a new invitation for the same patient and parent.
    second_invite = client.post(
        "/api/v1/invites",
        headers=patient_headers,
        json={"for_role": "parent"},
    )

    assert second_invite.status_code == 201

    # Accepting it must reactivate the existing link.
    reactivated = client.post(
        "/api/v1/invites/accept",
        headers=parent_headers,
        json={"code": second_invite.json()["code"]},
    )

    assert reactivated.status_code == 201
    assert reactivated.json()["id"] == link_id
    assert reactivated.json()["status"] == "active"
    assert reactivated.json()["revoked_at"] is None

    with Session(api_engine) as db:
        links_for_pair = db.scalars(
            select(CareLink).where(
                CareLink.patient_id
                == db.scalar(
                    select(User.id).where(User.email == "dip24-patient@example.com")
                ),
                CareLink.member_id == parent_id,
            )
        ).all()

        assert len(links_for_pair) == 1
        assert links_for_pair[0].status == "active"

        actions = db.scalars(
            select(AuditLog.action).where(
                AuditLog.action.in_(
                    [
                        "sharing.invite_created",
                        "sharing.invite_accepted",
                        "sharing.revoked",
                        "sharing.link_reactivated",
                    ]
                )
            )
        ).all()

        assert actions.count("sharing.invite_created") == 2
        assert actions.count("sharing.invite_accepted") == 1
        assert actions.count("sharing.revoked") == 1
        assert actions.count("sharing.link_reactivated") == 1


@pytest.mark.parametrize("role", ["patient", "doctor", "admin"])
def test_invite_acceptance_rejects_wrong_role(
    client: TestClient, api_engine, role: str
) -> None:
    register(client, f"invite-{role}@example.com")
    patient_token = client.post(
        "/api/v1/auth/login",
        json={
            "email": f"invite-{role}@example.com",
            "password": "correct-horse-battery",
        },
    ).json()["access_token"]
    invitation = client.post(
        "/api/v1/invites",
        headers={"Authorization": f"Bearer {patient_token}"},
        json={"for_role": "parent"},
    ).json()
    with Session(api_engine) as db:
        member = User(
            email=f"member-{role}@example.com", password_hash="test", role=role
        )
        db.add(member)
        db.commit()
        token = create_access_token(member.id, role)
    response = client.post(
        "/api/v1/invites/accept",
        headers={"Authorization": f"Bearer {token}"},
        json={"code": invitation["code"]},
    )
    assert response.status_code == 403


@pytest.mark.parametrize(
    ("role", "expected_status"),
    [("patient", 201), ("parent", 403), ("doctor", 403), ("admin", 403)],
)
def test_invite_creation_role_matrix(
    client: TestClient, api_engine, role: str, expected_status: int
) -> None:
    with Session(api_engine) as db:
        user = User(
            email=f"invite-create-{role}@example.com",
            password_hash="test",
            role=role,
        )
        db.add(user)
        db.commit()
        token = create_access_token(user.id, role)
    response = client.post(
        "/api/v1/invites",
        headers={"Authorization": f"Bearer {token}"},
        json={"for_role": "doctor"},
    )
    assert response.status_code == expected_status


def test_invitation_expiration_is_enforced(client: TestClient, api_engine) -> None:
    register(client, "expired-invite@example.com")
    patient_token = client.post(
        "/api/v1/auth/login",
        json={
            "email": "expired-invite@example.com",
            "password": "correct-horse-battery",
        },
    ).json()["access_token"]
    invitation = client.post(
        "/api/v1/invites",
        headers={"Authorization": f"Bearer {patient_token}"},
        json={"for_role": "doctor"},
    ).json()
    with Session(api_engine) as db:
        stored = db.scalar(select(InviteCode))
        stored.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        doctor = User(
            email="expired-doctor@example.com", password_hash="test", role="doctor"
        )
        db.add(doctor)
        db.commit()
        token = create_access_token(doctor.id, "doctor")
    response = client.post(
        "/api/v1/invites/accept",
        headers={"Authorization": f"Bearer {token}"},
        json={"code": invitation["code"]},
    )
    assert response.status_code == 403


@pytest.mark.parametrize("role", ["parent", "doctor"])
def test_parent_and_doctor_can_accept_matching_invites(
    client: TestClient, api_engine, role: str
) -> None:
    email = f"valid-{role}@example.com"
    register(client, f"issuer-{role}@example.com")
    patient_token = client.post(
        "/api/v1/auth/login",
        json={
            "email": f"issuer-{role}@example.com",
            "password": "correct-horse-battery",
        },
    ).json()["access_token"]
    invite = client.post(
        "/api/v1/invites",
        headers={"Authorization": f"Bearer {patient_token}"},
        json={"for_role": role},
    ).json()
    with Session(api_engine) as db:
        member = User(email=email, password_hash="test", role=role)
        db.add(member)
        db.commit()
        token = create_access_token(member.id, role)
    result = client.post(
        "/api/v1/invites/accept",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "code": invite["code"],
            "legal_representative_consent": role == "parent",
        },
    )
    assert result.status_code == 201
    assert result.json()["legal_representative_consent"] is (role == "parent")


@pytest.mark.parametrize(
    ("date_of_birth", "consent", "expected_status"),
    [
        (None, False, 403),
        (None, True, 201),
        ("1990-01-01", False, 201),
    ],
)
def test_parent_invite_consent_for_unknown_or_adult_age(
    client: TestClient,
    api_engine,
    date_of_birth: str | None,
    consent: bool,
    expected_status: int,
) -> None:
    email_suffix = f"{date_of_birth or 'unknown'}-{consent}"
    patient_email = f"consent-parent-patient-{email_suffix}@example.com".lower()
    register(client, patient_email, profile={"date_of_birth": date_of_birth})
    patient_token = login(client, patient_email).json()["access_token"]
    invite_response = client.post(
        "/api/v1/invites",
        headers={"Authorization": f"Bearer {patient_token}"},
        json={"for_role": "parent"},
    )
    assert invite_response.status_code == 201

    with Session(api_engine) as db:
        patient = db.scalar(select(User).where(User.email == patient_email))
        parent = User(
            email=f"consent-parent-member-{email_suffix}@example.com",
            password_hash="test",
            role="parent",
        )
        db.add(parent)
        db.commit()
        patient_id = patient.id
        parent_id = parent.id

    response = client.post(
        "/api/v1/invites/accept",
        headers={"Authorization": f"Bearer {create_access_token(parent_id, 'parent')}"},
        json={
            "code": invite_response.json()["code"],
            "legal_representative_consent": consent,
        },
    )
    assert response.status_code == expected_status

    if expected_status == 201:
        assert response.json()["legal_representative_consent"] is consent
        with Session(api_engine) as db:
            link = db.scalar(
                select(CareLink).where(
                    CareLink.patient_id == patient_id,
                    CareLink.member_id == parent_id,
                )
            )
            assert link is not None
            assert link.legal_representative_consent is consent


def test_access_visibility_role_revocation_and_audit(
    api_engine,
) -> None:
    with Session(api_engine) as db:
        patient = User(
            email="rbac-patient@example.com", password_hash="test", role="patient"
        )
        parent = User(
            email="rbac-parent@example.com", password_hash="test", role="parent"
        )
        db.add_all([patient, parent])
        db.flush()
        db.add(PatientProfile(user_id=patient.id, date_of_birth=date(2010, 1, 1)))
        link = CareLink(
            patient_id=patient.id,
            member_id=parent.id,
            role="parent",
            visibility="alerts_only",
            status="active",
            legal_representative_consent=True,
        )
        db.add(link)
        db.commit()
        with pytest.raises(HTTPException) as denied:
            _check_access(db, parent, patient.id, resource="glucose")
        assert denied.value.status_code == 403
        _check_access(db, parent, patient.id, resource="alerts")
        assert db.in_transaction()
        assert db.scalar(select(AuditLog).where(AuditLog.action == "medical.read"))
        db.commit()
        with Session(api_engine) as audit_db:
            audit = audit_db.scalar(
                select(AuditLog).where(
                    AuditLog.action == "medical.read",
                    AuditLog.actor_id == parent.id,
                    AuditLog.target_id == patient.id,
                )
            )
            assert audit is not None
            assert audit.details == {"resource": "alerts", "relationship": "parent"}
        link.status = "revoked"
        db.commit()
        with Session(api_engine) as next_request_db:
            current_parent = next_request_db.get(User, parent.id)
            with pytest.raises(HTTPException) as revoked:
                _check_access(
                    next_request_db,
                    current_parent,
                    patient.id,
                    resource="alerts",
                )
            assert revoked.value.status_code == 403


def test_require_access_dependency_reads_patient_id_from_path_and_rechecks_revoke(
    api_engine,
) -> None:
    with Session(api_engine) as db:
        patient = User(
            email="factory-patient@example.com", password_hash="test", role="patient"
        )
        parent = User(
            email="factory-parent@example.com", password_hash="test", role="parent"
        )
        other_patient = User(
            email="factory-other-patient@example.com",
            password_hash="test",
            role="patient",
        )
        db.add_all([patient, parent, other_patient])
        db.flush()
        link = CareLink(
            patient_id=patient.id,
            member_id=parent.id,
            role="parent",
            visibility="full",
            status="active",
            legal_representative_consent=True,
        )
        db.add(link)
        db.commit()
        patient_id = patient.id
        parent_id = parent.id
        other_patient_id = other_patient.id
        link_id = link.id

    test_app = FastAPI()
    test_session_factory = sessionmaker(
        bind=api_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )

    def override_db():
        with test_session_factory() as db:
            yield db

    def override_current_user():
        with Session(api_engine) as db:
            return db.get(User, parent_id)

    @test_app.get("/patients/{patient_id}/logs")
    def test_only_resource_route(
        patient_id: UUID,
        link: Annotated[CareLink | None, Depends(require_access("logs"))],
        db: Annotated[Session, Depends(get_db)],
    ):
        db.commit()
        return {
            "patient_id": str(patient_id),
            "link_id": str(link.id) if link else None,
        }

    test_app.dependency_overrides[get_db] = override_db
    test_app.dependency_overrides[get_current_user] = override_current_user

    with TestClient(test_app) as test_client:
        allowed = test_client.get(f"/patients/{patient_id}/logs")
        assert allowed.status_code == 200
        assert allowed.json() == {
            "patient_id": str(patient_id),
            "link_id": str(link_id),
        }
        wrong_patient = test_client.get(f"/patients/{other_patient_id}/logs")
        assert wrong_patient.status_code == 403

        with Session(api_engine) as db:
            audit = db.scalar(
                select(AuditLog).where(
                    AuditLog.actor_id == parent_id,
                    AuditLog.target_id == patient_id,
                    AuditLog.action == "medical.read",
                )
            )
            assert audit is not None
            assert audit.details["resource"] == "logs"
            db.get(CareLink, link_id).status = "revoked"
            db.commit()

        revoked_request = test_client.get(f"/patients/{patient_id}/logs")
        assert revoked_request.status_code == 403


@pytest.mark.parametrize("profile_state", ["no_profile", "no_date_of_birth"])
@pytest.mark.parametrize("consent", [False, True])
def test_parent_access_with_unknown_birth_date_requires_consent(
    api_engine, profile_state: str, consent: bool
) -> None:
    with Session(api_engine) as db:
        patient = User(
            email=f"unknown-dob-{profile_state}-{consent}@example.com",
            password_hash="test",
            role="patient",
        )
        parent = User(
            email=f"unknown-dob-parent-{profile_state}-{consent}@example.com",
            password_hash="test",
            role="parent",
        )
        db.add_all([patient, parent])
        db.flush()
        if profile_state == "no_date_of_birth":
            db.add(PatientProfile(user_id=patient.id, date_of_birth=None))
        db.add(
            CareLink(
                patient_id=patient.id,
                member_id=parent.id,
                role="parent",
                visibility="full",
                status="active",
                legal_representative_consent=consent,
            )
        )
        db.commit()
        if consent:
            result = _check_access(db, parent, patient.id, resource="alerts")
            assert result is not None
            db.rollback()
        else:
            with pytest.raises(HTTPException) as exc_info:
                _check_access(db, parent, patient.id, resource="alerts")
            assert exc_info.value.status_code == 403


def test_audit_record_follows_endpoint_commit_or_rollback(api_engine) -> None:
    with Session(api_engine) as db:
        patient = User(
            email="audit-transaction-patient@example.com",
            password_hash="test",
            role="patient",
        )
        doctor = User(
            email="audit-transaction-doctor@example.com",
            password_hash="test",
            role="doctor",
        )
        db.add_all([patient, doctor])
        db.flush()
        db.add(
            CareLink(
                patient_id=patient.id,
                member_id=doctor.id,
                role="doctor",
                visibility="full",
                status="active",
            )
        )
        db.commit()
        patient_id = patient.id
        doctor_id = doctor.id

    with Session(api_engine) as endpoint_transaction:
        doctor = endpoint_transaction.get(User, doctor_id)
        _check_access(endpoint_transaction, doctor, patient_id, resource="risk")
        assert endpoint_transaction.in_transaction()
        endpoint_transaction.rollback()

    with Session(api_engine) as audit_db:
        assert (
            audit_db.scalar(
                select(AuditLog).where(
                    AuditLog.actor_id == doctor_id,
                    AuditLog.target_id == patient_id,
                    AuditLog.action == "medical.read",
                )
            )
            is None
        )

    with Session(api_engine) as endpoint_transaction:
        doctor = endpoint_transaction.get(User, doctor_id)
        _check_access(endpoint_transaction, doctor, patient_id, resource="risk")
        assert endpoint_transaction.in_transaction()
        endpoint_transaction.commit()

    with Session(api_engine) as audit_db:
        audit = audit_db.scalar(
            select(AuditLog).where(
                AuditLog.actor_id == doctor_id,
                AuditLog.target_id == patient_id,
                AuditLog.action == "medical.read",
            )
        )
        assert audit is not None
        assert audit.details == {"resource": "risk", "relationship": "doctor"}


@pytest.mark.parametrize("role", ["parent", "doctor"])
@pytest.mark.parametrize(
    ("visibility", "resource", "allowed"),
    [
        ("alerts_only", "alerts", True),
        ("alerts_only", "glucose", False),
        ("alerts_only", "logs", False),
        ("alerts_only", "risk", False),
        ("full", "alerts", True),
        ("full", "glucose", True),
        ("full", "logs", True),
        ("full", "risk", True),
    ],
)
def test_resource_access_matrix(
    role: str, visibility: str, resource: str, allowed: bool, api_engine
) -> None:
    with Session(api_engine) as db:
        patient = User(
            email=f"matrix-patient-{role}-{visibility}-{resource}@example.com",
            password_hash="test",
            role="patient",
        )
        member = User(
            email=f"matrix-member-{role}-{visibility}-{resource}@example.com",
            password_hash="test",
            role=role,
        )
        db.add_all([patient, member])
        db.flush()
        db.add(
            CareLink(
                patient_id=patient.id,
                member_id=member.id,
                role=role,
                visibility=visibility,
                status="active",
                legal_representative_consent=True,
            )
        )
        db.commit()
        if allowed:
            result = _check_access(db, member, patient.id, resource=resource)
            assert result is not None
            assert db.in_transaction()
        else:
            with pytest.raises(HTTPException) as exc_info:
                _check_access(db, member, patient.id, resource=resource)
            assert exc_info.value.status_code == 403


@pytest.mark.parametrize("resource", ["alerts", "glucose", "logs", "risk"])
def test_patient_can_access_own_medical_resources(resource: str, api_engine) -> None:
    with Session(api_engine) as db:
        patient = User(
            email=f"self-access-{resource}@example.com",
            password_hash="test",
            role="patient",
        )
        db.add(patient)
        db.commit()
        assert _check_access(db, patient, patient.id, resource=resource) is None


def test_minor_parent_access_requires_legal_representative_consent(api_engine) -> None:
    with Session(api_engine) as db:
        patient = User(
            email="minor-no-consent@example.com",
            password_hash="test",
            role="patient",
        )
        parent = User(
            email="minor-no-consent-parent@example.com",
            password_hash="test",
            role="parent",
        )
        db.add_all([patient, parent])
        db.flush()
        db.add(PatientProfile(user_id=patient.id, date_of_birth=date(2012, 1, 1)))
        db.add(
            CareLink(
                patient_id=patient.id,
                member_id=parent.id,
                role="parent",
                visibility="full",
                status="active",
                legal_representative_consent=False,
            )
        )
        db.commit()
        with pytest.raises(HTTPException) as exc_info:
            _check_access(db, parent, patient.id, resource="alerts")
        assert exc_info.value.status_code == 403


def test_cross_user_access_requires_matching_member_role_and_patient_link(
    api_engine,
) -> None:
    with Session(api_engine) as db:
        patient = User(
            email="link-match-patient@example.com",
            password_hash="test",
            role="patient",
        )
        other_patient = User(
            email="link-other-patient@example.com",
            password_hash="test",
            role="patient",
        )
        doctor = User(
            email="link-match-doctor@example.com",
            password_hash="test",
            role="doctor",
        )
        db.add_all([patient, other_patient, doctor])
        db.flush()
        db.add(
            CareLink(
                patient_id=patient.id,
                member_id=doctor.id,
                role="parent",
                visibility="full",
                status="active",
            )
        )
        db.commit()
        with pytest.raises(HTTPException) as role_denied:
            _check_access(db, doctor, patient.id, resource="alerts")
        assert role_denied.value.status_code == 403
        with pytest.raises(HTTPException) as patient_denied:
            _check_access(db, doctor, other_patient.id, resource="alerts")
        assert patient_denied.value.status_code == 403


def test_admin_audit_endpoint_is_admin_only(client: TestClient, api_engine) -> None:
    for role in ("patient", "parent", "doctor"):
        with Session(api_engine) as db:
            user = User(
                email=f"audit-{role}@example.com", password_hash="test", role=role
            )
            db.add(user)
            db.commit()
            token = create_access_token(user.id, role)
        response = client.get(
            "/api/v1/admin/audit",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 403
    with Session(api_engine) as db:
        admin = User(
            email="audit-admin@example.com", password_hash="test", role="admin"
        )
        db.add(admin)
        db.commit()
        token = create_access_token(admin.id, "admin")
    response = client.get(
        "/api/v1/admin/audit",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200


def test_link_idor_is_forbidden(client: TestClient, api_engine) -> None:
    register(client, "link-owner@example.com")
    register(client, "link-outsider@example.com")
    with Session(api_engine) as db:
        owner = db.scalar(select(User).where(User.email == "link-owner@example.com"))
        outsider = db.scalar(
            select(User).where(User.email == "link-outsider@example.com")
        )
        parent = User(
            email="link-id-or-parent@example.com", password_hash="test", role="parent"
        )
        db.add(parent)
        db.flush()
        link = CareLink(
            patient_id=owner.id,
            member_id=parent.id,
            role="parent",
            visibility="full",
            status="active",
        )
        db.add(link)
        db.commit()
        link_id = link.id
        outsider_id = outsider.id
    outsider_token = create_access_token(outsider_id, "patient")
    response = client.patch(
        f"/api/v1/links/{link_id}",
        headers={"Authorization": f"Bearer {outsider_token}"},
        json={"visibility": "alerts_only"},
    )
    assert response.status_code == 403


def test_minor_parent_invite_requires_legal_representative_consent(
    client: TestClient, api_engine
) -> None:
    register(
        client, "minor-consent@example.com", profile={"date_of_birth": "2012-06-01"}
    )
    token = client.post(
        "/api/v1/auth/login",
        json={
            "email": "minor-consent@example.com",
            "password": "correct-horse-battery",
        },
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    invitation = client.post(
        "/api/v1/invites", headers=headers, json={"for_role": "parent"}
    )
    assert invitation.status_code == 201
    with Session(api_engine) as db:
        parent = User(
            email="minor-legal-parent@example.com", password_hash="test", role="parent"
        )
        db.add(parent)
        db.commit()
        parent_id = parent.id
    parent_headers = {
        "Authorization": f"Bearer {create_access_token(parent_id, 'parent')}"
    }
    code = invitation.json()["code"]
    denied = client.post(
        "/api/v1/invites/accept",
        headers=parent_headers,
        json={"code": code},
    )
    assert denied.status_code == 403
    accepted = client.post(
        "/api/v1/invites/accept",
        headers=parent_headers,
        json={"code": code, "legal_representative_consent": True},
    )
    assert accepted.status_code == 201
    assert accepted.json()["legal_representative_consent"] is True


def test_access_history_requires_authentication(client: TestClient) -> None:
    response = client.get("/api/v1/me/access-history")

    assert response.status_code == 401


def test_access_history_is_scoped_and_filters_actions(
    client: TestClient,
    api_engine,
) -> None:
    register(client, "history-owner@example.com")
    register(client, "history-member@example.com")
    register(client, "history-outsider@example.com")

    token = login(client, "history-owner@example.com").json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    with Session(api_engine) as db:
        owner = db.scalar(select(User).where(User.email == "history-owner@example.com"))
        member = db.scalar(
            select(User).where(User.email == "history-member@example.com")
        )
        outsider = db.scalar(
            select(User).where(User.email == "history-outsider@example.com")
        )

        db.add_all(
            [
                AuditLog(
                    actor_id=owner.id,
                    action="medical.read",
                    target_id=member.id,
                    details={"test": "private"},
                    at=datetime.now(UTC),
                ),
                AuditLog(
                    actor_id=member.id,
                    action="sharing.updated",
                    target_id=owner.id,
                    at=datetime.now(UTC),
                ),
                AuditLog(
                    actor_id=member.id,
                    action="medical.read",
                    target_id=outsider.id,
                    at=datetime.now(UTC),
                ),
                AuditLog(
                    actor_id=owner.id,
                    action="auth.login",
                    target_id=owner.id,
                    at=datetime.now(UTC),
                ),
            ]
        )
        db.commit()

    response = client.get(
        "/api/v1/me/access-history",
        headers=headers,
    )

    assert response.status_code == 200

    entries = response.json()
    actions = {entry["action"] for entry in entries}

    assert actions == {"medical.read", "sharing.updated"}
    assert len(entries) == 2
    assert all("details" not in entry for entry in entries)


def test_access_history_legacy_path_remains_available(
    client: TestClient,
) -> None:
    register(client, "history-legacy@example.com")
    token = login(client, "history-legacy@example.com").json()["access_token"]

    response = client.get(
        "/api/v1/users/me/access-history",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
