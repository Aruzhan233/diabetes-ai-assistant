"""Public role registration, doctor verification and admin authorization."""

from typing import Annotated
from uuid import UUID, uuid4

import pytest
import test_auth_users as shared
from app.api.dependencies import (
    PatientAccess,
    get_db,
    require_access,
    require_verified_doctor,
)
from app.core.security import create_access_token
from app.models.audit_log import AuditLog
from app.models.care_link import CareLink
from app.models.invite_code import InviteCode
from app.models.patient_profile import PatientProfile
from app.models.user import User
from app.services.admin import (
    AdminAlreadyExistsError,
    BootstrapEmailInUseError,
    bootstrap_admin,
)
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

# Reuse the isolated-schema PostgreSQL fixtures and HTTP helpers.
api_engine = shared.api_engine
client = shared.client
configured_jwt_secret = shared.configured_jwt_secret
create_invitation = shared.create_invitation
login = shared.login
register = shared.register

PASSWORD = "correct-horse-battery"
ADMIN_PASSWORD = "admin-bootstrap-password"


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def make_user(engine, role: str, status: str | None = None, **fields) -> UUID:
    with Session(engine) as db:
        user = User(
            email=fields.pop("email", f"{role}-{uuid4().hex[:10]}@example.com"),
            password_hash="test",
            role=role,
            **fields,
        )
        if status is not None:
            user.doctor_verification_status = status
        db.add(user)
        db.commit()
        return user.id


def make_patient(engine) -> tuple[UUID, UUID]:
    """Create a patient account and its profile; return (user_id, profile_id)."""
    user_id = make_user(engine, "patient")
    with Session(engine) as db:
        profile = PatientProfile(user_id=user_id, created_by_id=user_id)
        db.add(profile)
        db.commit()
        assert profile.id != user_id
        return user_id, profile.id


def token_for(engine, user_id: UUID) -> str:
    with Session(engine) as db:
        return create_access_token(user_id, db.get(User, user_id).role)


def link(engine, profile_id: UUID, member_id: UUID, role: str = "doctor") -> None:
    with Session(engine) as db:
        db.add(
            CareLink(
                profile_id=profile_id,
                member_id=member_id,
                role=role,
                visibility="full",
                status="active",
                legal_representative_consent=True,
            )
        )
        db.commit()


def make_admin(engine) -> tuple[UUID, str]:
    with Session(engine) as db:
        admin = bootstrap_admin(
            db, f"admin-{uuid4().hex[:8]}@example.org", ADMIN_PASSWORD
        )
        admin_id = admin.id
    return admin_id, create_access_token(admin_id, "admin")


@pytest.fixture
def data_client(api_engine):
    """A minimal app with one patient-data route guarded by require_access."""
    test_app = FastAPI()
    test_session = sessionmaker(bind=api_engine, expire_on_commit=False)

    def override_get_db():
        db = test_session()
        try:
            yield db
        finally:
            db.close()

    @test_app.get("/patients/{patient_id}/glucose")
    def read_glucose(
        patient_id: UUID,
        _access: Annotated[PatientAccess, Depends(require_access("glucose"))],
        db: Annotated[Session, Depends(get_db)],
    ) -> dict:
        db.commit()
        return {"patient_id": str(patient_id)}

    @test_app.get("/doctor-only")
    def doctor_only(
        user: Annotated[User, Depends(require_verified_doctor)],
    ) -> dict:
        return {"id": str(user.id)}

    test_app.dependency_overrides[get_db] = override_get_db
    with TestClient(test_app) as test_client:
        yield test_client


# --- Public registration -------------------------------------------------


@pytest.mark.parametrize(
    ("role", "expected_status"),
    [("parent", None), ("doctor", "PENDING_VERIFICATION")],
)
def test_public_registration_for_parent_and_doctor(
    client: TestClient, api_engine, role: str, expected_status: str | None
) -> None:
    response = register(client, f"Public-{role}@Example.com", role=role, language="kk")

    assert response.status_code == 201
    body = response.json()
    assert body["role"] == role
    assert body["email"] == f"public-{role}@example.com"
    assert body["doctor_verification_status"] == expected_status
    assert body["language"] == "kk"
    assert "password" not in body and "password_hash" not in body
    with Session(api_engine) as db:
        user = db.get(User, UUID(body["id"]))
        assert user.password_hash != PASSWORD
        assert user.password_hash.startswith("$2")
        # Care-team accounts do not get a patient medical profile.
        assert (
            db.scalar(select(PatientProfile).where(PatientProfile.user_id == user.id))
            is None
        )


