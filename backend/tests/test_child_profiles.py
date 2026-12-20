"""Stage 5: parent-created child profiles and parent management.

Covers creation (roles, validation, consent, age rules), the parent's child
list with relationship and consent status, reading a child profile, editing by
the primary parent only, isolation between children, audit logging, the Stage
4 rules on account-less profiles, and concurrency with account deletion.
"""

import json
import threading
import time as clock
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import pytest
import test_account_deletion as td
from app.models.audit_log import AuditLog
from app.models.care_link import CareLink
from app.models.glucose_reading import GlucoseReading
from app.models.patient_profile import PatientProfile
from app.models.user import DOCTOR_VERIFIED, User, deleted_account_email
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

api_engine = td.api_engine
client = td.client
configured_jwt_secret = td.configured_jwt_secret
audit_trigger = td.audit_trigger

auth = td.auth
add_user = td.add_user
add_link = td.add_link
token = td.token
TODAY = date.today()
CHILDREN = "/api/v1/children"


# --- helpers -----------------------------------------------------------------


def years_ago(years: int, extra_days: int = 0) -> date:
    """The date ``years`` whole years before today (Feb 29 falls back to Feb 28)."""
    try:
        day = TODAY.replace(year=TODAY.year - years)
    except ValueError:
        day = TODAY.replace(year=TODAY.year - years, day=28)
    return day + timedelta(days=extra_days)


def child_body(**fields) -> dict:
    body = {
        "display_name": "Aliya",
        "diabetes_type": "1",
        "treatment_type": "insulin",
        "date_of_birth": years_ago(8).isoformat(),
        "legal_representative_consent": True,
    }
    body.update(fields)
    return {key: value for key, value in body.items() if value is not ...}


def create_child(client: TestClient, bearer: str, **fields):
    return client.post(CHILDREN, headers=auth(bearer), json=child_body(**fields))


def new_parent(engine) -> tuple[UUID, str]:
    parent_id = add_user(engine, "parent")
    return parent_id, token(engine, parent_id)


def created_child(client: TestClient, engine, bearer: str, **fields) -> UUID:
    response = create_child(client, bearer, **fields)
    assert response.status_code == 201, response.text
    return UUID(response.json()["profile_id"])


def count(engine, model) -> int:
    with Session(engine) as db:
        return db.scalar(select(func.count()).select_from(model))


def profile_row(engine, profile_id: UUID) -> PatientProfile:
    with Session(engine) as db:
        return db.get(PatientProfile, profile_id)


def links_of(engine, profile_id: UUID) -> list[CareLink]:
    with Session(engine) as db:
        return list(
            db.scalars(select(CareLink).where(CareLink.profile_id == profile_id)).all()
        )


def new_audit(engine, before: list[dict]) -> list[dict]:
    known = {row["id"] for row in before}
    return [row for row in td.audit_rows(engine) if row["id"] not in known]


def set_link(engine, link_id: UUID, **values) -> None:
    with Session(engine) as db:
        link = db.get(CareLink, link_id)
        for key, value in values.items():
            setattr(link, key, value)
        db.commit()


def link_id_of(engine, profile_id: UUID, member_id: UUID) -> UUID:
    with Session(engine) as db:
        return db.scalar(
            select(CareLink.id).where(
                CareLink.profile_id == profile_id, CareLink.member_id == member_id
            )
        )


def set_display_name(engine, profile_id: UUID, name: str) -> None:
    with Session(engine) as db:
        db.get(PatientProfile, profile_id).display_name = name
        db.commit()


def listed(client: TestClient, bearer: str) -> dict[UUID, dict]:
    response = client.get(CHILDREN, headers=auth(bearer))
    assert response.status_code == 200, response.text
    return {UUID(entry["profile_id"]): entry for entry in response.json()}


