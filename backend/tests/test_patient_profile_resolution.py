"""Stage 2: patients are addressed by PatientProfile id, never by user id.

Every profile created here through the API or the helpers has an id that
differs from its owner's user id, so a code path that confused the two would
fail. Profiles migrated by b3e8d5f0c1a7 (id == user_id) are covered by
test_migrated_profile_with_equal_ids_keeps_working.
"""

from typing import Annotated
from uuid import UUID, uuid4

import pytest
import test_auth_users as shared
from app.api.dependencies import PatientAccess, get_db, require_access
from app.core.security import create_access_token
from app.models.audit_log import AuditLog
from app.models.care_link import CareLink
from app.models.patient_profile import PatientProfile
from app.models.user import User
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

api_engine = shared.api_engine
client = shared.client
configured_jwt_secret = shared.configured_jwt_secret
login = shared.login
register = shared.register


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def data_client(api_engine):
    """A minimal app with patient-data routes guarded by require_access."""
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
        access: Annotated[PatientAccess, Depends(require_access("glucose"))],
        db: Annotated[Session, Depends(get_db)],
    ) -> dict:
        db.commit()
        return {"profile_id": str(access.profile.id)}

    @test_app.get("/patients/{patient_id}/alerts")
    def read_alerts(
        patient_id: UUID,
        access: Annotated[PatientAccess, Depends(require_access("alerts"))],
        db: Annotated[Session, Depends(get_db)],
    ) -> dict:
        db.commit()
        return {"profile_id": str(access.profile.id)}

    test_app.dependency_overrides[get_db] = override_get_db
    with TestClient(test_app) as test_client:
        yield test_client


class Patient:
    """A patient registered through the public API."""

    def __init__(self, client: TestClient, email: str, date_of_birth: str) -> None:
        response = register(client, email, profile={"date_of_birth": date_of_birth})
        assert response.status_code == 201
        self.user_id = UUID(response.json()["id"])
        self.token = login(client, email).json()["access_token"]
        profile = client.get("/api/v1/users/me/profile", headers=auth(self.token))
        assert profile.status_code == 200
        self.profile_id = UUID(profile.json()["id"])
        assert UUID(profile.json()["user_id"]) == self.user_id
        assert self.profile_id != self.user_id

    def invite(self, client: TestClient, role: str) -> str:
        response = client.post(
            "/api/v1/invites", headers=auth(self.token), json={"for_role": role}
        )
        assert response.status_code == 201
        return response.json()["code"]


def make_member(engine, role: str) -> tuple[UUID, str]:
    with Session(engine) as db:
        member = User(
            email=f"{role}-{uuid4().hex[:10]}@example.com",
            password_hash="test",
            role=role,
            doctor_verification_status="VERIFIED" if role == "doctor" else None,
        )
        db.add(member)
        db.commit()
        return member.id, create_access_token(member.id, role)


def accept(client: TestClient, token: str, code: str, consent: bool = False) -> dict:
    response = client.post(
        "/api/v1/invites/accept",
        headers=auth(token),
        json={"code": code, "legal_representative_consent": consent},
    )
    assert response.status_code == 201
    return response.json()


def medical_reads(engine, actor_id: UUID) -> list[AuditLog]:
    with Session(engine) as db:
        return list(
            db.scalars(
                select(AuditLog).where(
                    AuditLog.actor_id == actor_id, AuditLog.action == "medical.read"
                )
            ).all()
        )


# --- Patients and doctors --------------------------------------------------


def test_doctor_link_addresses_the_patient_by_profile_id(
    client: TestClient, data_client: TestClient, api_engine
) -> None:
    patient = Patient(client, "resolve-adult@example.com", "1990-04-02")
    doctor_id, doctor_token = make_member(api_engine, "doctor")

    link = accept(client, doctor_token, patient.invite(client, "doctor"))

    assert link["patient_id"] == str(patient.profile_id)
    assert link["profile_id"] == str(patient.profile_id)
    assert link["member_id"] == str(doctor_id)
    by_profile = data_client.get(
        f"/patients/{patient.profile_id}/glucose", headers=auth(doctor_token)
    )
    assert by_profile.status_code == 200
    assert by_profile.json() == {"profile_id": str(patient.profile_id)}
    by_user_id = data_client.get(
        f"/patients/{patient.user_id}/glucose", headers=auth(doctor_token)
    )
    assert by_user_id.status_code == 403

    reads = medical_reads(api_engine, doctor_id)
    assert [read.target_id for read in reads] == [patient.profile_id]
    with Session(api_engine) as db:
        accepted = db.scalar(
            select(AuditLog).where(
                AuditLog.actor_id == doctor_id,
                AuditLog.action == "sharing.invite_accepted",
            )
        )
        assert accepted.target_id == patient.profile_id
        # The link row references the profile, not the patient's account.
        stored = db.scalar(select(CareLink).where(CareLink.member_id == doctor_id))
        assert stored.profile_id == patient.profile_id
        assert stored.profile_id != patient.user_id


