"""Stage 6: patient account claiming.

A child registers their own patient account with a one-time claim code issued
by a parent and becomes the owner of the existing, parent-created profile.
Covers the claim itself (profile id, history and audit preserved, no second
profile), the code lifecycle, who may issue, the age rule, ownership and
isolation, the minor last-guardian rule (D8), parent access after a claim,
account deletion, audit, export 1.2, access history and concurrency.
"""

import hashlib
import json
import random
import time as clock
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
import test_account_deletion as td
import test_child_profiles as tc
from app.core.config import settings
from app.models.care_link import CareLink
from app.models.patient_profile import PatientProfile
from app.models.profile_claim_code import ProfileClaimCode
from app.models.user import User
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

api_engine = td.api_engine
client = td.client
configured_jwt_secret = td.configured_jwt_secret
audit_trigger = td.audit_trigger

auth = td.auth
add_user = td.add_user
add_link = td.add_link
token = td.token
years_ago = tc.years_ago
new_parent = tc.new_parent
profile_row = tc.profile_row
count = tc.count
new_audit = tc.new_audit
set_link = tc.set_link
link_id_of = tc.link_id_of
listed = tc.listed
CHILDREN = tc.CHILDREN
CLAIM = "/api/v1/auth/register-with-claim"
INVALID = {"detail": "Claim code is invalid or unavailable"}
CLAIM_DOB = years_ago(12)


# --- helpers -----------------------------------------------------------------


def child_of(client: TestClient, engine, bearer: str, dob=CLAIM_DOB, **fields) -> UUID:
    iso = dob.isoformat() if dob is not None else None
    return tc.created_child(client, engine, bearer, date_of_birth=iso, **fields)


def issue(client: TestClient, bearer: str, profile_id: UUID):
    return client.post(f"{CHILDREN}/{profile_id}/claim-code", headers=auth(bearer))


def issued_code(client: TestClient, bearer: str, profile_id: UUID) -> str:
    response = issue(client, bearer, profile_id)
    assert response.status_code == 201, response.text
    return response.json()["code"]


def claim(client: TestClient, code: str, email: str | None = None, **extra):
    body = {
        "email": email or f"claimant-{uuid4().hex[:10]}@example.com",
        "password": td.PASSWORD,
        "code": code,
        "language": "kk",
    }
    body.update(extra)
    return client.post(CLAIM, json=body)


def claimed(client: TestClient, code: str) -> tuple[UUID, str]:
    response = claim(client, code)
    assert response.status_code == 201, response.text
    body = response.json()
    return UUID(body["user"]["id"]), body["access_token"]


def codes(engine, profile_id: UUID) -> list[ProfileClaimCode]:
    with Session(engine) as db:
        return list(
            db.scalars(
                select(ProfileClaimCode)
                .where(ProfileClaimCode.profile_id == profile_id)
                .order_by(ProfileClaimCode.created_at)
            ).all()
        )


def set_profile(engine, profile_id: UUID, **values) -> None:
    with Session(engine) as db:
        profile = db.get(PatientProfile, profile_id)
        for key, value in values.items():
            setattr(profile, key, value)
        db.commit()


def guardian_managed_profile(engine, *guardians: tuple[UUID, str]) -> UUID:
    """A profile left by a minor's account deletion, with consented guardians."""
    minor_id, profile_id = td.add_patient(engine, CLAIM_DOB)
    for member_id, visibility in guardians:
        add_link(engine, profile_id, member_id, consent=True, visibility=visibility)
    with Session(engine) as db:
        db.get(PatientProfile, profile_id).user_id = None
        db.commit()
    assert minor_id is not None
    return profile_id


def run_concurrently(calls, holder: td.RowLock, engine, timeout: float = 15.0) -> list:
    """Start all calls, prove they all wait for a lock, then release ``holder``."""
    calls = list(calls)
    random.shuffle(calls)
    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        futures = [pool.submit(call) for call in calls]
        try:
            deadline = clock.monotonic() + timeout
            with engine.connect() as connection:
                while True:
                    waiting = connection.execute(
                        text(
                            "SELECT count(*) FROM pg_stat_activity "
                            "WHERE datname = current_database() "
                            "AND pid <> pg_backend_pid() AND wait_event_type = 'Lock'"
                        )
                    ).scalar_one()
                    connection.rollback()
                    if waiting >= len(calls):
                        break
                    if clock.monotonic() > deadline:
                        pytest.fail(f"expected {len(calls)} sessions waiting")
                    clock.sleep(0.05)
            assert not any(future.done() for future in futures)
        finally:
            holder.release()
        return [future.result(timeout=30) for future in futures]