def wait_for_lock_waiter(engine, pattern: str, timeout: float = 15.0) -> None:
    deadline = clock.monotonic() + timeout
    with engine.connect() as connection:
        while clock.monotonic() < deadline:
            waiting = connection.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE datname = current_database() AND pid <> pg_backend_pid() "
                    "AND wait_event_type = 'Lock' AND query ILIKE :pattern"
                ),
                {"pattern": pattern},
            ).scalar_one()
            if waiting:
                return
            connection.rollback()
            clock.sleep(0.05)
    pytest.fail("expected a session waiting for a lock")


# --- creation ----------------------------------------------------------------


def test_parent_creates_a_child_profile_without_an_account(
    client: TestClient, api_engine
) -> None:
    parent_id, bearer = new_parent(api_engine)
    users_before = count(api_engine, User)
    audit_before = td.audit_rows(api_engine)

    response = create_child(client, bearer, display_name="  Aliya  ")

    assert response.status_code == 201, response.text
    body = response.json()
    profile_id = UUID(body["profile_id"])
    assert profile_id != parent_id
    assert body["display_name"] == "Aliya"
    assert body["has_own_account"] is False
    assert body["diabetes_type"] == "1"
    assert body["units"] == "mmol/L"
    assert body["relationship"]["is_primary"] is True
    assert body["relationship"]["access"] == "full"
    assert body["relationship"]["visibility"] == "full"
    assert body["relationship"]["legal_representative_consent"] is True
    assert "user_id" not in body and "created_by_id" not in body
    assert "carb_ratio" not in body and "max_single_dose" not in body

    profile = profile_row(api_engine, profile_id)
    assert profile.user_id is None
    assert profile.created_by_id == parent_id
    assert profile.display_name == "Aliya"
    (link,) = links_of(api_engine, profile_id)
    assert (link.member_id, link.role, link.visibility, link.status) == (
        parent_id,
        "parent",
        "full",
        "active",
    )
    assert link.legal_representative_consent is True
    assert UUID(body["relationship"]["link_id"]) == link.id

    # No child account is created.
    assert count(api_engine, User) == users_before
    added = new_audit(api_engine, audit_before)
    assert sorted(row["action"] for row in added) == [
        "profile.child_created",
        "sharing.link_created",
    ]
    assert all(row["target_id"] == str(profile_id) for row in added)
    assert all(row["actor_id"] == str(parent_id) for row in added)
    assert "Aliya" not in json.dumps(added)


@pytest.mark.parametrize("role", ["patient", "doctor", "admin"])
def test_only_parents_create_child_profiles(
    client: TestClient, api_engine, role: str
) -> None:
    if role == "patient":
        actor_id, _ = td.add_patient(api_engine, td.ADULT_DOB)
    else:
        actor_id = add_user(api_engine, role)
    profiles_before = count(api_engine, PatientProfile)

    response = create_child(client, token(api_engine, actor_id))

    assert response.status_code == 403
    assert response.json() == {"detail": "Insufficient permissions"}
    assert count(api_engine, PatientProfile) == profiles_before
    assert count(api_engine, CareLink) == 0


def test_child_endpoints_require_authentication(client: TestClient, api_engine) -> None:
    some_id = uuid4()
    assert client.post(CHILDREN, json=child_body()).status_code == 401
    assert client.get(CHILDREN).status_code == 401
    assert client.get(f"{CHILDREN}/{some_id}").status_code == 401
    assert client.patch(f"{CHILDREN}/{some_id}", json={}).status_code == 401


@pytest.mark.parametrize(
    "fields",
    [
        {"legal_representative_consent": ...},
        {"legal_representative_consent": False},
        {"date_of_birth": years_ago(18).isoformat()},
        {"date_of_birth": years_ago(40).isoformat()},
        {"date_of_birth": (TODAY + timedelta(days=1)).isoformat()},
        {"display_name": "x" * 51},
        {"display_name": "   "},
        {"diabetes_type": "3"},
        {"units": None},
        {"user_id": str(uuid4())},
        {"created_by_id": str(uuid4())},
        {"carb_ratio": 10},
        {"max_single_dose": 5},
        {"role": "patient"},
    ],
)
def test_child_creation_validates_its_input(
    client: TestClient, api_engine, fields: dict
) -> None:
    _, bearer = new_parent(api_engine)
    response = create_child(client, bearer, **fields)
    assert response.status_code == 422, response.text
    assert count(api_engine, PatientProfile) == 0
    assert count(api_engine, CareLink) == 0


