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
- Audit rows about a patient (`medical.read`, `health.*`, `sharing.*`) name the
  profile id as `target_id`. `/me/access-history` matches both the profile id and the
  account id, so older rows stay visible.
- Doctor verification is still checked on every patient-data request, before
  any care-link lookup.

Since migration `c5f1a9e2d7b3`, glucose readings, log entries, risk
predictions, reminders, care links and invite codes reference the profile
through a `profile_id` column (foreign key to `patient_profile.id`). The patient
side of a care link is the profile; `care_link.member_id` is still the parent's
or doctor's user id. Account deletion keeps the profile and these rows (see
below).

## Health data API (DIP-25, migrations `a4c7e9b2d1f5` and `b6d2f8a1c9e4`)

Glucose readings and log entries belong to a **PatientProfile**
(`profile_id`), never to a login account. They stay attached to the profile
when its account is claimed, detached or deleted. All paths take a profile id
as `{patient_id}`.

**Six categories.** Glucose readings (table `glucose_reading`) and five log
entry kinds in table `log_entry`: `meal`, `insulin`, `activity`, `symptom`,
`medication`.

**Endpoints** (all under `/api/v1`):

| Method | Path | Access | Result |
| --- | --- | --- | --- |
| POST | `/patients/{patient_id}/readings` | Write | 201 new reading; 200 for an identical resend (see idempotency) |
| GET | `/patients/{patient_id}/readings` | Read | Active readings. Filters `measured_from`, `measured_to` (inclusive, timezone required), `limit` 1–200 (default 100), `offset` |
| GET | `/patients/{patient_id}/readings/{reading_id}` | Read | One active reading, or 404 `reading_not_found` |
| PATCH | `/patients/{patient_id}/readings/{reading_id}` | Write | Change `value` with `unit`, `tag`, `context` or `measured_at` (`tag` and `context` can be cleared with null) |
| DELETE | `/patients/{patient_id}/readings/{reading_id}` | Write | Soft delete, 204 |
| POST | `/patients/{patient_id}/log-entries` | Write | 201. The body schema is chosen by `kind` |
| GET | `/patients/{patient_id}/log-entries` | Read | Active entries. Filters `kind`, `at_from`, `at_to` (inclusive, timezone required), `limit` 1–200 (default 100), `offset` |
| GET | `/patients/{patient_id}/log-entries/{entry_id}` | Read | One active entry, or 404 `log_entry_not_found` |
| PATCH | `/patients/{patient_id}/log-entries/{entry_id}` | Write | Change `at` and individual `details` fields; `kind` never changes |
| DELETE | `/patients/{patient_id}/log-entries/{entry_id}` | Write | Soft delete, 204 |

Lists are sorted newest first (`measured_at` or `at` descending, then id
descending, so the order is stable). A filter start after its end returns 422
`invalid_range`; a filter without a timezone returns 422 `timezone_required`.

**Read access** (`require_access("glucose")` and `require_access("logs")`):

- the patient who owns the profile;
- a parent with an active link and `full` visibility; legal-representative
  consent is required when the profile has no account or its owner is a minor
  (under 18, or no date of birth recorded). `alerts_only` parents are refused;
- a **verified** doctor with an active link (never for a profile without an
  account). Pending or rejected doctors are refused;
- nobody else: admins, revoked links, deleted accounts, strangers (403).

Every successful read by someone other than the owner writes a `medical.read`
audit row (resource `glucose` or `logs`).

**Write access** (`require_health_write`): create, change and delete are
allowed only for

- the patient who owns the profile; or
- a parent with an active, consented, `full` link while the profile is a
  **minor's** (under 18, or no date of birth recorded). This is how a parent
  enters data for a young child.

Doctors are always read-only. Admins, `alerts_only` parents, revoked links,
deleted accounts and parents of an adult patient cannot write (403). The
client never sends a user id, role or author: the author is the authenticated
account.