# --- successful claim --------------------------------------------------------


def test_claim_attaches_the_existing_profile_and_keeps_its_history(
    client: TestClient, api_engine
) -> None:
    parent_id, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    td.add_history(api_engine, child, parent_id)
    assert client.get(f"{CHILDREN}/{child}", headers=auth(bearer)).status_code == 200
    code = issued_code(client, bearer, child)
    medical_before = td.snapshot(api_engine, td.MEDICAL_TABLES)
    audit_before = td.audit_rows(api_engine)
    links_before = td.snapshot(api_engine, ["care_link"])
    profiles_before = count(api_engine, PatientProfile)
    users_before = count(api_engine, User)

    response = claim(client, code, email="  Child.Claim@Example.com ")

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["token_type"] == "bearer" and body["access_token"]
    assert body["user"]["role"] == "patient"
    assert body["user"]["email"] == "child.claim@example.com"
    assert body["user"]["language"] == "kk"
    user_id = UUID(body["user"]["id"])

    profile = profile_row(api_engine, child)
    assert profile.id == child
    assert profile.user_id == user_id
    assert profile.created_by_id == parent_id
    assert profile.display_name == "Aliya"
    assert count(api_engine, PatientProfile) == profiles_before
    assert count(api_engine, User) == users_before + 1
    assert td.snapshot(api_engine, td.MEDICAL_TABLES) == medical_before
    assert td.snapshot(api_engine, ["care_link"]) == links_before
    after = td.audit_rows(api_engine)
    assert all(row in after for row in audit_before)
    (row,) = new_audit(api_engine, audit_before)
    assert row["action"] == "profile.claimed"
    assert row["actor_id"] == str(user_id)
    assert row["target_id"] == str(child)
    (stored,) = codes(api_engine, child)
    assert row["details"] == {
        "issued_by": str(parent_id),
        "claim_code_id": str(stored.id),
    }
    assert stored.used_by_id == user_id and stored.used_at is not None

    own = client.get("/api/v1/users/me/profile", headers=auth(body["access_token"]))
    assert own.status_code == 200 and own.json()["id"] == str(child)

    entry = listed(client, bearer)[child]
    assert entry["has_own_account"] is True
    assert entry["relationship"]["is_primary"] is False
    assert entry["relationship"]["access"] == "full"
    edit = client.patch(
        f"{CHILDREN}/{child}", headers=auth(bearer), json={"display_name": "X"}
    )
    assert edit.status_code == 403
    assert td.recipients(api_engine, child) == {user_id, parent_id}


def test_the_code_is_stored_only_as_a_hash_and_shown_once(
    client: TestClient, api_engine
) -> None:
    _, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    audit_before = td.audit_rows(api_engine)

    response = issue(client, bearer, child)

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"code", "expires_at"}
    code = body["code"]
    assert len(code) >= 43  # 32 random bytes, URL-safe base64
    expires = datetime.fromisoformat(body["expires_at"])
    assert (
        timedelta(hours=23, minutes=59)
        < expires - datetime.now(UTC)
        <= timedelta(hours=24)
    )
    (stored,) = codes(api_engine, child)
    digest = hashlib.sha256(code.encode()).hexdigest()
    assert stored.code_hash == digest
    raw_rows = json.dumps(td.snapshot(api_engine, ["profile_claim_code"]))
    assert code not in raw_rows
    later = [
        client.get(f"{CHILDREN}/{child}", headers=auth(bearer)).text,
        client.get(CHILDREN, headers=auth(bearer)).text,
        json.dumps(new_audit(api_engine, audit_before)),
    ]
    assert not any(code in text_ or digest in text_ for text_ in later)


def test_ttl_comes_from_settings(
    client: TestClient, api_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "CLAIM_CODE_TTL_HOURS", 2)
    _, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    expires = datetime.fromisoformat(issue(client, bearer, child).json()["expires_at"])
    assert (
        timedelta(hours=1, minutes=59)
        < expires - datetime.now(UTC)
        <= timedelta(hours=2)
    )