@pytest.mark.parametrize(
    "date_of_birth",
    [
        None,
        years_ago(0),
        years_ago(10),
        years_ago(11),
        years_ago(17),
        years_ago(18, extra_days=1),
    ],
)
def test_unknown_birth_date_and_ages_under_18_are_accepted(
    client: TestClient, api_engine, date_of_birth: date | None
) -> None:
    _, bearer = new_parent(api_engine)
    dob = date_of_birth.isoformat() if date_of_birth else None
    response = create_child(client, bearer, date_of_birth=dob, display_name=None)
    assert response.status_code == 201, response.text
    assert response.json()["date_of_birth"] == dob
    assert response.json()["display_name"] is None


# --- several children, listing and relationship status ------------------------


def test_parent_manages_several_children_each_with_its_own_identity(
    client: TestClient, api_engine
) -> None:
    parent_id, bearer = new_parent(api_engine)
    ids = [
        created_child(client, api_engine, bearer, display_name=name)
        for name in ("Aliya", "Timur", "Dana")
    ]

    assert len(set(ids)) == 3 and parent_id not in ids
    children = listed(client, bearer)
    assert set(children) == set(ids)
    assert [children[i]["display_name"] for i in ids] == ["Aliya", "Timur", "Dana"]
    for entry in children.values():
        assert entry["has_own_account"] is False
        assert entry["relationship"]["is_primary"] is True
        assert entry["relationship"]["access"] == "full"
        assert set(entry) == {
            "profile_id",
            "display_name",
            "has_own_account",
            "relationship",
        }

    # Medical history belongs to one profile, never to the parent or a sibling.
    td.add_history(api_engine, ids[0], parent_id)
    with Session(api_engine) as db:
        owners = set(db.scalars(select(GlucoseReading.profile_id)).all())
    assert owners == {ids[0]}
    assert all(td.can_read(api_engine, parent_id, child) for child in ids)


def test_child_list_shows_relationship_and_consent_status(
    client: TestClient, api_engine
) -> None:
    parent_id, bearer = new_parent(api_engine)
    _, other_bearer = new_parent(api_engine)

    own_child = created_child(client, api_engine, bearer, display_name="Own")
    _, teen_profile = td.add_patient(api_engine, td.MINOR_DOB)
    add_link(api_engine, teen_profile, parent_id, consent=True)
    _, adult_profile = td.add_patient(api_engine, td.ADULT_DOB)
    add_link(api_engine, adult_profile, parent_id, visibility="alerts_only")
    _, unconsented_profile = td.add_patient(api_engine, td.MINOR_DOB)
    set_display_name(api_engine, unconsented_profile, "Hidden")
    add_link(api_engine, unconsented_profile, parent_id)
    _, managed_profile = td.add_patient(api_engine, td.MINOR_DOB)
    add_link(api_engine, managed_profile, parent_id, consent=True)
    with Session(api_engine) as db:  # as left by the minor's account deletion
        db.get(PatientProfile, managed_profile).user_id = None
        db.commit()
    _, revoked_profile = td.add_patient(api_engine, td.MINOR_DOB)
    revoked = add_link(api_engine, revoked_profile, parent_id, consent=True)
    set_link(api_engine, revoked, status="revoked", revoked_at=datetime.now(UTC))
    _, doctor_profile = td.add_patient(api_engine, td.ADULT_DOB)
    add_link(api_engine, doctor_profile, add_user(api_engine, "doctor"), "doctor")
    others_child = created_child(client, api_engine, other_bearer)

    children = listed(client, bearer)

    assert set(children) == {
        own_child,
        teen_profile,
        adult_profile,
        unconsented_profile,
        managed_profile,
    }
    expected = {
        own_child: (False, True, "full", "Own"),
        teen_profile: (True, False, "full", None),
        adult_profile: (True, False, "alerts_only", None),
        unconsented_profile: (True, False, "consent_required", None),
        managed_profile: (False, False, "full", None),
    }
    for profile_id, (has_account, primary, access, name) in expected.items():
        entry = children[profile_id]
        assert entry["has_own_account"] is has_account, profile_id
        assert entry["relationship"]["is_primary"] is primary, profile_id
        assert entry["relationship"]["access"] == access, profile_id
        assert entry["display_name"] == name, profile_id
    assert others_child not in children
    assert set(listed(client, other_bearer)) == {others_child}


