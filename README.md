# DiaDos — AI-Assisted Diabetes Management Platform

**Development of a Mobile Application for Diabetes Monitoring and Management Using Artificial Intelligence Methods**

Жасанды интеллект әдістерін қолдана отырып, қант диабетін мониторингтеу және басқаруға арналған мобильді қосымшаны әзірлеу

Разработка мобильного приложения для мониторинга и управления диабетом с использованием методов искусственного интеллекта

> ⚠️ **Research prototype.** DiaDos is a diploma research project. It is not a medical device and has not been clinically validated. It does not provide insulin dosages, diagnoses or treatment decisions. In an emergency, contact a doctor or emergency services.

---

## Contents

1. [Project status](#project-status)
2. [About the project](#about-the-project)
3. [Feature status](#feature-status)
4. [Architecture](#architecture)
5. [Technology stack](#technology-stack)
6. [Backend](#backend)
7. [Getting started](#getting-started)
8. [Testing and quality checks](#testing-and-quality-checks)
9. [AI methodology](#ai-methodology-research-component)
10. [Medical safety and data protection](#medical-safety-and-data-protection)
11. [Known limitations](#known-limitations)
12. [Repository structure](#repository-structure)
13. [Documentation](#documentation)
14. [Team](#team)
15. [Use of AI](#use-of-ai)
16. [Project management](#project-management)
17. [Timeline](#timeline)

---

## Project status

**Current milestone:** pre-defense 2, status on 26 Dec 2026 (the first pre-defense took place on 24 Oct 2026). Tasks are tracked in [YouTrack, project DIP](https://diabetes-ai-diploma.youtrack.cloud/projects/DIP).

| Area | Status |
|---|---|
| Research and design documents | Done: proposal, evidence of relevance, literature review, system and technology comparisons, requirements, architecture, UX prototype, verification plan |
| Backend (FastAPI) | Architecture stages 0–6 complete: accounts, roles, doctor verification, consent and sharing, audit log, data export, account deletion (stages 0–4, commit `513132f`), child profiles managed by parents (stage 5) and patient account claiming (stage 6) — YouTrack DIP-24. Health data API (glucose readings, five log entry categories, revision history, export 1.3) implemented and merged (PR #19) — YouTrack DIP-25. Database migration head `b6d2f8a1c9e4` |
| Patient mobile app (Flutter) | Implemented in [`mobile/`](mobile): sign-in, onboarding, glucose entry with an offline queue, on-device emergency screen, diary, trends, access and consent, settings — YouTrack DIP-28 and DIP-29. Token refresh and push alerts wait for the backend |
| Parent view (Flutter) | Planned — YouTrack DIP-30. A parent can register and sign in, but sees a placeholder |
| Doctor panel (Flutter Web) | Planned — YouTrack DIP-33 |
| AI modules (risk model, AI coach) | Planned — YouTrack DIP-32 and DIP-34; `ml/` and `backend/app/ai/` are placeholders |

---

## About the project

DiaDos helps people with diabetes, their parents and their doctors manage everyday diabetes care. The patient records glucose meter readings, meals, insulin, medication, activity and symptoms. The platform shows trends, warns about risky situations, sends critical alerts to the patient and, with consent, to a parent, and gives a doctor a weekly summary through a link the patient controls.

**Target users**

| Group | Role in DiaDos |
|---|---|
| **People with type 1 diabetes** (primary target), including children and adolescents | Full feature set: logging, alerts, night-time hypoglycaemia risk, parent and doctor sharing |
| **Parents** of children and adolescents with type 1 diabetes | Monitor readings and alerts with consent; create and manage profiles for younger children without an account, and enter their readings and log entries while they are minors |
| **Doctors** | Read-only access to linked patients and a weekly report; no real-time monitoring |
| **Adults with type 2 diabetes** (secondary group) | Basic features: logging, charts, reports, reminders. The profile stores the diabetes type |

**Interfaces**

| Interface | Users | Technology |
|---|---|---|
| Patient mobile app | Patients | Flutter |
| Parent mobile app | Parents | Flutter |
| Doctor panel | Doctors | Flutter Web, shared code with the mobile app |
| REST API | All clients | FastAPI (Python) |

**Out of scope for the MVP:** synchronisation with glucometers and continuous glucose monitors (manual entry stays in scope), insulin dose calculation changes, gestational and other specific forms of diabetes.

---

## Feature status

Status values: **Implemented** (covered by automated tests), **In progress** (current task, not yet implemented), **Planned MVP** (required for the MVP, not started), **Future** (after the MVP or conditional). Requirement IDs refer to [`docs/requirements_specification.md`](docs/requirements_specification.md).

"Implemented" refers to the backend API unless the row names the mobile app. The parent view and the doctor panel are not built yet.

| Feature | Requirements | Status |
|---|---|---|
| Registration as patient, parent or doctor; patient profile with diabetes type, treatment type, units, language and date of birth | FR-01 | Implemented |
| Login with JWT access tokens; passwords stored as bcrypt hashes | NFR-02 | Implemented |
| Role-based access checked against the database on every request; HTTP 403 without a valid link | NFR-03 | Implemented |
| Doctor verification by an administrator; admin bootstrap from the command line | NFR-03 | Implemented |
| Invite codes for parents and doctors, acceptance, revocation, registration through an invitation | FR-08, NFR-04 | Implemented |
| Parent visibility: alerts only or full history, chosen by the patient | FR-09 | Implemented |
| Legal-representative consent required for parent access to a minor's data | FR-08, FR-10 | Implemented |
| Append-only audit log; access history for the patient; audit view for admins | NFR-05 | Implemented |
| Data export (JSON, format 1.3, including record authors and revision history) and account deletion that keeps the medical history | FR-21 | Implemented |
| Alert recipient rules (who may receive an alert); no alert sending yet | FR-05 | Implemented (rules only) |
| CI: lint, formatting, migrations, model/migration check, tests with coverage, secret scanning, Docker build | NFR-06, NFR-11 | Implemented |
| Child profiles without an account, created and managed by a parent; several children per parent; relationship and consent status for each child | FR-10 | Implemented (stage 5) |
| Data entry by a parent for a minor child (consented, full-visibility link) | FR-10 | Implemented (DIP-25, backend API) |
| Patient account claiming: a child registers their own account with a one-time code from a parent and takes over the profile the parent created; a minor cannot remove their last guardian | FR-10 | Implemented (stage 6) |
| Patient mobile app: sign-in, onboarding, home, settings, data export and account deletion | FR-01, FR-06, FR-21 | Implemented (mobile app, DIP-28) |
| Mobile glucose entry with tags and context, unit mix-up question, offline queue by `client_uuid`; meals, insulin, medication, activity and symptoms (online only) | FR-02, FR-03, FR-19 | Implemented (mobile app, DIP-28 and DIP-29) |
| Mobile access and consent: invite codes, parent visibility, revoke, access history | FR-08, FR-09 | Implemented (mobile app, DIP-29); visibility can be changed only after the invite is used |
| Manual glucose entry with tags and context (mmol/L or mg/dL, range and unit mix-up checks, offline resend safety); meal, insulin, medication, activity and symptom log; soft delete and revision history | FR-02, FR-03, FR-19 | Implemented (DIP-25, backend API; meals in carbohydrate grams only, no bread units) |
| Reading classification by thresholds; personal thresholds and quiet hours | FR-04, FR-06 | Classification and settings: implemented (mobile app). Server-side classification and quiet hours for alerts: planned MVP (DIP-26) |
| On-device emergency screen below 3.0 mmol/L, without internet | FR-07 | Implemented (mobile app, DIP-28); wording awaits review by a doctor |
| Critical alerts: push to patient and linked parents | FR-05, NFR-08 | Planned MVP (DIP-26, DIP-30) |
| Parent view of a child's readings, alerts and last sync time | FR-10 | Planned MVP |
| Doctor panel with a weekly report and a statement that the doctor does not monitor in real time | FR-11, FR-12 | Planned MVP |
| Trends: chart for 1, 7 and 30 days, share of readings in range, average, minimum, maximum, averages by measurement tag | FR-16 | Implemented (mobile app, DIP-29) |
| Pattern detection: repeated lows and highs in the same context | FR-16 | Planned MVP (DIP-27) |
| Reminders for measurements, medication and meals | FR-18 | Planned MVP (database table exists, no API yet) |
| Night-time hypoglycaemia risk at bedtime with plain-language reasons (SHAP) | FR-14, FR-15 | Planned MVP |
| AI coach with guideline retrieval and safety restrictions | FR-17, NFR-07 | Planned MVP |
| Kazakh and Russian interface (English is also available) | FR-20 | Implemented (patient app) |
| HTTPS-only deployment | NFR-01 | Planned MVP |
| Performance and usability targets | NFR-09, NFR-10 | Planned MVP |
| Meal bolus calculator | FR-13 | Under review (Should; depends on endocrinologist review) |
| Food recognition from photos | FR-22 | Future |
| Continuous glucose monitor and glucometer integration | — | Future |
| Permanent erasure of medical history (requires legal review) | — | Future |

---

## Architecture

```
  Patient app (Flutter)   Parent view (Flutter)  Doctor panel (Flutter Web)
        [built]                [planned]               [planned]
            \                     |                      /
             \________  HTTPS / REST API (JSON)  _______/
                                  |
                  ┌───────────────▼────────────────┐
                  │        Backend (FastAPI)       │
                  │  auth · roles · consent ·      │  ──► Push notifications
                  │  sharing · audit · export ·    │      (FCM)  [planned]
                  │  account deletion ·            │
                  │  health log  [built]           │
                  │  alerts · reports  [planned]   │
                  └──────┬─────────────────┬───────┘
                         │                 │
              ┌──────────▼─────────┐  ┌────▼───────────────────┐
              │ PostgreSQL 16      │  │ AI module [planned]    │
              │ schema managed by  │  │ risk model, trends,    │
              │ Alembic [built]    │  │ AI coach               │
              └────────────────────┘  └────────────────────────┘
```

Critical low-glucose alerts are also generated on the device, so they appear without internet access (built, FR-07).

Detailed diagrams (system context, use cases, components, data model, critical-low sequence) are in [`docs/architecture.md`](docs/architecture.md). PlantUML sources are in [`diagrams/`](diagrams), and the deployment diagram is [`diagrams/deployment-architecture.mmd`](diagrams/deployment-architecture.mmd).

---

## Technology stack

| Part | Technologies | Status |
|---|---|---|
| Backend | Python 3.12, FastAPI, Uvicorn, Pydantic and pydantic-settings | In use |
| Database | PostgreSQL 16, SQLAlchemy 2, Alembic migrations, psycopg 3 | In use |
| Authentication | JWT (HS256, python-jose), bcrypt password hashing (passlib) | In use |
| Testing and quality | pytest, pytest-cov, FastAPI TestClient (httpx), Ruff | In use |
| Infrastructure | Docker, Docker Compose, GitHub Actions, Gitleaks | In use |
| Patient app | Flutter (Android, iOS), flutter_test; `http`, `flutter_secure_storage` (encrypted token and offline queue) | In use |
| Parent view | Flutter, same app | Planned |
| Doctor panel | Flutter Web | Planned |
| Push notifications | Firebase Cloud Messaging and local notifications on the device | Planned |
| AI / ML | Python, pandas, scikit-learn, XGBoost / LightGBM, SHAP | Planned |
| AI coach | LLM with a system prompt, input and output filters, retrieval from guideline documents (local file index, [AD-8](docs/architecture.md#1-architectural-overview)) | Planned |
| Scheduled jobs | APScheduler in a separate process ([AD-9](docs/architecture.md#1-architectural-overview)) | Planned |
| Load testing | Locust or k6 | Planned |
| Project management | YouTrack (project `DIP`), GitHub pull requests | In use |

Backend dependencies are listed in [`backend/requirements.txt`](backend/requirements.txt) and [`backend/requirements-dev.txt`](backend/requirements-dev.txt).

---

## Backend

The backend is a FastAPI service in [`backend/`](backend). Its full design is described in [`docs/architecture.md`](docs/architecture.md) (section 5 and Figure 4) and [`docs/backend_auth.md`](docs/backend_auth.md).

### Data model

- **User and PatientProfile are separate.** A `user` is a login account (email, password hash, role). A `patient_profile` holds the medical identity: diabetes type, treatment, units, date of birth, thresholds and quiet hours. It has its own id and an optional `user_id` pointing to the account that owns it. API paths such as `/patients/{patient_id}` take a **profile id**, never a user id.
- **Medical records belong to the profile.** Glucose readings, log entries, risk predictions, reminders, care links and invite codes reference `patient_profile.id` through `profile_id`, so the history stays attached to the patient even if the login account changes or is deleted.
- **CareLink** connects a parent or doctor account to a patient profile. It stores the role (`parent` or `doctor`), the visibility (`alerts_only` or `full`), the status (`active` or `revoked`) and whether a legal representative's consent was given. Revoking keeps the row and stops access on the next request.
- **Profiles without an account.** A profile can exist without an owner account:
  - **Guardian-managed profile** (implemented): when a minor deletes their account, parents with an active, consented link keep access and alerts.
  - **Parent-created child profile** (implemented, stage 5): a parent creates and manages the profile of a child who has no account, with an optional display name. The creating parent is the **primary parent** while their account and consented link are active; only they edit the profile, and a parent linked later never gains that right. Age 11 is a product milestone for a child's own account, not a legal age, and the legal-consent rule is kept configurable pending legal review in Kazakhstan.
  - **Account claiming** (implemented, stage 6): the primary parent (or a guardian with full access, for a guardian-managed profile) issues a one-time claim code, and the child registers a new patient account with it. The new account owns the existing profile: the profile id, `created_by_id` and history stay unchanged, no second profile is created, and parent links stay as they were. Claiming works only through a new registration. The minimum claim age (11 by default) is a configurable product rule pending legal review, not a legal threshold.
- **Health records** (DIP-25): six categories belong to the profile: glucose readings (`glucose_reading`) and meal, insulin, activity, symptom and medication entries (`log_entry`, with a schema per kind). Each record stores its author (`created_by_id`), `updated_at` and soft-delete metadata (`deleted_at`, `deleted_by_id`); deleted records are hidden from the API but kept. Every change appends a full before/after snapshot to `health_record_revision` and a metadata-only audit row in the same transaction.
- **Audit log** (`audit_log`) and `health_record_revision` are append-only: database triggers reject every update and delete.

Tables with an API today: `user`, `patient_profile`, `care_link`, `invite_code`, `audit_log`, `glucose_reading`, `log_entry` (`health_record_revision` through the export). Tables that exist in the schema but have **no API yet**: `risk_prediction`, `reminder`, `alert`, `alert_delivery`, `device_token`.

### Roles

| Role | How the account is created | Can access |
|---|---|---|
| Patient | Public registration, or registration with a claim code for a profile a parent created | Own profile and data; manages invites and links (a minor cannot remove their last guardian); sees who accessed their data |
| Parent | Public registration, or registration through an invitation | A linked child's data according to the link's visibility; consent is required for a minor (under 18, or date of birth unknown). Creates and manages profiles for children without an account. Enters and edits a minor child's readings and log entries (full visibility and consent required); read-only for an adult's data |
| Doctor | Public registration, or registration through an invitation | Linked patients' data, read-only, **only after an administrator verifies the doctor** |
| Admin | Command-line bootstrap only; never through the public API | Doctor verification, the audit log |

### Authentication and authorization

- Login returns a signed JWT (HS256) valid for 30 minutes by default (`JWT_ACCESS_TOKEN_EXPIRE_MINUTES`).
- Every request reloads the account from the database, so the role, doctor verification status and account deletion are always current; the role claim in the token is never trusted on its own.
- Patient data is reached only through `require_access`, which checks, in order: the requested resource type, that the profile exists, self-access by the owning patient, doctor verification, an active CareLink, legal consent for minors, and the link's visibility. Every successful read of another person's data writes a `medical.read` audit record.
- Health records are changed only through `require_health_write`: by the patient, or by a parent with an active, consented, full-visibility link while the patient is a minor. Doctors, admins and other parents are read-only or refused.
- **Doctor verification:** new doctors start as `PENDING_VERIFICATION`. An administrator moves them to `VERIFIED` or `REJECTED`; each decision is audited. Unverified doctors receive no patient data even through an active link; rejected doctors cannot accept new invitations.

### Data export and account deletion

- `GET /api/v1/users/me/export` returns the user's own data as JSON (export format 1.3, described in [`docs/backend_auth.md`](docs/backend_auth.md)): profile, readings and log entries with their authors and soft-delete metadata, and the full revision history of the user's own profile. A parent's export never contains a child's records. Claim codes, password hashes and tokens are never exported.
- `DELETE /api/v1/users/me` requires the current password. The medical history is **kept**:
  - The login account becomes an anonymised placeholder: email replaced, password removed, `deleted_at` set. Its tokens stop working immediately.
  - The patient profile and all readings, logs, revisions, alerts and audit records are kept; the profile is detached from the account.
  - An adult patient's care links are revoked. For a minor, parents with an active, consented link stay linked and the profile becomes guardian-managed; other links are revoked.
  - A parent or doctor loses only their own links.
  - Device tokens are deleted and unused invitations expire.
  - Deleting the last guardian of a profile without an account, or the last active administrator, is refused (HTTP 409). Concurrent requests are serialised with row locks.
- Foreign keys to accounts and profiles use `ON DELETE RESTRICT`, so even a manual database delete cannot remove medical or audit history.

### API overview

All endpoints are under `http://localhost:8000` in local development. Interactive documentation is served at `/docs`.

| Method | Path | Access | Purpose |
|---|---|---|---|
| GET | `/`, `/health` | Public | Service status |
| GET | `/health/db` | Public | Database connectivity |
| POST | `/api/v1/auth/register` | Public | Register as patient, parent or doctor |
| POST | `/api/v1/auth/register-with-invitation` | Public, with an invite code | Register as parent or doctor and accept the invitation |
| POST | `/api/v1/auth/register-with-claim` | Public, with a claim code | Register a patient account that takes over an existing child profile |
| POST | `/api/v1/auth/login` | Public | Obtain an access token |
| GET | `/api/v1/users/me` | Signed in | Current account |
| DELETE | `/api/v1/users/me` | Signed in, current password | Delete the account (history kept) |
| GET, PATCH | `/api/v1/users/me/profile` | Signed in, with a patient profile | Read or update the own patient profile |
| GET | `/api/v1/users/me/export` | Signed in | Export own data |
| POST | `/api/v1/invites` | Patient | Create an invite code for a parent or doctor |
| POST | `/api/v1/invites/accept` | Parent or doctor | Accept an invite code |
| GET | `/api/v1/links` | Signed in | Own care links (as patient or as member) |
| PATCH | `/api/v1/links/{link_id}` | Patient (owner) | Change a link's visibility |
| DELETE | `/api/v1/links/{link_id}` | Patient (owner) or the linked member | Revoke a link |
| GET | `/api/v1/me/access-history` | Signed in | Who accessed my data and sharing changes |
| POST | `/api/v1/children` | Parent | Create a profile for a child without an account (caller becomes its primary parent) |
| GET | `/api/v1/children` | Parent | Linked children with relationship and consent status (no medical fields) |
| GET | `/api/v1/children/{patient_id}` | Parent with an active, consented, full-visibility link | Read a child's profile |
| PATCH | `/api/v1/children/{patient_id}` | Primary parent, child without an account | Update a child's profile |
| POST, DELETE | `/api/v1/children/{patient_id}/claim-code` | Primary parent, or a guardian of a guardian-managed profile | Issue (shown once) or revoke the child's one-time claim code |
| POST, GET | `/api/v1/patients/{patient_id}/readings` | Write: patient, or consented full parent of a minor. Read: also verified doctors and other full parents | Create (idempotent by `client_uuid`) or list glucose readings |
| GET, PATCH, DELETE | `/api/v1/patients/{patient_id}/readings/{reading_id}` | As above (GET is a read, PATCH and DELETE are writes) | Read, change or soft-delete a reading |
| POST, GET | `/api/v1/patients/{patient_id}/log-entries` | As for readings | Create or list meal, insulin, activity, symptom and medication entries |
| GET, PATCH, DELETE | `/api/v1/patients/{patient_id}/log-entries/{entry_id}` | As for readings | Read, change or soft-delete a log entry |
| GET | `/api/v1/admin/doctors` | Admin | List doctors by verification status |
| POST | `/api/v1/admin/doctors/{doctor_id}/verify` | Admin | Verify a doctor |
| POST | `/api/v1/admin/doctors/{doctor_id}/reject` | Admin | Reject or withdraw verification |
| GET | `/api/v1/admin/audit` | Admin | Recent audit log entries |

There are no endpoints yet for alerts, reminders, reports, risk predictions or the AI coach. Field schemas, access rules and validation limits of the health data API are in [`docs/backend_auth.md`](docs/backend_auth.md).

---

## Getting started

### Quick start

The goal is a running backend in 10 minutes or less on a computer that already has Git and Docker. The time depends mostly on downloading the images. On macOS or Linux:

```bash
git clone https://github.com/Aruzhan233/diabetes-ai-assistant.git
cd diabetes-ai-assistant
cp .env.example .env
# Set POSTGRES_PASSWORD, the same password in TEST_DATABASE_URL, and JWT_SECRET_KEY (see step 1)
docker compose up -d --build
docker compose exec backend alembic upgrade head
curl http://localhost:8000/health
```

The last command prints `{"status":"ok"}`. The steps below explain each command. To run the mobile app, see [step 7](#7-run-the-mobile-app).

### Prerequisites

- Git
- Docker with Docker Compose
- For tests and linting on the host: Python 3.12
- For the mobile app: Flutter (stable channel) and Xcode with an iOS simulator, or Android Studio with an emulator

### 1. Configure the environment

```bash
cp .env.example .env
```

Edit `.env`:

- `POSTGRES_PASSWORD`: choose a password, and use the same password in `TEST_DATABASE_URL` (URL-encode special characters there).
- `JWT_SECRET_KEY`: a random secret of at least 32 bytes, for example the output of `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
- `POSTGRES_HOST_PORT` and `DATABASE_PORT`: the template uses **5433**, so the Docker database can run next to a PostgreSQL already installed on port 5432. Keep both values equal. Inside Docker the backend always connects to `db:5432`.

`.env` is ignored by Git. Never commit it.

### 2. Start the database and the backend

```bash
docker compose up -d --build
```

This starts PostgreSQL 16 (`diabetes_db`) and the API on <http://localhost:8000>.

### 3. Apply database migrations

The backend container does not run migrations on start. Apply them once, and after every pull that adds a migration:

```bash
docker compose exec backend alembic upgrade head
```

Alternatively, from a host virtual environment (see step 5): `cd backend && alembic upgrade head`.

### 4. Create the first administrator (optional)

Admins cannot register through the API. Create one with the bootstrap command; it asks for the password twice (at least 12 characters):

```bash
docker compose exec backend python -m app.core.create_admin --email admin@example.org
```

The command refuses to create a second admin unless `--allow-additional-admin` is given.

### 5. Host environment for tests and tools

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r backend/requirements-dev.txt
```

### 6. Check that it works

- <http://localhost:8000/health> returns `{"status": "ok"}`
- <http://localhost:8000/health/db> returns `{"status": "connected", ...}`
- <http://localhost:8000/docs> shows the interactive API documentation

### 7. Run the mobile app

Start an iOS simulator or an Android emulator, then:

```bash
cd mobile
flutter pub get
flutter run
```

The app finds the local backend by itself on a simulator or an emulator. For a real phone, pass the address of your computer: `flutter run --dart-define=API_BASE_URL=http://192.168.1.10:8000`. More details are in [`mobile/README.md`](mobile/README.md).

---

## Testing and quality checks

The tests run against a real PostgreSQL database. They need a separate database named exactly **`diabetes_test`** and refuse to run against any other database:

```bash
docker compose exec db createdb -U diabetes_user diabetes_test
```

`TEST_DATABASE_URL` in `.env` must point to it with the `postgresql+psycopg` driver. Each test creates its own temporary schema and drops it afterwards.

Run from the repository root with the virtual environment active:

```bash
# Tests (PowerShell: $env:PYTHONPATH="backend"; pytest backend/tests)
PYTHONPATH=backend pytest backend/tests

# Lint and formatting
ruff check backend
ruff format --check backend

# Models and migrations are in sync (run in backend/)
cd backend && alembic check
```

Mobile app (no backend needed):

```bash
cd mobile
flutter analyze
flutter test
```

**Continuous integration** ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs on pushes to `main` and `feature/**` branches and on pull requests to `main`:

1. Ruff lint and format check
2. Backend tests on a PostgreSQL 16 service: `alembic upgrade head`, `alembic check`, then pytest with a coverage report
3. Gitleaks secret scan of the full history
4. Backend Docker image build
5. Flutter analyze and tests

---

## AI methodology (research component)

**Research question:** can a gradient-boosting model that uses only sparse self-monitoring data (4–7 meter readings per day, carbohydrates, insulin, activity) predict nocturnal hypoglycaemia better than a simple rule, without more false alarms? How much accuracy is lost compared with dense CGM data?

| | |
|---|---|
| **Task** | At bedtime, predict nocturnal hypoglycaemia (< 3.9 mmol/L for ≥ 15 min) in the next 8 hours |
| **Dataset** | CITY (CGM Intervention in Teens and Young Adults with T1D), Jaeb Center for Health Research: 153 participants aged 14–24 with T1D, 26 weeks, Dexcom G5 CGM |
| **Sparse data** | Labels come from the dense CGM series; model inputs use only simulated meter readings (before meals, at bedtime) with ISO 15197 measurement error |
| **Compared methods** | B0 rule baseline → B1 logistic regression → M1 XGBoost / LightGBM → R1 the same model on dense CGM data (upper reference) |
| **Explainability** | SHAP: the main factors behind each prediction |
| **Data split** | By patient (no participant appears in both train and test) |
| **Main metrics** | Recall, false alarms per patient-night, precision, AUPRC, Brier score, with 95% confidence intervals |

CITY is the main dataset. If access to it is late or refused, synthetic data from **simglucose** is the fallback, and this is reported as a limitation.

Full plan: [`docs/verification_and_evaluation_plan.md`](docs/verification_and_evaluation_plan.md). The CITY dataset is not stored in this repository; only download instructions and processing scripts will be kept here.

### Glucose thresholds

Based on ADA Standards of Care in Diabetes—2026:

| Level | Range |
|---|---|
| Level 2 hypoglycaemia | < 3.0 mmol/L |
| Level 1 hypoglycaemia | < 3.9 mmol/L |
| Target range | 3.9–10.0 mmol/L |
| Level 1 hyperglycaemia | > 10.0 mmol/L |
| Level 2 hyperglycaemia | > 13.9 mmol/L |

The 3.9 and 3.0 mmol/L warning levels were confirmed by a general practitioner in our first interview. Thresholds and alert wording will be reviewed further with doctors.

---

## Medical safety and data protection

- **AI coach restrictions:** no insulin dosages, no diagnoses, no advice to stop or change treatment. Requests on these topics are refused and redirected to the care team.
- **No dose calculation in the health log:** an insulin entry records the dose actually given; the backend never calculates, recommends or adjusts a dose, and never infers a cause for a symptom.
- **Data quality:** glucose values outside 1.1–33.3 mmol/L and probable unit mix-ups are refused by the API (implemented); validation errors never repeat the submitted medical values; with too few or outdated readings, risk is shown as "Not enough data", never as low risk.
- **Offline alerts:** the emergency screen is generated on the device and shown immediately, even without internet (implemented in the mobile app). Personal thresholds cannot switch it off.
- **Access control:** role-based access checked on every request; the patient grants and revokes parent and doctor access; doctors must be verified; every access and sharing change is recorded in an append-only audit log.
- **Minors:** parent access to a minor's data requires recorded legal-representative consent. A minor patient cannot remove their last guardian, only switch them to alerts only (product safety policy pending supervisor, medical and legal review).
- **Data retention:** deleting an account keeps the medical history and anonymises the login account. Permanent erasure of medical history is not implemented and requires a legal review first.
- **Data protection:** passwords are stored only as bcrypt hashes; no secrets or real patient data are stored in the repository, and CI scans for leaked secrets. HTTPS is required for deployment.

Items in this list that depend on the alert engine or the AI modules describe the planned design; see [Feature status](#feature-status).

---

## Known limitations

- HTTPS is not configured in local development; it is required for deployment (NFR-01).
- There is no rate limiting on login, on registration with a claim code or on the password confirmation for account deletion. Claim codes are 256-bit random values, so guessing one is not feasible, but requests are not throttled.
- There is no token refresh endpoint. After 30 minutes the mobile app asks the user to sign in again; entering glucose readings and the emergency screen keep working.
- No alert sending exists yet. The emergency screen therefore always says that the parent has not been notified. The recipient rules are implemented (`app/services/alert_routing.py`); any future sender must use them.
- Backend dependencies are not pinned to exact versions.
- A profile without an account (created by a parent, or guardian-managed after a minor deleted their account) cannot get a second parent or a doctor until the child claims it, and its only guardian cannot delete their account until another guardian is linked.
- An adult's profile left after account deletion has no guardian, so it cannot be claimed.
- Several health-log limits are temporary technical limits, not clinical rules: insulin dose maximum and precision, the insulin type list, medication dose units and maximum, meal and activity limits, and the unit mix-up thresholds. They await review by a doctor; see [`docs/backend_auth.md`](docs/backend_auth.md).
- Meals are recorded in carbohydrate grams only; bread units (FR-03) are not implemented.
- In the mobile app only glucose readings work offline. Log entries have no `client_uuid`, so a repeated send could store a dose twice.
- The Kazakh texts and the medical wording of the mobile app have not been reviewed by a doctor yet.

---

## Repository structure

```
├── .github/workflows/ci.yml   # CI: lint, tests, migrations check, secret scan, Docker build, Flutter
├── backend/                   # FastAPI service
│   ├── alembic/               # Migrations (alembic.ini in backend/)
│   ├── app/
│   │   ├── api/               # Routers: auth, users, sharing, children, readings, log entries, admin; access dependencies
│   │   ├── core/              # Settings, database, security, admin bootstrap
│   │   ├── models/            # SQLAlchemy models
│   │   ├── schemas/           # Pydantic request and response models
│   │   ├── services/          # Business logic: auth, profiles, sharing rules, health records, export, deletion, alert routing
│   │   └── ai/                # Placeholder for AI modules (planned)
│   ├── tests/                 # pytest suites (PostgreSQL)
│   ├── Dockerfile
│   ├── main.py
│   └── requirements*.txt
├── mobile/                    # Flutter app
│   ├── lib/                   # core, domain, state, screens, widgets, l10n (RU, KK, EN)
│   ├── test/                  # flutter_test suites
│   └── android/, ios/         # Platform projects
├── ml/                        # Offline ML pipeline: data, src, models, results, tests (placeholders, planned)
├── docs/                      # Project documents and architecture figures
├── diagrams/                  # PlantUML and Mermaid diagram sources
├── config/                    # Placeholder
├── tests/                     # Placeholder for cross-component tests
├── docker-compose.yml         # PostgreSQL 16 and the backend
├── .env.example               # Environment template (placeholder values only)
└── README.md
```

---

## Documentation

| Document | Content |
|---|---|
| [Project proposal](docs/project-proposal.md) | Problem, goals, target users, scope |
| [Evidence of relevance](docs/evidence_of_relevance.md) | Survey and interviews with patients, parents and a GP |
| [Literature review](docs/literature-review.md) | Hypoglycaemia prediction, explainability, AI safety |
| [Existing systems comparison](docs/existing_systems_comparison.md) | Comparison of existing diabetes apps |
| [Technology comparison](docs/technology-comparison.md) | Choice of technologies |
| [Requirements specification](docs/requirements_specification.md) | Functional (FR) and non-functional (NFR) requirements |
| [Architecture](docs/architecture.md) | Components, data model, PatientProfile refactoring status, key scenarios (Figures 1–5) |
| [Backend authentication and roles](docs/backend_auth.md) | Roles, doctor verification, admin bootstrap, profile identity, health data API, export format, account deletion, child profiles, account claiming |
| [UX prototype](docs/ux_prototype.md) | Screens and user flows |
| [Mobile app](mobile/README.md) | First run, structure, safety rules, what waits for the backend |
| [Verification and evaluation plan](docs/verification_and_evaluation_plan.md) | Tests, E2E scenarios, AI evaluation |
| [Project management and risks](docs/project_management_and_risks.md) | Workflow, milestones, dependencies, risks |

---

## Team

| | Aruzhan Toktarbekova | Ainur Boranova |
|---|---|---|
| **Area** | Backend, data and AI | Client applications, reports, testing and documentation |
| **Implementation** | Backend and REST API (FastAPI, PostgreSQL, migrations, authentication, roles, consent and sharing, audit log, health log), alert engine, Docker and CI, risk model, AI coach | Flutter mobile app for patients and parents, doctor panel (Flutter Web), weekly doctor report, trends and bolus calculator (API and UI) |
| **Other** | Supervisor progress report | Client tests, end-to-end scenarios, usability check, README and project documents |
| **YouTrack tasks** | DIP-20, DIP-22 – DIP-26, DIP-32, DIP-34 | DIP-21, DIP-27 – DIP-31, DIP-33 |

**Academic supervisor:** Altynbek Seitenov

---

## Use of AI

AI is part of the product (see [AI methodology](#ai-methodology-research-component)), and AI assistants were also used as tools during development. This section describes the second use.

| Work | Tool | How it was used | How it was checked |
|---|---|---|---|
| Mobile app (DIP-28, DIP-29) | Claude (Anthropic) | Drafting the Flutter code, translations and tests from the YouTrack acceptance criteria, the backend code and the team design | `flutter analyze`, `flutter test`, a run on the iOS simulator against the local backend, CI, pull request review |
| README and project documents (DIP-21) | Claude (Anthropic) | Finding differences between the documents, YouTrack and the code; drafting the updates | Read by the author, pull request review |

Rules:

- The author of a pull request is responsible for its content, whatever tool was used, and must be able to explain it.
- Clinical thresholds come from the ADA Standards of Care, not from an AI assistant.
- No passwords, keys or real patient data are given to AI assistants.

## Project management

- Tasks are tracked in [YouTrack, project DIP](https://diabetes-ai-diploma.youtrack.cloud/projects/DIP). Every task has one assignee.
- Work happens in task branches named after the YouTrack task, and reaches `main` through a reviewed pull request that references the task.
- Commit messages start with the task ID, for example `DIP-11: Add existing systems comparison`.
- Details: [`docs/project_management_and_risks.md`](docs/project_management_and_risks.md).

---

## Timeline

| Date | Milestone |
|---|---|
| 12 Oct 2026 | Draft shown to the academic supervisor |
| 22 Oct 2026 | Meeting with the academic supervisor |
| 24 Oct 2026 | First pre-defense before the committee |
| Dec 2026 | Backend architecture stages 0–6 and the health data API completed; first version of the patient app |
| To be confirmed | Pre-defense 2: core platform (authentication, roles and consent, logging, charts, alerts, parent mode, doctor access, audit log), tests in CI, risk model baselines |
| To be confirmed | Final pre-defense: AI modules integrated, full verification and evaluation |
| To be confirmed | Final defense |