def test_registration_without_role_still_creates_patient(
    client: TestClient, api_engine
) -> None:
    response = register(client, "default-role@example.com")

    assert response.status_code == 201
    assert response.json()["role"] == "patient"
    assert response.json()["doctor_verification_status"] is None
    with Session(api_engine) as db:
        assert (
            db.scalar(
                select(PatientProfile).where(
                    PatientProfile.user_id == UUID(response.json()["id"])
                )
            )
            is not None
        )


@pytest.mark.parametrize(
    "fields",
    [
        {"role": "admin"},
        {"role": "ADMIN"},
        {"role": "doctor", "doctor_verification_status": "VERIFIED"},
        {"role": "parent", "profile": {"diabetes_type": "1"}},
        {"role": "doctor", "profile": {}},
    ],
)
def test_public_registration_rejects_escalation_and_invalid_combinations(
    client: TestClient, api_engine, fields: dict
) -> None:
    response = register(client, "escalation@example.com", **fields)

    assert response.status_code == 422
    with Session(api_engine) as db:
        assert (
            db.scalar(select(User).where(User.email == "escalation@example.com"))
            is None
        )


def test_duplicate_email_rejected_across_roles(client: TestClient) -> None:
    assert register(client, "same@example.com", role="parent").status_code == 201

    response = register(client, "SAME@example.com", role="doctor")

    assert response.status_code == 409


@pytest.mark.parametrize("role", ["parent", "doctor"])
def test_registered_care_team_user_can_log_in_and_read_own_account(
    client: TestClient, role: str
) -> None:
    register(client, f"own-{role}@example.com", role=role)

    login_response = login(client, f"own-{role}@example.com")
    assert login_response.status_code == 200
    me = client.get(
        "/api/v1/users/me", headers=auth(login_response.json()["access_token"])
    )
    assert me.status_code == 200
    assert me.json()["role"] == role


# --- Doctor access to patient data ---------------------------------------


@pytest.mark.parametrize(
    ("status", "expected"),
    [("PENDING_VERIFICATION", 403), ("REJECTED", 403), ("VERIFIED", 200)],
)
def test_doctor_access_through_active_link_depends_on_verification(
    data_client: TestClient, api_engine, status: str, expected: int
) -> None:
    _, profile_id = make_patient(api_engine)
    doctor_id = make_user(api_engine, "doctor", status)
    link(api_engine, profile_id, doctor_id)

    response = data_client.get(
        f"/patients/{profile_id}/glucose",
        headers=auth(token_for(api_engine, doctor_id)),
    )

    assert response.status_code == expected
    with Session(api_engine) as db:
        reads = db.scalars(
            select(AuditLog).where(
                AuditLog.actor_id == doctor_id, AuditLog.action == "medical.read"
            )
        ).all()
        assert len(reads) == (1 if expected == 200 else 0)


def test_verification_changes_apply_to_existing_token_and_link(
    client: TestClient, data_client: TestClient, api_engine
) -> None:
    _, profile_id = make_patient(api_engine)
    doctor_id = make_user(api_engine, "doctor")
    link(api_engine, profile_id, doctor_id)
    doctor_token = token_for(api_engine, doctor_id)
    _, admin_token = make_admin(api_engine)
    url = f"/patients/{profile_id}/glucose"

    assert data_client.get(url, headers=auth(doctor_token)).status_code == 403

    verify = client.post(
        f"/api/v1/admin/doctors/{doctor_id}/verify", headers=auth(admin_token)
    )
    assert verify.status_code == 200
    assert data_client.get(url, headers=auth(doctor_token)).status_code == 200

    reject = client.post(
        f"/api/v1/admin/doctors/{doctor_id}/reject",
        headers=auth(admin_token),
        json={"reason": "licence could not be confirmed"},
    )
    assert reject.status_code == 200
    # Same token, same active CareLink: access stops immediately.
    assert data_client.get(url, headers=auth(doctor_token)).status_code == 403


def test_require_verified_doctor_dependency(
    data_client: TestClient, api_engine
) -> None:
    for status, expected in (
        ("PENDING_VERIFICATION", 403),
        ("REJECTED", 403),
        ("VERIFIED", 200),
    ):
        doctor_id = make_user(api_engine, "doctor", status)
        response = data_client.get(
            "/doctor-only", headers=auth(token_for(api_engine, doctor_id))
        )
        assert response.status_code == expected
    parent_id = make_user(api_engine, "parent")
    response = data_client.get(
        "/doctor-only", headers=auth(token_for(api_engine, parent_id))
    )
    assert response.status_code == 403