def test_patient_reads_own_data_by_profile_id_only(
    client: TestClient, data_client: TestClient, api_engine
) -> None:
    patient = Patient(client, "resolve-self@example.com", "1985-01-01")
    other = Patient(client, "resolve-self-other@example.com", "1985-01-01")

    own = data_client.get(
        f"/patients/{patient.profile_id}/glucose", headers=auth(patient.token)
    )
    assert own.status_code == 200
    assert (
        data_client.get(
            f"/patients/{patient.user_id}/glucose", headers=auth(patient.token)
        ).status_code
        == 403
    )
    assert (
        data_client.get(
            f"/patients/{other.profile_id}/glucose", headers=auth(patient.token)
        ).status_code
        == 403
    )
    # Reading one's own profile is not an audited cross-user read.
    assert medical_reads(api_engine, patient.user_id) == []


def test_patient_without_profile_cannot_create_invites(
    client: TestClient, api_engine
) -> None:
    with Session(api_engine) as db:
        user = User(
            email="no-profile@example.com", password_hash="test", role="patient"
        )
        db.add(user)
        db.commit()
        token = create_access_token(user.id, "patient")

    response = client.post(
        "/api/v1/invites", headers=auth(token), json={"for_role": "doctor"}
    )

    assert response.status_code == 409


# --- Parents with several children ------------------------------------------


def test_parent_with_multiple_children_and_revocation(
    client: TestClient, data_client: TestClient, api_engine
) -> None:
    first = Patient(client, "child-one@example.com", "2013-03-03")
    second = Patient(client, "child-two@example.com", "2015-05-05")
    outsider = Patient(client, "child-outsider@example.com", "2014-04-04")
    parent_id, parent_token = make_member(api_engine, "parent")

    first_link = accept(client, parent_token, first.invite(client, "parent"), True)
    second_link = accept(client, parent_token, second.invite(client, "parent"), True)

    links = client.get("/api/v1/links", headers=auth(parent_token)).json()
    assert {link["patient_id"] for link in links} == {
        str(first.profile_id),
        str(second.profile_id),
    }
    assert all(link["patient_id"] == link["profile_id"] for link in links)
    assert not {link["patient_id"] for link in links} & {
        str(first.user_id),
        str(second.user_id),
    }

    for child in (first, second):
        response = data_client.get(
            f"/patients/{child.profile_id}/glucose", headers=auth(parent_token)
        )
        assert response.status_code == 200
        assert response.json() == {"profile_id": str(child.profile_id)}
    assert (
        data_client.get(
            f"/patients/{outsider.profile_id}/glucose", headers=auth(parent_token)
        ).status_code
        == 403
    )
    assert {read.target_id for read in medical_reads(api_engine, parent_id)} == {
        first.profile_id,
        second.profile_id,
    }

    # The first child revokes the parent; the second link is unaffected. A
    # minor may not remove their last guardian (Stage 6, D8), so another
    # consented parent is linked first.
    _, other_parent_token = make_member(api_engine, "parent")
    accept(client, other_parent_token, first.invite(client, "parent"), True)
    revoke = client.delete(
        f"/api/v1/links/{first_link['id']}", headers=auth(first.token)
    )
    assert revoke.status_code == 204
    assert (
        data_client.get(
            f"/patients/{first.profile_id}/glucose", headers=auth(parent_token)
        ).status_code
        == 403
    )
    assert (
        data_client.get(
            f"/patients/{second.profile_id}/glucose", headers=auth(parent_token)
        ).status_code
        == 200
    )
    statuses = {
        link["id"]: link["status"]
        for link in client.get("/api/v1/links", headers=auth(parent_token)).json()
    }
    assert statuses == {first_link["id"]: "revoked", second_link["id"]: "active"}
    with Session(api_engine) as db:
        revoked = db.scalar(
            select(AuditLog).where(
                AuditLog.actor_id == first.user_id,
                AuditLog.action == "sharing.revoked",
            )
        )
        assert revoked.target_id == first.profile_id


def test_minor_requires_legal_consent_resolved_from_profile(
    client: TestClient, api_engine
) -> None:
    child = Patient(client, "consent-child@example.com", "2014-06-06")
    _, parent_token = make_member(api_engine, "parent")
    code = child.invite(client, "parent")

    denied = client.post(
        "/api/v1/invites/accept", headers=auth(parent_token), json={"code": code}
    )
    assert denied.status_code == 403
    assert accept(client, parent_token, code, consent=True)["patient_id"] == str(
        child.profile_id
    )