# --- code lifecycle ----------------------------------------------------------


@pytest.mark.parametrize("kind", ["unknown", "expired", "used", "revoked", "replaced"])
def test_unusable_codes_fail_identically(
    client: TestClient, api_engine, kind: str
) -> None:
    _, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    code = issued_code(client, bearer, child)
    if kind == "unknown":
        code = code[:-4] + "AAAA" if not code.endswith("AAAA") else code[:-4] + "BBBB"
    elif kind == "expired":
        with Session(api_engine) as db:
            db.execute(
                text("UPDATE profile_claim_code SET expires_at = now() - interval '1s'")
            )
            db.commit()
    elif kind == "used":
        claimed(client, code)
    elif kind == "revoked":
        delete = client.delete(f"{CHILDREN}/{child}/claim-code", headers=auth(bearer))
        assert delete.status_code == 204
    elif kind == "replaced":
        issued_code(client, bearer, child)
    users_before = count(api_engine, User)
    owner_before = profile_row(api_engine, child).user_id

    response = claim(client, code)

    assert response.status_code == 403
    assert response.json() == INVALID
    assert count(api_engine, User) == users_before
    assert profile_row(api_engine, child).user_id == owner_before


def test_failed_requests_do_not_consume_a_valid_code(
    client: TestClient, api_engine
) -> None:
    _, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    code = issued_code(client, bearer, child)
    taken = add_user(api_engine, "parent")
    with Session(api_engine) as db:
        taken_email = db.get(User, taken).email
    users_before = count(api_engine, User)

    assert claim(client, code, email=taken_email).status_code == 409
    for extra in (
        {"profile_id": str(child)},
        {"user_id": str(uuid4())},
        {"role": "patient"},
        {"created_by_id": str(uuid4())},
        {"password": "short"},
    ):
        assert claim(client, code, **extra).status_code == 422
    assert count(api_engine, User) == users_before
    (stored,) = codes(api_engine, child)
    assert stored.used_at is None and stored.revoked_at is None
    assert profile_row(api_engine, child).user_id is None

    claimed(client, code)


def test_a_new_code_replaces_the_active_one(client: TestClient, api_engine) -> None:
    parent_id, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    first = issued_code(client, bearer, child)
    before = td.audit_rows(api_engine)

    second = issued_code(client, bearer, child)

    assert first != second
    old, new = codes(api_engine, child)
    assert old.revoked_at is not None and new.revoked_at is None
    actions = {row["action"]: row for row in new_audit(api_engine, before)}
    assert set(actions) == {"profile.claim_code_revoked", "profile.claim_code_issued"}
    assert actions["profile.claim_code_revoked"]["details"] == {
        "claim_code_id": str(old.id),
        "reason": "replaced",
    }
    assert actions["profile.claim_code_issued"]["details"]["claim_code_id"] == str(
        new.id
    )
    assert all(row["actor_id"] == str(parent_id) for row in actions.values())
    assert claim(client, first).json() == INVALID
    claimed(client, second)


def test_revoking_is_idempotent_and_audited(client: TestClient, api_engine) -> None:
    _, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    code = issued_code(client, bearer, child)
    before = td.audit_rows(api_engine)

    for _ in range(2):
        response = client.delete(f"{CHILDREN}/{child}/claim-code", headers=auth(bearer))
        assert response.status_code == 204

    assert [row["action"] for row in new_audit(api_engine, before)] == [
        "profile.claim_code_revoked"
    ]
    assert claim(client, code).json() == INVALID
    no_code = child_of(client, api_engine, bearer)
    response = client.delete(f"{CHILDREN}/{no_code}/claim-code", headers=auth(bearer))
    assert response.status_code == 204