def test_rejected_doctor_cannot_accept_invite_but_pending_can_link_without_data(
    client: TestClient, data_client: TestClient, api_engine
) -> None:
    rejected_id = make_user(api_engine, "doctor", "REJECTED")
    code = create_invitation(client, "invite-rejected@example.com", "doctor")
    rejected = client.post(
        "/api/v1/invites/accept",
        headers=auth(token_for(api_engine, rejected_id)),
        json={"code": code},
    )
    assert rejected.status_code == 403
    with Session(api_engine) as db:
        assert db.scalar(select(InviteCode).where(InviteCode.used.is_(True))) is None

    pending_id = make_user(api_engine, "doctor")
    pending_token = token_for(api_engine, pending_id)
    code = create_invitation(client, "invite-pending@example.com", "doctor")
    accepted = client.post(
        "/api/v1/invites/accept", headers=auth(pending_token), json={"code": code}
    )
    assert accepted.status_code == 201
    patient_id = accepted.json()["patient_id"]
    response = data_client.get(
        f"/patients/{patient_id}/glucose", headers=auth(pending_token)
    )
    assert response.status_code == 403


def test_invitation_registered_doctor_starts_pending(client: TestClient) -> None:
    code = create_invitation(client, "invite-new-doctor-patient@example.com", "doctor")
    response = client.post(
        "/api/v1/auth/register-with-invitation",
        json={
            "email": "invited-doctor@example.com",
            "password": PASSWORD,
            "code": code,
        },
    )
    assert response.status_code == 201
    assert response.json()["user"]["doctor_verification_status"] == (
        "PENDING_VERIFICATION"
    )


# --- Admin endpoints -----------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/v1/admin/doctors"),
        ("post", "/api/v1/admin/doctors/{id}/verify"),
        ("post", "/api/v1/admin/doctors/{id}/reject"),
    ],
)
def test_admin_endpoints_reject_anonymous_and_non_admin_users(
    client: TestClient, api_engine, method: str, path: str
) -> None:
    doctor_id = make_user(api_engine, "doctor")
    url = path.format(id=doctor_id)

    assert getattr(client, method)(url).status_code == 401
    assert getattr(client, method)(url, headers=auth("not-a-jwt")).status_code == 401
    for role, status in (
        ("patient", None),
        ("parent", None),
        ("doctor", "VERIFIED"),
    ):
        user_id = make_user(api_engine, role, status)
        response = getattr(client, method)(
            url, headers=auth(token_for(api_engine, user_id))
        )
        assert response.status_code == 403
    with Session(api_engine) as db:
        assert db.get(User, doctor_id).doctor_verification_status == (
            "PENDING_VERIFICATION"
        )


def test_forged_admin_role_claim_is_not_trusted(client: TestClient, api_engine) -> None:
    patient_id = make_user(api_engine, "patient")
    forged = create_access_token(patient_id, "admin")

    response = client.get("/api/v1/admin/doctors", headers=auth(forged))

    assert response.status_code == 403


def test_admin_lists_doctors_with_status_filter_and_audits_the_view(
    client: TestClient, api_engine
) -> None:
    pending_id = make_user(api_engine, "doctor")
    verified_id = make_user(api_engine, "doctor", "VERIFIED")
    make_user(api_engine, "parent")
    admin_id, admin_token = make_admin(api_engine)

    everyone = client.get("/api/v1/admin/doctors", headers=auth(admin_token))
    pending = client.get(
        "/api/v1/admin/doctors?status=PENDING_VERIFICATION", headers=auth(admin_token)
    )
    invalid = client.get(
        "/api/v1/admin/doctors?status=UNKNOWN", headers=auth(admin_token)
    )

    assert everyone.status_code == 200
    assert {row["id"] for row in everyone.json()} == {
        str(pending_id),
        str(verified_id),
    }
    assert all("password_hash" not in row for row in everyone.json())
    assert [row["id"] for row in pending.json()] == [str(pending_id)]
    assert invalid.status_code == 422
    with Session(api_engine) as db:
        views = db.scalars(
            select(AuditLog).where(
                AuditLog.actor_id == admin_id,
                AuditLog.action == "admin.doctors_listed",
            )
        ).all()
        assert len(views) == 2


