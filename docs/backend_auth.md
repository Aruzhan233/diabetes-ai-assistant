# Backend authentication, roles and doctor verification

## Roles and registration

| Role | How the account is created | Patient profile |
|---|---|---|
| patient | `POST /api/v1/auth/register` (default role) | created with the account |
| parent | `POST /api/v1/auth/register` with `"role": "parent"`, or `/auth/register-with-invitation` | none |
| doctor | `POST /api/v1/auth/register` with `"role": "doctor"`, or `/auth/register-with-invitation` | none |
| admin | operator bootstrap command only (see below) | none |

`role` accepts only `patient`, `parent` or `doctor`; any other value, and any
client-supplied `doctor_verification_status`, is rejected with 422. Only patient
registration accepts a `profile`.

## Doctor verification

`user.doctor_verification_status` is `PENDING_VERIFICATION`, `VERIFIED` or
`REJECTED` for doctors and `NULL` for every other role (enforced by the
`ck_user_doctor_verification_status` constraint). Every new doctor starts as
`PENDING_VERIFICATION`, whatever code path creates it.

- Pending and rejected doctors can log in and use their own account.
- Patient data is reachable only through `require_access` / `_check_access`,
  which re-reads the doctor from the database on every request and refuses any
  doctor who is not `VERIFIED`, **including through an active CareLink**.
  Status changes therefore apply immediately, even to tokens already issued.
- A pending doctor may accept a patient's invite (the link exists but grants no
  data until verification). A rejected doctor cannot accept invites.
- `require_verified_doctor` is available for future doctor-only endpoints.

Allowed transitions: `PENDING_VERIFICATION → VERIFIED | REJECTED`,
`VERIFIED → REJECTED` (withdraw verification), `REJECTED → VERIFIED`
(reverse a decision). Repeating the current state returns 409.

## Admin endpoints (admin role required, checked against the database)

| Method and path | Purpose | AuditLog action |
|---|---|---|
| `GET /api/v1/admin/doctors?status=` | list doctors, optionally by status | `admin.doctors_listed` |
| `POST /api/v1/admin/doctors/{id}/verify` | mark a doctor `VERIFIED` | `admin.doctor_verified` |
| `POST /api/v1/admin/doctors/{id}/reject` | mark a doctor `REJECTED` | `admin.doctor_rejected` |
| `GET /api/v1/admin/audit` | latest audit entries (existing) | — |

Verify and reject accept an optional body `{"reason": "..."}` (max 500
characters) stored in the audit entry together with the previous and new status.
Do not put patient information in the reason.

## Creating the first admin

There is no HTTP route for creating admins. Run the bootstrap command inside
the backend container (interactive password prompt, entered twice):

```powershell
docker compose exec backend python -m app.core.create_admin --email admin@example.org
```

For non-interactive use, set `ADMIN_BOOTSTRAP_PASSWORD` in the environment of
that command instead. The password is never accepted as an argument. Admin
passwords need at least 12 characters. The command refuses to run when an admin
already exists unless `--allow-additional-admin` is passed, and it records
`admin.bootstrap_created` in the audit log.

## How patients are identified (PatientProfile)

A patient is identified by their **PatientProfile id**, not by their user
(account) id. The two differ for every profile created after migration
`b3e8d5f0c1a7`; profiles that existed before it kept `id == user_id`, but no
code relies on that.

- Patient-data routes such as `/patients/{patient_id}/...` (guarded by
  `require_access`) take a **profile id**. A user id in that position is
  rejected with 403. The dependency returns `PatientAccess(profile, link)`;
  `link` is `None` when patients read their own profile.
- `GET /api/v1/users/me/profile` returns the profile `id` and its `user_id`.
- Care links (`GET /api/v1/links`, invite acceptance, `PATCH /api/v1/links/{id}`)
  return `patient_id` and `profile_id`, both the patient's **profile id**.
- Audit rows about a patient (`medical.read`, `sharing.*`) name the profile id
  as `target_id`. `/me/access-history` matches both the profile id and the
  account id, so older rows stay visible.
- Doctor verification is still checked on every patient-data request, before
  any care-link lookup.

Since migration `c5f1a9e2d7b3`, glucose readings, log entries, risk
predictions, reminders, care links and invite codes reference the profile
through a `profile_id` column (foreign key to `patient_profile.id`). The patient
side of a care link is the profile; `care_link.member_id` is still the parent's
or doctor's user id. Account deletion keeps the profile and these rows (see
below).

## Data export format (version 1.1)

`GET /api/v1/users/me/export` returns `"export_version": "1.1"`.

- Rows that belong to a patient (glucose readings, log entries, risk
  predictions, care links) carry both `patient_id` and `profile_id`. **Both
  hold the PatientProfile id.** `patient_id` is kept so clients of version 1.0
  keep working. In 1.0 it held the patient's user id; for profiles that existed
  before migration `b3e8d5f0c1a7` the two values are the same.