def test_the_database_allows_one_active_code_per_profile(api_engine) -> None:
    parent = add_user(api_engine, "parent")
    child = td.add_ownerless_child(api_engine, parent)
    later = datetime.now(UTC) + timedelta(hours=1)
    with Session(api_engine) as db:
        db.add(
            ProfileClaimCode(
                profile_id=child,
                code_hash="a" * 64,
                issued_by_id=parent,
                expires_at=later,
            )
        )
        db.commit()
        db.add(
            ProfileClaimCode(
                profile_id=child,
                code_hash="b" * 64,
                issued_by_id=parent,
                expires_at=later,
            )
        )
        with pytest.raises(Exception, match="uq_profile_claim_code_one_active"):
            db.commit()
        db.rollback()
        row = db.scalar(select(ProfileClaimCode))
        row.used_at = datetime.now(UTC)
        with pytest.raises(Exception, match="ck_profile_claim_code_used_pair"):
            db.commit()
        db.rollback()
        row = db.scalar(select(ProfileClaimCode))
        row.used_at, row.used_by_id, row.revoked_at = later, parent, later
        with pytest.raises(
            Exception, match="ck_profile_claim_code_not_used_and_revoked"
        ):
            db.commit()


# --- who may issue -----------------------------------------------------------


def test_a_non_primary_parent_cannot_issue_or_revoke(
    client: TestClient, api_engine
) -> None:
    _, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    code = issued_code(client, bearer, child)
    second_id, second_bearer = new_parent(api_engine)
    add_link(api_engine, child, second_id, consent=True, visibility="full")

    assert issue(client, second_bearer, child).status_code == 403
    response = client.delete(
        f"{CHILDREN}/{child}/claim-code", headers=auth(second_bearer)
    )
    assert response.status_code == 403
    assert codes(api_engine, child)[0].revoked_at is None
    claimed(client, code)


@pytest.mark.parametrize("role", ["patient", "doctor", "admin"])
def test_only_parents_reach_the_claim_code_endpoints(
    client: TestClient, api_engine, role: str
) -> None:
    _, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    if role == "patient":
        actor, _ = td.add_patient(api_engine, td.ADULT_DOB)
    else:
        actor = add_user(api_engine, role)
    if role == "doctor":
        add_link(api_engine, child, actor, "doctor")
    headers = auth(token(api_engine, actor))

    assert issue(client, token(api_engine, actor), child).status_code == 403
    response = client.delete(f"{CHILDREN}/{child}/claim-code", headers=headers)
    assert response.status_code == 403
    assert codes(api_engine, child) == []


def test_guardians_of_a_guardian_managed_profile_may_issue(
    client: TestClient, api_engine
) -> None:
    full_id, full_bearer = new_parent(api_engine)
    other_id, other_bearer = new_parent(api_engine)
    watcher_id, watcher_bearer = new_parent(api_engine)
    profile = guardian_managed_profile(
        api_engine, (full_id, "full"), (other_id, "full"), (watcher_id, "alerts_only")
    )

    assert issue(client, watcher_bearer, profile).status_code == 403
    first = issued_code(client, full_bearer, profile)
    second = issued_code(client, other_bearer, profile)  # replaces the first
    assert claim(client, first).json() == INVALID
    user_id, _ = claimed(client, second)
    assert profile_row(api_engine, profile).user_id == user_id


def test_profiles_with_an_owner_or_without_a_guardian_take_no_codes(
    client: TestClient, api_engine
) -> None:
    parent_id, bearer = new_parent(api_engine)
    _, teen = td.add_patient(api_engine, CLAIM_DOB)
    add_link(api_engine, teen, parent_id, consent=True)
    assert issue(client, bearer, teen).status_code == 403
    assert issue(client, bearer, uuid4()).status_code == 403
    assert issue(client, bearer, parent_id).status_code == 403

    # An adult's detached profile: every link was revoked, nobody may issue.
    adult_id, adult_profile = td.add_patient(api_engine, td.ADULT_DOB)
    add_link(api_engine, adult_profile, parent_id, consent=True)
    assert td.delete_me(client, token(api_engine, adult_id)).status_code == 204
    assert issue(client, bearer, adult_profile).status_code == 403


@pytest.mark.parametrize(
    "change",
    [
        {"status": "revoked"},
        {"legal_representative_consent": False},
        {"visibility": "alerts_only"},
    ],
)
def test_an_issuer_who_loses_their_link_invalidates_the_code(
    client: TestClient, api_engine, change: dict
) -> None:
    parent_id, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    code = issued_code(client, bearer, child)
    set_link(api_engine, link_id_of(api_engine, child, parent_id), **change)

    assert claim(client, code).json() == INVALID
    assert issue(client, bearer, child).status_code == 403
    assert profile_row(api_engine, child).user_id is None
    assert codes(api_engine, child)[0].used_at is None