def test_child_endpoints_are_for_parents_only(client: TestClient, api_engine) -> None:
    parent_id, bearer = new_parent(api_engine)
    child = created_child(client, api_engine, bearer)
    patient_id, _ = td.add_patient(api_engine, td.ADULT_DOB)
    doctor_id = add_user(api_engine, "doctor")
    add_link(api_engine, child, doctor_id, "doctor")
    for actor in (patient_id, doctor_id, add_user(api_engine, "admin")):
        headers = auth(token(api_engine, actor))
        assert client.get(CHILDREN, headers=headers).status_code == 403
        assert client.get(f"{CHILDREN}/{child}", headers=headers).status_code == 403
        response = client.patch(
            f"{CHILDREN}/{child}", headers=headers, json={"display_name": "X"}
        )
        assert response.status_code == 403
    assert profile_row(api_engine, child).display_name == "Aliya"
    assert parent_id is not None


# --- reading a child profile -------------------------------------------------


def test_parent_reads_a_child_profile_and_the_read_is_audited(
    client: TestClient, api_engine
) -> None:
    parent_id, bearer = new_parent(api_engine)
    child = created_child(
        client,
        api_engine,
        bearer,
        thresholds={"low": 3.9},
        quiet_hours={"from": "22:00"},
    )
    before = td.audit_rows(api_engine)

    response = client.get(f"{CHILDREN}/{child}", headers=auth(bearer))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["profile_id"] == str(child)
    assert body["thresholds"] == {"low": 3.9}
    assert body["quiet_hours"] == {"from": "22:00"}
    assert body["relationship"]["is_primary"] is True
    (row,) = new_audit(api_engine, before)
    assert row["action"] == "medical.read"
    assert row["actor_id"] == str(parent_id)
    assert row["target_id"] == str(child)
    assert row["details"] == {"resource": "profile", "relationship": "parent"}


def test_alerts_only_and_missing_consent_never_reach_the_profile(
    client: TestClient, api_engine
) -> None:
    _, creator_bearer = new_parent(api_engine)
    child = created_child(client, api_engine, creator_bearer)
    viewer_id, viewer_bearer = new_parent(api_engine)
    link = add_link(
        api_engine, child, viewer_id, consent=True, visibility="alerts_only"
    )
    before = td.audit_rows(api_engine)

    assert (
        client.get(f"{CHILDREN}/{child}", headers=auth(viewer_bearer)).status_code
        == 403
    )
    assert new_audit(api_engine, before) == []
    assert td.can_read(api_engine, viewer_id, child, "alerts")
    assert not td.can_read(api_engine, viewer_id, child, "profile")

    set_link(api_engine, link, visibility="full", legal_representative_consent=False)
    assert (
        client.get(f"{CHILDREN}/{child}", headers=auth(viewer_bearer)).status_code
        == 403
    )
    assert listed(client, viewer_bearer)[child]["relationship"]["access"] == (
        "consent_required"
    )

    set_link(api_engine, link, legal_representative_consent=True)
    response = client.get(f"{CHILDREN}/{child}", headers=auth(viewer_bearer))
    assert response.status_code == 200
    assert response.json()["relationship"]["is_primary"] is False