**Soft deletion.** DELETE sets `deleted_at` and `deleted_by_id`; the row is
kept. A deleted record is hidden from every list and detail response, and a
further GET, PATCH or DELETE returns 404. Rows are never physically deleted
(foreign keys are `ON DELETE RESTRICT`).

**Authors and timestamps.** `created_by_id` is the account that created the
record (NULL for rows written before DIP-25), `updated_at` changes with every
real change, and `deleted_at` / `deleted_by_id` are set together
(`ck_*_deleted_pair`).

**Revision history and transactions.** Every create, update and soft delete
goes through `app/services/health_records.py`. In one database transaction it
changes the record, appends a row to `health_record_revision` (operation,
actor, full `before` and `after` snapshots of the record) and writes a
metadata-only audit row: `health.reading_created`, `health.reading_updated`,
`health.reading_deleted`, `health.log_created`, `health.log_updated` or
`health.log_deleted`, with details `record_type`, `record_id`, `revision_id`
and `relationship` (`self` or `parent`). If the revision or the audit row
cannot be written, the whole change is rolled back. An update that changes
nothing creates no revision and no audit row. `health_record_revision` is
append-only (trigger `trg_health_record_revision_append_only`). Snapshots
contain medical values: they are never returned by admin endpoints, audit
rows or logs. The patient sees the `health.*` rows in `/me/access-history`.

**Glucose units.** A reading is sent with `unit` `mmol/L` or `mg/dL` and is
stored in mmol/L with two decimals (`value_mmol`, rounded half up). mg/dL is
converted with 18.0182 mg/dL per mmol/L. Values outside 1.1–33.3 mmol/L
(after conversion) are refused with 422 `glucose_out_of_range`. A value that
is impossible in its stated unit but plausible in the other one is refused
with 422 `likely_unit_mixup` (an mmol/L value of 40 or more that is in range
as mg/dL, or an mg/dL value out of range that is in range as mmol/L). Tags:
`fasting`, `before_meal`, `after_meal`, `bedtime`, `night`. Context flags:
`stress`, `sport`, `sleep` (booleans). No classification, alert or
notification is produced (DIP-26).

**Idempotency (glucose readings only).** Each reading carries a client-made
`client_uuid`, unique per profile. Resending the same `client_uuid` with the
same value, tag, context and time returns the existing reading with 200. A
different payload returns 409 `idempotency_conflict`; a `client_uuid` of a
deleted reading returns 409 `reading_deleted`. Concurrent resends are handled
by the unique constraint. Log entries have no idempotency key.

**Log entry schemas.** `at` (ISO 8601 with a timezone) is required for every
kind and is set by the client. Unknown fields are refused, numbers must be
JSON numbers (never booleans or strings), text is trimmed and may not be
empty, NaN and infinity are refused.

| Kind | Required `details` | Optional `details` |
| --- | --- | --- |
| `meal` | `description` (text, ≤200), `carbs_g` (0–1000) | `calories_kcal` (0–10000), `protein_g`, `fat_g`, `fiber_g` (0–1000 each), `notes` (≤1000) |
| `insulin` | `dose_units` (>0, ≤1000), `insulin_type` (`rapid_acting`, `short_acting`, `intermediate_acting`, `long_acting`, `ultra_long_acting`, `premixed`, `other`) | `insulin_name` (≤100), `notes` |
| `activity` | `activity_type` (≤100), `duration_minutes` (whole number, 1–1440), `intensity` (`low`, `moderate`, `high`) | `notes` |
| `symptom` | `name` (≤200), `severity` (`mild`, `moderate`, `severe`) | `duration_minutes` (1–1440), `notes` |
| `medication` | `name` (≤200), `dose` (>0, ≤100000), `dose_unit` (free text, 1–20 characters) | `notes` |

The insulin entry records the dose actually given. Nothing in the backend
calculates, recommends, predicts or adjusts a dose, and symptoms are recorded
without any inferred cause. Meals are recorded in carbohydrate grams only (no
bread units). In a PATCH, `details` is merged into the stored details: a
field set to `null` is removed (allowed only for optional fields) and the
result is validated against the entry's kind. Entries written before DIP-25
keep their free-text `value`, returned read-only as `legacy_value`.