def test_a_deleted_issuer_invalidates_the_code(client: TestClient, api_engine) -> None:
    creator_id, creator_bearer = new_parent(api_engine)
    child = child_of(client, api_engine, creator_bearer)
    code = issued_code(client, creator_bearer, child)
    second_id, second_bearer = new_parent(api_engine)
    add_link(api_engine, child, second_id, consent=True)

    assert td.delete_me(client, creator_bearer).status_code == 204

    assert claim(client, code).json() == INVALID
    # The remaining guardian now manages a profile without a primary parent.
    user_id, _ = claimed(client, issued_code(client, second_bearer, child))
    assert profile_row(api_engine, child).user_id == user_id
    assert profile_row(api_engine, child).created_by_id == creator_id


# --- age ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("dob", "status"),
    [
        (None, 409),
        (years_ago(11, extra_days=1), 409),
        (years_ago(5), 409),
        (years_ago(11), 201),
        (years_ago(17), 201),
    ],
)
def test_issuing_requires_a_birth_date_and_the_minimum_age(
    client: TestClient, api_engine, dob, status: int
) -> None:
    _, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer, dob=dob)
    response = issue(client, bearer, child)
    assert response.status_code == status, response.text
    assert len(codes(api_engine, child)) == (1 if status == 201 else 0)


def test_no_maximum_age_applies(client: TestClient, api_engine) -> None:
    _, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    set_profile(api_engine, child, date_of_birth=years_ago(30))  # grew up since
    user_id, _ = claimed(client, issued_code(client, bearer, child))
    assert profile_row(api_engine, child).user_id == user_id


def test_minimum_age_comes_from_settings(
    client: TestClient, api_engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)  # 12 years old
    code = issued_code(client, bearer, child)
    monkeypatch.setattr(settings, "CLAIM_MIN_AGE", 14)
    assert issue(client, bearer, child).status_code == 409
    assert claim(client, code).json() == INVALID


def test_age_is_checked_again_at_redemption(client: TestClient, api_engine) -> None:
    _, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    code = issued_code(client, bearer, child)
    patched = client.patch(
        f"{CHILDREN}/{child}",
        headers=auth(bearer),
        json={"date_of_birth": years_ago(9).isoformat()},
    )
    assert patched.status_code == 200

    assert claim(client, code).json() == INVALID
    set_profile(api_engine, child, date_of_birth=None)
    assert claim(client, code).json() == INVALID
    set_profile(api_engine, child, date_of_birth=CLAIM_DOB)
    claimed(client, code)


# --- ownership and isolation -------------------------------------------------


def test_a_code_claims_only_its_own_profile(client: TestClient, api_engine) -> None:
    _, first_bearer = new_parent(api_engine)
    _, second_bearer = new_parent(api_engine)
    first_child = child_of(client, api_engine, first_bearer)
    second_child = child_of(client, api_engine, second_bearer)
    code = issued_code(client, first_bearer, first_child)

    response = claim(client, code, profile_id=str(second_child))
    assert response.status_code == 422
    user_id, _ = claimed(client, code)

    assert profile_row(api_engine, first_child).user_id == user_id
    assert profile_row(api_engine, second_child).user_id is None


def test_an_owned_profile_cannot_be_claimed_again(
    client: TestClient, api_engine
) -> None:
    _, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    code = issued_code(client, bearer, child)
    owner, _ = claimed(client, code)

    assert claim(client, code).json() == INVALID
    assert issue(client, bearer, child).status_code == 403
    assert profile_row(api_engine, child).user_id == owner

    # A profile that gained an owner some other way rejects its active code.
    other = child_of(client, api_engine, bearer)
    other_code = issued_code(client, bearer, other)
    intruder, _ = td.add_patient(api_engine, td.ADULT_DOB)
    with Session(api_engine) as db:
        db.execute(
            text("UPDATE patient_profile SET user_id = NULL WHERE user_id = :u"),
            {"u": intruder},
        )
        db.get(PatientProfile, other).user_id = intruder
        db.commit()
    assert claim(client, other_code).json() == INVALID