def test_parent_of_a_child_with_an_account_reads_but_never_edits(
    client: TestClient, api_engine
) -> None:
    parent_id, bearer = new_parent(api_engine)
    _, teen_profile = td.add_patient(api_engine, td.MINOR_DOB)
    add_link(api_engine, teen_profile, parent_id, consent=True)

    read = client.get(f"{CHILDREN}/{teen_profile}", headers=auth(bearer))
    assert read.status_code == 200
    assert read.json()["has_own_account"] is True
    assert read.json()["relationship"]["is_primary"] is False

    patch = client.patch(
        f"{CHILDREN}/{teen_profile}", headers=auth(bearer), json={"display_name": "X"}
    )
    assert patch.status_code == 403
    assert profile_row(api_engine, teen_profile).display_name is None


# --- isolation between children ----------------------------------------------


def test_one_child_is_never_reachable_through_another(
    client: TestClient, api_engine
) -> None:
    first_id, first_bearer = new_parent(api_engine)
    _, second_bearer = new_parent(api_engine)
    first_child = created_child(client, api_engine, first_bearer, display_name="A")
    second_child = created_child(client, api_engine, second_bearer, display_name="B")
    before = td.audit_rows(api_engine)

    denied = []
    for bearer, target in (
        (first_bearer, second_child),
        (second_bearer, first_child),
        (first_bearer, uuid4()),
        (first_bearer, first_id),  # a user id is never a profile id
    ):
        denied.append(client.get(f"{CHILDREN}/{target}", headers=auth(bearer)))
        denied.append(
            client.patch(
                f"{CHILDREN}/{target}", headers=auth(bearer), json={"display_name": "Z"}
            )
        )
    assert {response.status_code for response in denied} == {403}
    assert {response.text for response in denied} == {'{"detail":"Access denied"}'}
    assert new_audit(api_engine, before) == []
    assert profile_row(api_engine, first_child).display_name == "A"
    assert profile_row(api_engine, second_child).display_name == "B"


def test_revoked_link_stops_access_on_the_next_request(
    client: TestClient, api_engine
) -> None:
    parent_id, bearer = new_parent(api_engine)
    teen_id, teen_profile = td.add_patient(api_engine, td.MINOR_DOB)
    link = add_link(api_engine, teen_profile, parent_id, consent=True)
    # A minor may not remove their last guardian (Stage 6, D8).
    add_link(api_engine, teen_profile, add_user(api_engine, "parent"), consent=True)
    assert (
        client.get(f"{CHILDREN}/{teen_profile}", headers=auth(bearer)).status_code
        == 200
    )

    revoke = client.delete(
        f"/api/v1/links/{link}", headers=auth(token(api_engine, teen_id))
    )
    assert revoke.status_code == 204

    assert (
        client.get(f"{CHILDREN}/{teen_profile}", headers=auth(bearer)).status_code
        == 403
    )
    assert teen_profile not in listed(client, bearer)


# --- editing: primary parent only --------------------------------------------