def test_verify_and_reject_are_audited_with_transition_details(
    client: TestClient, api_engine
) -> None:
    doctor_id = make_user(api_engine, "doctor")
    admin_id, admin_token = make_admin(api_engine)

    verify = client.post(
        f"/api/v1/admin/doctors/{doctor_id}/verify", headers=auth(admin_token)
    )
    reject = client.post(
        f"/api/v1/admin/doctors/{doctor_id}/reject",
        headers=auth(admin_token),
        json={"reason": "registration withdrawn"},
    )

    assert verify.status_code == 200
    assert verify.json()["doctor_verification_status"] == "VERIFIED"
    assert reject.status_code == 200
    assert reject.json()["doctor_verification_status"] == "REJECTED"
    with Session(api_engine) as db:
        entries = db.scalars(
            select(AuditLog)
            .where(AuditLog.target_id == doctor_id)
            .order_by(AuditLog.at)
        ).all()
        assert [(e.action, e.actor_id, e.details) for e in entries] == [
            (
                "admin.doctor_verified",
                admin_id,
                {"previous": "PENDING_VERIFICATION", "current": "VERIFIED"},
            ),
            (
                "admin.doctor_rejected",
                admin_id,
                {
                    "previous": "VERIFIED",
                    "current": "REJECTED",
                    "reason": "registration withdrawn",
                },
            ),
        ]


def test_repeated_decision_and_invalid_targets(client: TestClient, api_engine) -> None:
    doctor_id = make_user(api_engine, "doctor", "VERIFIED")
    patient_id = make_user(api_engine, "patient")
    _, admin_token = make_admin(api_engine)

    repeat = client.post(
        f"/api/v1/admin/doctors/{doctor_id}/verify", headers=auth(admin_token)
    )
    not_doctor = client.post(
        f"/api/v1/admin/doctors/{patient_id}/verify", headers=auth(admin_token)
    )
    missing = client.post(
        f"/api/v1/admin/doctors/{uuid4()}/reject", headers=auth(admin_token)
    )
    too_long = client.post(
        f"/api/v1/admin/doctors/{doctor_id}/reject",
        headers=auth(admin_token),
        json={"reason": "x" * 501},
    )

    assert repeat.status_code == 409
    assert not_doctor.status_code == 404
    assert missing.status_code == 404
    assert too_long.status_code == 422
    with Session(api_engine) as db:
        assert db.get(User, patient_id).doctor_verification_status is None
        assert db.get(User, doctor_id).doctor_verification_status == "VERIFIED"
        assert (
            db.scalar(select(AuditLog).where(AuditLog.action.like("admin.doctor_%")))
            is None
        )


# --- Admin bootstrap and constraints -------------------------------------


def test_admin_bootstrap_is_guarded_and_audited(client: TestClient, api_engine) -> None:
    with Session(api_engine) as db:
        admin = bootstrap_admin(db, " First.Admin@Example.org ", ADMIN_PASSWORD)
        assert admin.role == "admin"
        assert admin.email == "first.admin@example.org"
        assert admin.password_hash != ADMIN_PASSWORD
        audit = db.scalar(
            select(AuditLog).where(AuditLog.action == "admin.bootstrap_created")
        )
        assert audit.actor_id == admin.id and audit.target_id == admin.id

        with pytest.raises(AdminAlreadyExistsError):
            bootstrap_admin(db, "second@example.org", ADMIN_PASSWORD)
        with pytest.raises(BootstrapEmailInUseError):
            bootstrap_admin(
                db,
                "first.admin@example.org",
                ADMIN_PASSWORD,
                allow_additional=True,
            )
        with pytest.raises(ValueError):
            bootstrap_admin(db, "short@example.org", "short", allow_additional=True)
        second = bootstrap_admin(
            db,
            "second@example.org",
            ADMIN_PASSWORD,
            allow_additional=True,
        )
        assert second.role == "admin"

    token = login(client, "first.admin@example.org", ADMIN_PASSWORD)
    assert token.status_code == 200
    response = client.get(
        "/api/v1/admin/doctors", headers=auth(token.json()["access_token"])
    )
    assert response.status_code == 200


def test_new_doctor_defaults_to_pending_and_database_enforces_status(
    api_engine,
) -> None:
    doctor_id = make_user(api_engine, "doctor")
    parent_id = make_user(api_engine, "parent")
    with Session(api_engine) as db:
        assert db.get(User, doctor_id).doctor_verification_status == (
            "PENDING_VERIFICATION"
        )
        assert db.get(User, parent_id).doctor_verification_status is None

    for role, status in (
        ("doctor", "APPROVED"),
        ("patient", "VERIFIED"),
        ("admin", "PENDING_VERIFICATION"),
    ):
        with Session(api_engine) as db:
            db.add(
                User(
                    email=f"bad-{role}@example.com",
                    password_hash="test",
                    role=role,
                    doctor_verification_status=status,
                )
            )
            with pytest.raises(IntegrityError):
                db.commit()

    with Session(api_engine) as db:
        doctor = db.get(User, doctor_id)
        doctor.doctor_verification_status = None
        with pytest.raises(IntegrityError):
            db.commit()