def test_normal_registration_still_creates_a_new_profile(
    client: TestClient, api_engine
) -> None:
    _, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    issued_code(client, bearer, child)
    profiles_before = count(api_engine, PatientProfile)

    response = client.post(
        "/api/v1/auth/register",
        json={
            "email": "independent@example.com",
            "password": td.PASSWORD,
            "profile": {"date_of_birth": CLAIM_DOB.isoformat()},
        },
    )

    assert response.status_code == 201
    assert count(api_engine, PatientProfile) == profiles_before + 1
    assert profile_row(api_engine, child).user_id is None


# --- D8: a minor keeps their last guardian ------------------------------------


def test_a_claimed_minor_cannot_revoke_their_last_guardian(
    client: TestClient, api_engine
) -> None:
    parent_id, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    _, patient_token = claimed(client, issued_code(client, bearer, child))
    link = link_id_of(api_engine, child, parent_id)
    headers = auth(patient_token)

    response = client.delete(f"/api/v1/links/{link}", headers=headers)
    assert response.status_code == 409
    assert td.link_status(api_engine, link) == "active"

    switched = client.patch(
        f"/api/v1/links/{link}", headers=headers, json={"visibility": "alerts_only"}
    )
    assert switched.status_code == 200
    assert td.can_read(api_engine, parent_id, child, "alerts")
    assert not td.can_read(api_engine, parent_id, child, "glucose")
    assert parent_id in td.recipients(api_engine, child)

    second_id = add_user(api_engine, "parent")
    second = add_link(api_engine, child, second_id, consent=True)
    assert client.delete(f"/api/v1/links/{link}", headers=headers).status_code == 204
    assert client.delete(f"/api/v1/links/{second}", headers=headers).status_code == 409
    assert td.link_status(api_engine, second) == "active"


def test_an_unconsented_parent_link_does_not_count_as_a_guardian(
    client: TestClient, api_engine
) -> None:
    patient_id, profile_id = td.add_patient(api_engine, td.MINOR_DOB)
    guardian = add_link(
        api_engine, profile_id, add_user(api_engine, "parent"), consent=True
    )
    other = add_link(api_engine, profile_id, add_user(api_engine, "parent"))
    headers = auth(token(api_engine, patient_id))

    # Revoking a non-guardian link is allowed; the last guardian stays.
    assert client.delete(f"/api/v1/links/{other}", headers=headers).status_code == 204
    assert (
        client.delete(f"/api/v1/links/{guardian}", headers=headers).status_code == 409
    )


def test_a_registered_minor_may_switch_their_last_guardian_to_alerts_only(
    client: TestClient, api_engine
) -> None:
    patient_id, profile_id = td.add_patient(api_engine, td.MINOR_DOB)
    parent = add_user(api_engine, "parent")
    link = add_link(api_engine, profile_id, parent, consent=True)
    headers = auth(token(api_engine, patient_id))

    response = client.patch(
        f"/api/v1/links/{link}", headers=headers, json={"visibility": "alerts_only"}
    )
    assert response.status_code == 200
    assert client.delete(f"/api/v1/links/{link}", headers=headers).status_code == 409


def test_an_adult_claimant_and_a_leaving_guardian_are_not_blocked(
    client: TestClient, api_engine
) -> None:
    parent_id, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    _, patient_token = claimed(client, issued_code(client, bearer, child))
    link = link_id_of(api_engine, child, parent_id)

    # The guardian may still leave a claimed minor, as they may delete their
    # account (Stage 4); D8 limits only the minor's own action.
    assert (
        client.delete(f"/api/v1/links/{link}", headers=auth(bearer)).status_code == 204
    )

    adult_parent, adult_bearer = new_parent(api_engine)
    grown = child_of(client, api_engine, adult_bearer)
    adult_code = issued_code(client, adult_bearer, grown)
    set_profile(api_engine, grown, date_of_birth=years_ago(19))
    _, adult_token = claimed(client, adult_code)
    adult_link = link_id_of(api_engine, grown, adult_parent)
    response = client.delete(f"/api/v1/links/{adult_link}", headers=auth(adult_token))
    assert response.status_code == 204
    assert patient_token


# --- parent access after a claim ---------------------------------------------