**Validation errors never echo values.** For these two routers a 422 caused by
request validation has the form
`{"detail": [{"loc": [...], "type": "<error code>", "ctx": {...}}]}`: the
field location, Pydantic's machine-readable error code and, where useful, the
schema limit (`gt`, `le`, `max_length`, allowed values). The submitted value
is never included, unlike FastAPI's default response, which other endpoints
keep (`app/api/safe_validation.py`). Domain errors keep the form
`{"detail": {"code": ..., "message": ...}}`.

**Requirement status of the limits.** The table separates documented
requirements from the technical limits added during implementation. No
technical limit is a clinical rule; each needs review before it is presented
as one.

| Rule | Status |
| --- | --- |
| Glucose tags (FR-02), context flags (FR-19), mmol/L or mg/dL units (FR-01) | Documented requirement |
| Glucose range 1.1–33.3 mmol/L; probable unit mix-ups are not saved silently | Documented requirement (verification plan, data-quality checks) |
| Unit mix-up heuristic (mmol/L ≥ 40 plausible as mg/dL, or mg/dL out of range plausible as mmol/L) | Technical rule; thresholds not clinically reviewed |
| Meals in carbohydrate grams only | Approved product decision for DIP-25 (FR-03 also mentions bread units, which are not implemented) |
| Insulin: actual dose only, no calculation | Approved product decision |
| Insulin dose maximum 1000 units, no precision or step rule | Temporary technical limit; clinical maximum and precision unresolved |
| Insulin type list | Temporary technical list; not from an approved requirement |
| Medication `dose_unit` free text, dose maximum 100000 | Temporary technical limits; allowed units and maximum unresolved |
| Meal limits (carbs, protein, fat, fiber 0–1000 g; calories 0–10000 kcal) | Temporary technical limits |
| Activity and symptom duration 1–1440 minutes | Temporary technical limit (one day) |
| Severity and intensity levels | Temporary technical lists |

**Not implemented in DIP-25:** the insulin (bolus) calculator, AI and ML
modules, reading classification and alerts (DIP-26), push notifications
(FCM), CGM or meter synchronisation, and food photo recognition.

## Data export format (version 1.3)

`GET /api/v1/users/me/export` returns the signed-in user's own data as a JSON
file with `"export_version": "1.3"`. Version 1.3 only adds data (DIP-25);
every 1.2 field keeps its name and meaning. Version 1.2 added
`patient_profile.display_name`. Claim codes and their hashes, password
hashes, device tokens, invite codes and access tokens are never exported.
Ordinary audit rows are exported as metadata only (`id`, `action`,
`target_id`, `timestamp`), without details.

- Rows that belong to a patient (glucose readings, log entries, risk
  predictions, care links) carry both `patient_id` and `profile_id`. **Both
  hold the PatientProfile id.** `patient_id` is kept so clients of version 1.0
  keep working. In 1.0 it held the patient's user id; for profiles that existed
  before migration `b3e8d5f0c1a7` the two values are the same.