# --- Link management by the patient ------------------------------------------


def test_patient_manages_links_through_own_profile(
    client: TestClient, data_client: TestClient, api_engine
) -> None:
    patient = Patient(client, "manage-links@example.com", "1992-02-02")
    other = Patient(client, "manage-links-other@example.com", "1992-02-02")
    _, parent_token = make_member(api_engine, "parent")
    link = accept(client, parent_token, patient.invite(client, "parent"), True)

    own_links = client.get("/api/v1/links", headers=auth(patient.token)).json()
    assert [item["id"] for item in own_links] == [link["id"]]
    assert own_links[0]["patient_id"] == str(patient.profile_id)
    assert client.get("/api/v1/links", headers=auth(other.token)).json() == []

    foreign_patch = client.patch(
        f"/api/v1/links/{link['id']}",
        headers=auth(other.token),
        json={"visibility": "alerts_only"},
    )
    assert foreign_patch.status_code == 403
    foreign_revoke = client.delete(
        f"/api/v1/links/{link['id']}", headers=auth(other.token)
    )
    assert foreign_revoke.status_code == 403

    patched = client.patch(
        f"/api/v1/links/{link['id']}",
        headers=auth(patient.token),
        json={"visibility": "alerts_only"},
    )
    assert patched.status_code == 200
    assert patched.json()["patient_id"] == str(patient.profile_id)
    url = f"/patients/{patient.profile_id}"
    assert data_client.get(
        f"{url}/glucose", headers=auth(parent_token)
    ).status_code == (403)
    assert data_client.get(f"{url}/alerts", headers=auth(parent_token)).status_code == (
        200
    )


def test_member_can_revoke_their_own_link(
    client: TestClient, data_client: TestClient, api_engine
) -> None:
    patient = Patient(client, "member-revoke@example.com", "1980-08-08")
    _, doctor_token = make_member(api_engine, "doctor")
    link = accept(client, doctor_token, patient.invite(client, "doctor"))
    url = f"/patients/{patient.profile_id}/glucose"
    assert data_client.get(url, headers=auth(doctor_token)).status_code == 200

    revoke = client.delete(f"/api/v1/links/{link['id']}", headers=auth(doctor_token))

    assert revoke.status_code == 204
    assert data_client.get(url, headers=auth(doctor_token)).status_code == 403


def test_access_history_shows_reads_of_own_profile(
    client: TestClient, data_client: TestClient, api_engine
) -> None:
    patient = Patient(client, "history-profile@example.com", "1975-07-07")
    other = Patient(client, "history-profile-other@example.com", "1975-07-07")
    doctor_id, doctor_token = make_member(api_engine, "doctor")
    accept(client, doctor_token, patient.invite(client, "doctor"))
    assert (
        data_client.get(
            f"/patients/{patient.profile_id}/glucose", headers=auth(doctor_token)
        ).status_code
        == 200
    )

    history = client.get("/api/v1/me/access-history", headers=auth(patient.token))
    reads = [entry for entry in history.json() if entry["action"] == "medical.read"]
    assert [(r["actor_id"], r["target_id"]) for r in reads] == [
        (str(doctor_id), str(patient.profile_id))
    ]
    other_history = client.get("/api/v1/me/access-history", headers=auth(other.token))
    assert all(
        entry["target_id"] != str(patient.profile_id) for entry in other_history.json()
    )


# --- Migrated data -----------------------------------------------------------


def test_migrated_profile_with_equal_ids_keeps_working(
    client: TestClient, data_client: TestClient, api_engine
) -> None:
    """Profiles that existed before b3e8d5f0c1a7 kept id == user_id."""
    with Session(api_engine) as db:
        patient = User(email="migrated@example.com", password_hash="t", role="patient")
        db.add(patient)
        db.flush()
        db.add(PatientProfile(id=patient.id, user_id=patient.id))
        doctor = User(
            email="migrated-doctor@example.com",
            password_hash="t",
            role="doctor",
            doctor_verification_status="VERIFIED",
        )
        db.add(doctor)
        db.flush()
        db.add(
            CareLink(
                profile_id=patient.id,  # migrated profile: id == user_id
                member_id=doctor.id,
                role="doctor",
                visibility="full",
                status="active",
            )
        )
        db.commit()
        patient_id, doctor_token = patient.id, create_access_token(doctor.id, "doctor")

    response = data_client.get(
        f"/patients/{patient_id}/glucose", headers=auth(doctor_token)
    )
    links = client.get("/api/v1/links", headers=auth(doctor_token)).json()

    assert response.status_code == 200
    assert [link["patient_id"] for link in links] == [str(patient_id)]