def test_parent_access_rules_are_unchanged_after_a_claim(
    client: TestClient, api_engine
) -> None:
    parent_id, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    watcher_id, watcher_bearer = new_parent(api_engine)
    add_link(api_engine, child, watcher_id, consent=True, visibility="alerts_only")
    unconsented_id, unconsented_bearer = new_parent(api_engine)
    add_link(api_engine, child, unconsented_id, visibility="full")
    patient_id, patient_token = claimed(client, issued_code(client, bearer, child))

    assert client.get(f"{CHILDREN}/{child}", headers=auth(bearer)).status_code == 200
    assert (
        client.get(f"{CHILDREN}/{child}", headers=auth(watcher_bearer)).status_code
        == 403
    )
    assert td.can_read(api_engine, watcher_id, child, "alerts")
    response = client.get(f"{CHILDREN}/{child}", headers=auth(unconsented_bearer))
    assert response.status_code == 403
    assert td.recipients(api_engine, child) == {patient_id, parent_id, watcher_id}

    # The patient now invites a doctor through the existing invitation flow.
    invite = client.post(
        "/api/v1/invites", headers=auth(patient_token), json={"for_role": "doctor"}
    )
    assert invite.status_code == 201
    doctor = add_user(api_engine, "doctor")
    accepted = client.post(
        "/api/v1/invites/accept",
        headers=auth(token(api_engine, doctor)),
        json={"code": invite.json()["code"]},
    )
    assert accepted.status_code == 201
    assert td.can_read(api_engine, doctor, child, "glucose")
    assert doctor not in td.recipients(api_engine, child)


# --- account deletion after a claim ------------------------------------------


def test_claimed_minor_deletion_returns_the_profile_to_its_guardians(
    client: TestClient, api_engine
) -> None:
    parent_id, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    patient_id, patient_token = claimed(client, issued_code(client, bearer, child))

    assert td.delete_me(client, patient_token).status_code == 204

    profile = profile_row(api_engine, child)
    assert profile.user_id is None and profile.created_by_id == parent_id
    assert td.link_status(api_engine, link_id_of(api_engine, child, parent_id)) == (
        "active"
    )
    assert td.recipients(api_engine, child) == {parent_id}
    # The creator's consented link makes them primary again (Stage 5 rule).
    assert listed(client, bearer)[child]["relationship"]["is_primary"] is True
    assert patient_id != parent_id


def test_claimed_adult_deletion_revokes_every_link(
    client: TestClient, api_engine
) -> None:
    parent_id, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    code = issued_code(client, bearer, child)
    set_profile(api_engine, child, date_of_birth=years_ago(20))
    _, patient_token = claimed(client, code)

    assert td.delete_me(client, patient_token).status_code == 204

    assert td.link_status(api_engine, link_id_of(api_engine, child, parent_id)) == (
        "revoked"
    )
    assert td.recipients(api_engine, child) == set()
    assert issue(client, bearer, child).status_code == 403


# --- export and access history -----------------------------------------------


def test_export_1_2_includes_the_display_name_and_no_claim_codes(
    client: TestClient, api_engine
) -> None:
    _, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    code = issued_code(client, bearer, child)
    _, patient_token = claimed(client, code)

    response = client.get("/api/v1/users/me/export", headers=auth(patient_token))

    assert response.status_code == 200
    exported = response.json()
    assert exported["export_version"] == "1.2"
    assert exported["patient_profile"]["id"] == str(child)
    assert exported["patient_profile"]["display_name"] == "Aliya"
    raw = response.text
    digest = hashlib.sha256(code.encode()).hexdigest()
    assert code not in raw and digest not in raw and "claim_code" not in raw


def test_access_history_shows_earlier_parent_reads_unchanged(
    client: TestClient, api_engine
) -> None:
    parent_id, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    assert client.get(f"{CHILDREN}/{child}", headers=auth(bearer)).status_code == 200
    earlier = [
        row
        for row in td.audit_rows(api_engine)
        if row["action"] == "medical.read" and row["actor_id"] == str(parent_id)
    ]
    assert len(earlier) == 1
    _, patient_token = claimed(client, issued_code(client, bearer, child))

    history = client.get("/api/v1/me/access-history", headers=auth(patient_token))

    assert history.status_code == 200
    ids = {entry["id"] for entry in history.json()}
    assert earlier[0]["id"] in ids
    assert earlier[0] in td.audit_rows(api_engine)