def test_primary_parent_edits_a_child_profile(client: TestClient, api_engine) -> None:
    parent_id, bearer = new_parent(api_engine)
    child = created_child(client, api_engine, bearer)
    before = td.audit_rows(api_engine)
    new_dob = years_ago(11).isoformat()

    response = client.patch(
        f"{CHILDREN}/{child}",
        headers=auth(bearer),
        json={
            "display_name": "Aliya B.",
            "thresholds": {"low": 4.0},
            "date_of_birth": new_dob,
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["display_name"] == "Aliya B."
    profile = profile_row(api_engine, child)
    assert profile.display_name == "Aliya B."
    assert profile.thresholds == {"low": 4.0}
    assert profile.date_of_birth.isoformat() == new_dob
    assert profile.diabetes_type == "1"  # untouched
    (row,) = new_audit(api_engine, before)
    assert row["action"] == "profile.updated"
    assert row["actor_id"] == str(parent_id)
    assert row["details"] == {
        "fields": ["date_of_birth", "display_name", "thresholds"],
        "relationship": "parent",
    }
    assert "Aliya" not in json.dumps(row) and "4.0" not in json.dumps(row)

    # null clears the name; an empty patch changes nothing and audits nothing.
    cleared = client.patch(
        f"{CHILDREN}/{child}", headers=auth(bearer), json={"display_name": None}
    )
    assert cleared.status_code == 200
    assert profile_row(api_engine, child).display_name is None
    before = td.audit_rows(api_engine)
    assert (
        client.patch(f"{CHILDREN}/{child}", headers=auth(bearer), json={}).status_code
        == 200
    )
    assert new_audit(api_engine, before) == []


@pytest.mark.parametrize(
    "patch",
    [
        {"carb_ratio": 12},
        {"max_single_dose": 4},
        {"units": None},
        {"language": None},
        {"date_of_birth": years_ago(18).isoformat()},
        {"display_name": ""},
        {"user_id": str(uuid4())},
        {"created_by_id": str(uuid4())},
        {"legal_representative_consent": True},
    ],
)
def test_child_patch_validates_its_input(
    client: TestClient, api_engine, patch: dict
) -> None:
    _, bearer = new_parent(api_engine)
    child = created_child(client, api_engine, bearer)
    response = client.patch(f"{CHILDREN}/{child}", headers=auth(bearer), json=patch)
    assert response.status_code == 422
    profile = profile_row(api_engine, child)
    assert profile.display_name == "Aliya"
    assert profile.carb_ratio is None and profile.user_id is None


def test_a_connected_parent_never_gets_primary_permissions(
    client: TestClient, api_engine
) -> None:
    creator_id, creator_bearer = new_parent(api_engine)
    child = created_child(client, api_engine, creator_bearer)
    second_id, second_bearer = new_parent(api_engine)
    add_link(api_engine, child, second_id, consent=True, visibility="full")

    entry = listed(client, second_bearer)[child]
    assert entry["relationship"]["is_primary"] is False
    assert entry["relationship"]["access"] == "full"
    response = client.patch(
        f"{CHILDREN}/{child}", headers=auth(second_bearer), json={"display_name": "X"}
    )
    assert response.status_code == 403
    assert profile_row(api_engine, child).display_name == "Aliya"
    assert creator_id is not None


@pytest.mark.parametrize(
    "change",
    [
        {"visibility": "alerts_only"},
        {"legal_representative_consent": False},
        {"status": "revoked"},
    ],
)
def test_primary_rights_need_an_active_consented_full_link(
    client: TestClient, api_engine, change: dict
) -> None:
    creator_id, bearer = new_parent(api_engine)
    child = created_child(client, api_engine, bearer)
    set_link(api_engine, link_id_of(api_engine, child, creator_id), **change)

    response = client.patch(
        f"{CHILDREN}/{child}", headers=auth(bearer), json={"display_name": "X"}
    )

    assert response.status_code == 403
    assert profile_row(api_engine, child).display_name == "Aliya"


def test_guardian_managed_profile_has_no_primary_parent(
    client: TestClient, api_engine
) -> None:
    parent_id, bearer = new_parent(api_engine)
    minor_id, minor_profile = td.add_patient(api_engine, td.MINOR_DOB)
    add_link(api_engine, minor_profile, parent_id, consent=True)
    assert td.delete_me(client, token(api_engine, minor_id)).status_code == 204

    entry = listed(client, bearer)[minor_profile]
    assert entry["has_own_account"] is False
    assert entry["relationship"]["is_primary"] is False
    assert (
        client.get(f"{CHILDREN}/{minor_profile}", headers=auth(bearer)).status_code
        == 200
    )
    response = client.patch(
        f"{CHILDREN}/{minor_profile}", headers=auth(bearer), json={"display_name": "X"}
    )
    assert response.status_code == 403


# --- Stage 4 rules on created children ---------------------------------------


def test_stage4_rules_apply_to_parent_created_children(
    client: TestClient, api_engine
) -> None:
    creator_id, creator_bearer = new_parent(api_engine)
    child = created_child(client, api_engine, creator_bearer)
    creator_link = link_id_of(api_engine, child, creator_id)

    # The creator is the only guardian: they can neither leave nor delete.
    leave = client.delete(f"/api/v1/links/{creator_link}", headers=auth(creator_bearer))
    assert leave.status_code == 409
    assert td.delete_me(client, creator_bearer).status_code == 409
    assert td.link_status(api_engine, creator_link) == "active"

    # Doctors are refused on an account-less profile, even with a link.
    doctor_id = add_user(api_engine, "doctor", status=DOCTOR_VERIFIED)
    add_link(api_engine, child, doctor_id, "doctor")
    assert not td.can_read(api_engine, doctor_id, child, "alerts")
    assert td.recipients(api_engine, child) == {creator_id}

    # With a second guardian the creator may delete their account; the profile
    # and its creator reference stay, and nobody becomes primary.
    second_id, second_bearer = new_parent(api_engine)
    add_link(api_engine, child, second_id, consent=True)
    assert td.delete_me(client, creator_bearer).status_code == 204

    profile = profile_row(api_engine, child)
    assert profile.user_id is None and profile.created_by_id == creator_id
    with Session(api_engine) as db:
        assert db.get(User, creator_id).email == deleted_account_email(creator_id)
    assert td.recipients(api_engine, child) == {second_id}
    assert listed(client, second_bearer)[child]["relationship"]["is_primary"] is False
    assert (
        client.get(f"{CHILDREN}/{child}", headers=auth(second_bearer)).status_code
        == 200
    )
    response = client.patch(
        f"{CHILDREN}/{child}", headers=auth(second_bearer), json={"display_name": "X"}
    )
    assert response.status_code == 403
    assert client.get(CHILDREN, headers=auth(creator_bearer)).status_code == 401


def test_no_invitation_reaches_a_parent_created_child(
    client: TestClient, api_engine
) -> None:
    _, bearer = new_parent(api_engine)
    child = created_child(client, api_engine, bearer)

    # Only patients create invitations, and only for their own profile.
    response = client.post(
        "/api/v1/invites", headers=auth(bearer), json={"for_role": "parent"}
    )
    assert response.status_code == 403
    with Session(api_engine) as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.action == "sharing.invite_created")
            )
            == 0
        )
    assert len(links_of(api_engine, child)) == 1