- Reminders carry `profile_id` (the PatientProfile id) and keep `user_id` (the
  exporting user's id) for version 1.0 clients.
- `patient_profile.id` is the profile id; `patient_profile.user_id` is the
  owner's account id.

## Account deletion (migration `d9e4b7a2c6f8`)

`DELETE /api/v1/users/me` with the body `{"password": "<current password>"}`.

| Response | When |
| --- | --- |
| 204 | The account was deleted |
| 401 | No valid token, or the account is already deleted |
| 403 | The password is wrong (`Password confirmation failed`) |
| 409 | The caller is the last active admin, or the last guardian of a profile without an account. The guardian case lists the affected `profile_ids`; no medical data is returned |
| 422 | The body is missing or contains other fields |
| 503 | A row lock could not be obtained within 5 seconds; nothing changed, retry |

All of it happens in one transaction; on any error nothing changes.

**What is kept.** The PatientProfile (same id) and every glucose reading, log
entry, risk prediction, reminder, alert and alert delivery. Care-link rows are
kept (revoked links get `status = revoked` and `revoked_at`). Invite rows are
kept (unused ones are expired). Every existing audit row is kept unchanged,
including its `actor_id`.

**What the account row keeps and loses.** The `user` row is never deleted: it
becomes an anonymised placeholder, so audit authorship, care-link history and
alert-delivery history keep a valid reference. The database enforces the
placeholder form with `ck_user_deleted_has_no_credentials`.

| Column | After deletion | Reason |
| --- | --- | --- |
| `email` | `deleted-<id>@deleted.invalid` | Personal data; the original address can register again |
| `password_hash` | NULL | Credential |
| `language` | Reset to `ru` | Personal preference |
| `id` | Kept | Referenced by audit_log, care_link, alert_delivery and patient_profile.created_by_id |
| `role` | Kept | Needed to read audit history; required by `ck_user_role` |
| `doctor_verification_status` | Kept (doctors) | Required for doctors by `ck_user_doctor_verification_status`; records the last admin decision |
| `created_at` | Kept | Technical account lifetime, needed to read audit history |
| `deleted_at` | Set to the deletion time | Marks the placeholder |

The placeholder can never sign in: login refuses it before checking any
password, and every token of the account returns 401 at once, even before it
expires. Device tokens are deleted, so no notification can reach it.

**Care links by role.**

- *Adult patient:* all links are revoked; parents and doctors lose access on
  their next request. The profile has no owner and no guardian until it is
  claimed (Stage 6). The frontend should warn about this before confirming.
- *Minor patient* (under 18, or no date of birth recorded): parent links with
  legal consent stay active and the profile becomes **guardian-managed**. Those
  parents keep data access (according to their visibility) and alerts. Parent
  links without consent and all doctor links are revoked. With no consented
  parent, it is handled like an adult.
- *Parent or doctor:* only links where they are the member are revoked.

**Guardians and profiles without an account.** A guardian is an active parent
link with legal consent whose account is not deleted. A profile without an
account can be read only by its guardians: doctors are refused, and invitations
to such a profile are refused. The last guardian of such a profile cannot
delete their account or revoke their link (`DELETE /api/v1/links/{id}` returns
409). A parent whose child has their own account may leave: the child keeps
their account and alerts, and can invite another parent (the existing patient
invitation, `POST /api/v1/invites`).

**Concurrency.** Operations that could change who guards a profile lock its
`patient_profile` row (`SELECT ... FOR UPDATE`, in id order) before reading its
links. This covers account deletion, link revocation, invitation creation,
invitation acceptance and registration through an invitation. The lock order
is always: account rows, then profile rows, then invite and link rows. Two
parents leaving at once are therefore serialised: the second one sees the
first one's change and receives 409. Changing a link's visibility does not
change guardianship and needs no lock.

**Alert recipients.** `alert_recipients(db, profile)` in
`app/services/alert_routing.py` returns the profile's owner (if the account is
active) and parents with an active link that meets the consent rule. Doctors
are not real-time recipients (FR-12). No alert dispatcher exists yet; when one
is built, it must take recipients only from this function, at send time. The
device-token registration endpoint, once built, must require an active account
(the standard `get_current_user` dependency already does).

**Database safety net.** Foreign keys to `user` (profile owner and creator,
audit actor, care-link member, alert recipient) and to `patient_profile` (the
six profile-owned tables) are `ON DELETE RESTRICT`. A manual hard delete of an
account or profile with history fails instead of removing data. The
append-only trigger on `audit_log` is unchanged. Downgrading the migration is
refused while any deleted account exists.