- Reminders carry `profile_id` (the PatientProfile id) and keep `user_id` (the
  exporting user's id) for version 1.0 clients.
- `patient_profile.id` is the profile id; `patient_profile.user_id` is the
  owner's account id.
- *New in 1.3:* `glucose_readings` and `log_entries` add `created_by_id`,
  `updated_at`, `deleted_at` and `deleted_by_id`. Soft-deleted records are
  included and recognised by a non-null `deleted_at`. Both lists are sorted
  by time.
- *New in 1.3:* `health_record_revisions` lists every revision of the
  profile's records, oldest first: `id`, `record_type`, `record_id`,
  `profile_id`, `operation`, `actor_id`, `actor_relationship` (`self` or
  `parent`, as recorded when the change was made), `before`, `after`, `at`.
  The history of a soft-deleted record is included in full.

**Scope.** The export contains only the exporting user's own profile.
Revisions are selected by profile, never by actor: a parent's export does not
contain the records of a child, or the revisions the parent wrote on the
child's profile. Parents and doctors read a child's or patient's records only
through the health data API above. A patient's export names the accounts
that changed their records (`created_by_id`, `deleted_by_id`, `actor_id`),
which are the same accounts already listed in their care links.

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
entry, health record revision, risk prediction, reminder, alert and alert
delivery. Authorship (`created_by_id`, `deleted_by_id`, revision `actor_id`)
keeps pointing to the anonymised account row. Care-link rows are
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
| `id` | Kept | Referenced by audit_log, care_link, alert_delivery, patient_profile.created_by_id and the health-record author and revision columns |
| `role` | Kept | Needed to read audit history; required by `ck_user_role` |
| `doctor_verification_status` | Kept (doctors) | Required for doctors by `ck_user_doctor_verification_status`; records the last admin decision |
| `created_at` | Kept | Technical account lifetime, needed to read audit history |
| `deleted_at` | Set to the deletion time | Marks the placeholder |

The placeholder can never sign in: login refuses it before checking any
password, and every token of the account returns 401 at once, even before it
expires. Device tokens are deleted, so no notification can reach it.

**Care links by role.**

- *Adult patient:* all links are revoked; parents and doctors lose access on
  their next request. The profile has no owner and no guardian, and it
  cannot be claimed, because nobody can issue a claim code for it. The
  frontend should warn about this before confirming.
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

## Child profiles and parent management (Stage 5, migration `e7a3c9d2b5f1`)

A parent can create and manage profiles for children who have no account of
their own. A child profile is a normal PatientProfile with `user_id` NULL and
`created_by_id` set to the creating parent. It has its own id, and its medical
history belongs to that id, never to the parent's user id. No child account is
created here; the child moves to their own account by claiming the profile
(Stage 6, below).

The migration adds one column, `patient_profile.display_name` (optional, at
most 50 characters, never blank: `ck_patient_profile_display_name_not_blank`).
It is a label so that a parent with several children can tell them apart. It
is personal data and is never written to the audit log. Downgrading is refused
while any profile has a display name.

**Endpoints** (all require the `parent` role, checked against the database;
patients, doctors and admins get 403 `Insufficient permissions`):

| Method and path | Who may call it | Result |
| --- | --- | --- |
| `POST /api/v1/children` | Any active parent | 201. Creates the profile and the creator's care link (role parent, visibility full, active, with consent). Body: `display_name`, `diabetes_type`, `treatment_type`, `units`, `language`, `thresholds`, `quiet_hours`, `date_of_birth`, and `legal_representative_consent`, which must be `true` |
| `GET /api/v1/children` | Any parent | Every profile reached through the caller's active parent links: profiles they created, children with their own account who invited them, and guardian-managed profiles. Each entry has `profile_id`, `display_name`, `has_own_account` and the caller's `relationship`. No medical fields, so no `medical.read` rows |
| `GET /api/v1/children/{patient_id}` | A parent with an active link, consent when required, and `full` visibility | 200 with the profile fields and the relationship. Written to the audit log as `medical.read` with `resource: profile` |
| `PATCH /api/v1/children/{patient_id}` | The primary parent only, while the profile has no account | 200. Partial update of the body fields above (without consent). Written to the audit log as `profile.updated` with the changed field names, never their values |

`relationship` has `link_id`, `visibility`, `legal_representative_consent`,
`is_primary` and `access`. `access` is `full`, `alerts_only`, or
`consent_required` (the link needs legal-representative consent before it
gives any access). The display name is left out while `access` is
`consent_required`.

**Validation.** Unknown fields are rejected, so the client can never set a
profile id, user id, role, `created_by_id` or the doctor-set fields
`carb_ratio` and `max_single_dose` (422). The date of birth is optional. A
date in the future, or one showing an age of 18 or older, is refused (422):
adults register their own account. Ages 11 to 17 are accepted, because 11 is a
product milestone, not a legal rule. `units` and `language` cannot be null;
`display_name: null` clears the name.

**Primary parent.** The primary parent is derived, not stored. A parent is
primary for a profile when all of these hold:

- the profile has no owner account;
- `created_by_id` is that parent;
- their account is active;
- their care link to the profile is active, with consent.

Only the primary parent edits the profile, and only with `full` visibility.
Any other linked parent can read it (according to their visibility) but never
edit it. If the creator's account is deleted or their link revoked, the profile
has no primary parent; the role never passes to another parent. A profile that
became guardian-managed in Stage 4 has no primary parent, because its creator
was the patient. Once a child has their own account, they edit their profile
through `/api/v1/users/me/profile`.

**Isolation.** The profile is named only by the URL, and every request
re-checks the caller's link to that profile id. The server keeps no "selected
child" state: switching between children is the client sending a different
`patient_id`. An unknown id, a user id, another family's child and a profile
without a link all return the same 403 `Access denied` and write no audit row.

**Unchanged Stage 4 rules.** A parent-created child is a profile without an
account, so:

- doctors are refused even with a link;
- invitations to it are refused (no second-parent or doctor invitations in
  Stage 5);
- the creator, as its only guardian, cannot delete their account or revoke
  their link (409) until another guardian is linked;
- `alert_recipients()` includes the consented parents.

**Concurrency.** Creating a child share-locks the parent's account row
(`FOR SHARE`). A concurrent deletion of that account is therefore either
completed first (creation then returns 401 and creates nothing) or waits for
the creation to finish. Editing locks the account row, then the profile row, in
the same order as Stage 4. A lock wait over 5 seconds returns 503, and nothing
is changed.

## Patient account claiming (Stage 6, migration `f2b8d4e6a1c3`)

A child whose profile a parent created can register their own patient account
and **claim** that profile. The new account becomes the owner of the existing
PatientProfile. The profile id, `created_by_id`, the display name and every
medical record stay unchanged, and no second profile is created. Claiming is
available only through a new registration: an existing account (patient,
parent or doctor) cannot claim a profile, profiles and medical histories are
never merged, and no account changes its role.

**Workflow.**

1. A parent who may issue (see below) calls
   `POST /api/v1/children/{patient_id}/claim-code` and receives a one-time
   code with its expiry time (201). The plaintext code appears only in this
   response.
2. The parent hands the code to the child in person, for example as copied
   text, a link or a QR code. The server sends nothing.
3. The child calls `POST /api/v1/auth/register-with-claim` with `email`,
   `password`, `code` and `language`, and receives the normal token response
   (201). The code alone identifies the profile; a request that includes
   `profile_id`, `user_id`, `role`, `created_by_id` or any other unknown field
   is rejected (422).

`DELETE /api/v1/children/{patient_id}/claim-code` revokes the active code
(204, idempotent).

**Claim codes** (`profile_claim_code` table).

- 32 random bytes from Python's `secrets` module (256 bits), URL-safe text.
- Only the SHA-256 hash is stored (`code_hash`, unique). The code never
  appears in later responses, exports or the audit log.
- Valid for `CLAIM_CODE_TTL_HOURS` hours (default 24), single use.
- At most one active (unused and unrevoked) code per profile, enforced by the
  partial unique index `uq_profile_claim_code_one_active`. Issuing a new code
  revokes the previous one.
- `used_at` and `used_by_id` are set together (`ck_profile_claim_code_used_pair`);
  a code is never both used and revoked
  (`ck_profile_claim_code_not_used_and_revoked`). References to the profile and
  to accounts are `ON DELETE RESTRICT`, as since Stage 4.
- Downgrading the migration is refused while any code has been used, because
  those rows record who claimed which profile. Unused codes are dropped with
  the table.

**Who may issue and revoke.** Always an active parent account with an active,
consented link with `full` visibility to a profile that has no account, and
one of:

- the profile's **primary parent** (Stage 5 rule); or
- for a guardian-managed profile without a primary parent (for example after
  a minor deleted their account, or after the creator's account was deleted),
  one of its guardians.

Parents with `alerts_only` visibility, non-primary parents of a profile that
has a primary parent, and patients, doctors and admins are refused (403). An
adult's detached profile has no guardian, so nobody can issue a code for it:
it cannot be claimed.

**Age rule (temporary product rule).** Issuing and redeeming both require a
recorded date of birth and an age of at least `CLAIM_MIN_AGE` (default 11).
There is no maximum age. Issuing with a missing date of birth or below the
minimum age returns 409. **The minimum age is a configurable product rule, not
a legal threshold:** the age and parental-consent rules still need
confirmation by the supervisor and legal review in Kazakhstan.

**Redemption.** In one transaction, under locks, the server re-checks that the
code is unused, unrevoked and unexpired, that the profile still has no
account, that the issuer still qualifies (active account, active consented
full-visibility link, primary parent or guardian as above) and that the age
rule still holds. It then creates the patient account, attaches it to the
profile with a conditional update (`user_id IS NULL`), marks the code used and
commits once. Every unusable case returns the same
403 `Claim code is invalid or unavailable`: unknown, expired, used, revoked or
replaced code, profile already owned, issuer no longer qualifying, age no
longer passing. A code therefore stops working if the issuer's account is
deleted or their link is revoked, loses consent or is set to `alerts_only`. A
duplicate email returns 409 as for `/register`; it is checked only after the
code is valid, and a failed request never consumes the code.

**After a claim.**

- Parent links are unchanged: role, visibility, consent and status. Alerts go
  to the patient and to the eligible parents (`alert_recipients()`).
- The parent is no longer primary, because the profile now has an owner: they
  can read the profile according to their link but not edit it. The patient
  edits it through `/api/v1/users/me/profile`.
- `created_by_id` keeps naming the creating parent. It records history, not
  ownership or rights.
- The patient manages sharing with the existing endpoints (`/links`,
  `/invites`), subject to the rule below; for example, they can now invite a
  doctor.
- Account deletion follows Stage 4. If a claimed minor deletes their account,
  the profile becomes guardian-managed again, and the creating parent, if
  their consented link is still active, is its primary parent again.

**A minor cannot remove their last guardian (product safety policy).** While
the owner of a profile is a minor (under 18, or no date of birth recorded),
`DELETE /api/v1/links/{id}` by that patient returns 409 if the link is their
last guardian link (an active, consented parent link of an active parent
account). The patient can switch it to `alerts_only` instead, and can revoke
other links while another guardian remains. Adults are not affected, and the
guardian may still leave themselves, as they may delete their account. This
applies to every minor patient account, claimed or registered normally. It is
a product safety policy pending supervisor, medical and legal review.

**Audit.**

| Action | Actor | Target | Details |
| --- | --- | --- | --- |
| `profile.claim_code_issued` | Issuing parent | Profile id | `claim_code_id`, `expires_at` |
| `profile.claim_code_revoked` | Revoking parent | Profile id | `claim_code_id`, `reason` (`replaced` or `revoked_by_issuer`) |
| `profile.claimed` | The new patient account | Profile id | `issued_by` (issuer's account id), `claim_code_id` |

No code, code hash or password is ever written to the audit log. Existing
audit rows are never changed. Earlier reads of the profile by parents are
keyed by the profile id, so after a claim they appear in the patient's
`/me/access-history`.

**Concurrency.** Redemption locks the issuer's account (shared), then the
profile, then the code row: the same order as every operation since Stage 4.
Two simultaneous claims of one code are serialised on the profile lock and
exactly one succeeds. A claim racing the issuer's account deletion or link
revocation either completes first or sees the change and returns 403. Issuing
and revoking lock the parent's account, then the profile, then the profile's
active codes. A lock wait over 5 seconds returns 503, and nothing is changed.

**Known limitation: no rate limiting.** There is no rate limiting on
`register-with-claim` (or on login). Guessing a 256-bit code is not feasible,
but repeated requests are not throttled. A future limit belongs in front of
the public authentication routes (`/api/v1/auth/*`), for example in a reverse
proxy or an application middleware.