# --- concurrency -------------------------------------------------------------


def test_child_creation_waits_for_and_respects_a_concurrent_deletion(
    client: TestClient, api_engine
) -> None:
    parent_id, bearer = new_parent(api_engine)
    holder = td.RowLock(
        api_engine, 'SELECT id FROM "user" WHERE id = :id FOR UPDATE', id=parent_id
    )
    result: dict = {}

    def attempt() -> None:
        result["response"] = create_child(client, bearer)

    worker = threading.Thread(target=attempt)
    worker.start()
    try:
        wait_for_lock_waiter(api_engine, "%FOR SHARE%")
        holder.connection.execute(
            text(
                'UPDATE "user" SET deleted_at = now(), password_hash = NULL, '
                "email = :email WHERE id = :id"
            ),
            {"email": deleted_account_email(parent_id), "id": parent_id},
        )
    finally:
        holder.release()
    worker.join(timeout=30)

    assert result["response"].status_code == 401
    assert count(api_engine, PatientProfile) == 0
    assert count(api_engine, CareLink) == 0
    assert td.audit_rows(api_engine) == []


def test_child_creation_gives_up_cleanly_when_a_lock_is_held(
    client: TestClient, api_engine
) -> None:
    parent_id, bearer = new_parent(api_engine)
    holder = td.RowLock(
        api_engine, 'SELECT id FROM "user" WHERE id = :id FOR UPDATE', id=parent_id
    )
    try:
        response = create_child(client, bearer)
    finally:
        holder.release()

    assert response.status_code == 503
    assert count(api_engine, PatientProfile) == 0
    assert count(api_engine, CareLink) == 0
    assert create_child(client, bearer).status_code == 201