# --- concurrency -------------------------------------------------------------


def test_two_simultaneous_claims_attach_exactly_one_account(
    client: TestClient, api_engine
) -> None:
    _, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    code = issued_code(client, bearer, child)
    users_before = count(api_engine, User)

    holder = td.lock_profile_rows(api_engine, child)
    results = run_concurrently(
        [lambda: claim(client, code), lambda: claim(client, code)], holder, api_engine
    )

    assert sorted(response.status_code for response in results) == [201, 403]
    assert count(api_engine, User) == users_before + 1
    winner = next(r for r in results if r.status_code == 201).json()["user"]["id"]
    assert str(profile_row(api_engine, child).user_id) == winner


def test_a_claim_racing_the_issuers_deletion_stays_consistent(
    client: TestClient, api_engine
) -> None:
    creator_id, creator_bearer = new_parent(api_engine)
    child = child_of(client, api_engine, creator_bearer)
    code = issued_code(client, creator_bearer, child)
    add_link(api_engine, child, add_user(api_engine, "parent"), consent=True)
    users_before = count(api_engine, User)

    holder = td.lock_profile_rows(api_engine, child)
    results = dict(
        run_concurrently(
            [
                lambda: ("claim", claim(client, code).status_code),
                lambda: ("delete", td.delete_me(client, creator_bearer).status_code),
            ],
            holder,
            api_engine,
        )
    )

    assert results["delete"] == 204
    owner = profile_row(api_engine, child).user_id
    if results["claim"] == 201:
        assert owner is not None and count(api_engine, User) == users_before + 1
    else:
        assert results["claim"] == 403
        assert owner is None and count(api_engine, User) == users_before
    with Session(api_engine) as db:
        assert db.get(User, creator_id).deleted_at is not None


def test_a_claim_racing_the_issuers_link_revocation_stays_consistent(
    client: TestClient, api_engine
) -> None:
    creator_id, creator_bearer = new_parent(api_engine)
    child = child_of(client, api_engine, creator_bearer)
    code = issued_code(client, creator_bearer, child)
    add_link(api_engine, child, add_user(api_engine, "parent"), consent=True)
    creator_link = link_id_of(api_engine, child, creator_id)
    users_before = count(api_engine, User)

    holder = td.lock_profile_rows(api_engine, child)
    results = dict(
        run_concurrently(
            [
                lambda: ("claim", claim(client, code).status_code),
                lambda: (
                    "revoke",
                    client.delete(
                        f"/api/v1/links/{creator_link}", headers=auth(creator_bearer)
                    ).status_code,
                ),
            ],
            holder,
            api_engine,
        )
    )

    assert results["revoke"] == 204
    assert td.link_status(api_engine, creator_link) == "revoked"
    owner = profile_row(api_engine, child).user_id
    assert (results["claim"] == 201) == (owner is not None)
    assert results["claim"] in {201, 403}
    assert count(api_engine, User) == users_before + (1 if owner else 0)


def test_a_held_lock_returns_503_and_changes_nothing(
    client: TestClient, api_engine
) -> None:
    _, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    code = issued_code(client, bearer, child)
    users_before = count(api_engine, User)
    audit_before = td.audit_rows(api_engine)

    holder = td.lock_profile_rows(api_engine, child)
    try:
        response = claim(client, code)
        issue_response = issue(client, bearer, child)
    finally:
        holder.release()

    assert response.status_code == 503
    assert issue_response.status_code == 503
    assert count(api_engine, User) == users_before
    assert td.audit_rows(api_engine) == audit_before
    (stored,) = codes(api_engine, child)
    assert stored.used_at is None and stored.revoked_at is None
    claimed(client, code)


def test_care_link_rows_are_never_created_by_a_claim(
    client: TestClient, api_engine
) -> None:
    _, bearer = new_parent(api_engine)
    child = child_of(client, api_engine, bearer)
    with Session(api_engine) as db:
        links_before = db.scalars(select(CareLink.id)).all()
    claimed(client, issued_code(client, bearer, child))
    with Session(api_engine) as db:
        assert db.scalars(select(CareLink.id)).all() == links_before
