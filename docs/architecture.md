# Architecture and Diagrams

This section shows how the requirements are turned into a system design. It contains five diagrams: the system context (Figure 1), the use cases (Figure 2), the components (Figure 3, draft), the data model (Figure 4, draft) and the key scenario of a critical low reading (Figure 5). The same identifiers are used everywhere: FR and NFR numbers from the requirements, UC numbers for use cases and E2E numbers from the verification plan. Section 7 checks that every requirement has a use case, a component, data and a test. Editable PlantUML sources and PNG/SVG exports are stored in the diagrams/ folder of the repository.

## 1. Architectural overview

Diabetes AI Assistant is a client–server system. Two clients built from one Flutter code base – the mobile app for patients and parents and the web panel for doctors and administrators – work with one FastAPI backend through a REST API over HTTPS. The backend is a modular monolith: one deployable service divided into core services and AI modules with clear boundaries. All health data is stored in one PostgreSQL database on servers in Kazakhstan. Two external services are used: Firebase Cloud Messaging for push alerts and an LLM provider API for the AI coach. The risk model is trained offline on the CITY dataset (synthetic simglucose data is the fallback if access is late) and deployed as a versioned model file.

*Table 1 – Key architectural decisions*

| ID | Decision | Reason | Requirements |
| --- | --- | --- | --- |
| AD-1 | One backend service with separate modules (modular monolith), run with Docker Compose | A team of two; one deployment and one database are easier to test and maintain; modules can be split later | NFR-11 |
| AD-2 | Access is checked in one place: the API layer checks the JWT, the role and the active consent before any module runs | Health data is sensitive; one check point is easier to test | NFR-03, NFR-04, NFR-05 |
| AD-3 | Critical values are checked twice: on the phone (local rule check) and on the server (alert engine) | The emergency screen must work without internet; parents are notified by the server | FR-05, FR-07, NFR-08 |
| AD-4 | Rules classify each reading; the ML model only predicts bedtime risk | Current values follow clinical thresholds; ML is used where rules are weak (future night lows) | FR-04, FR-14 |
| AD-5 | The AI coach is isolated: input guardrails, anonymiser, RAG, output filter | No names, IDs or glucose history leave the backend; no doses or diagnoses | FR-17, NFR-07 |
| AD-6 | The bolus calculator is a deterministic module outside the AI modules | The dose comes only from the doctor-set ratio and is unit-tested | FR-13 |
| AD-7 | Model training is offline and not deployed | Reproducible evaluation (B0, B1, M1, R1); CITY data is not stored on the production server | FR-14, NFR-06 |
| AD-8 | The guideline index for RAG is a local file index (text fragments, embeddings and source references), loaded into memory by the AI coach | The set of guideline excerpts is small and changes rarely, so an exact search in memory is enough; the evaluation C2 can be repeated on a fixed index version. Details below | FR-17, NFR-07 |
| AD-9 | Scheduled jobs run with APScheduler in a separate single process that uses the backend image | Reminders and the bedtime risk run need only a timer; no message broker has to be deployed. Details below | FR-14, FR-18 |

*Why a file index and not pgvector (AD-8).* pgvector would keep everything in one database, but it needs a different PostgreSQL image than the `postgres:16` used now, a new extension in development, CI and production, and an extra migration. It pays off with a large or often updated collection, or when the search must be combined with patient data. Neither applies here: the index contains only guideline text and never patient data (AD-5). The index is built by a script and is not committed, because guideline texts are protected by copyright; the repository keeps the script and the list of sources. The retrieval code is placed behind one function, so pgvector can replace the file later.

*Why APScheduler and not Celery or cron (AD-9).* Celery needs a broker such as Redis and separate workers, which is too much for two kinds of jobs. System cron works outside the application, so it does not share the settings, the tests and the logs. APScheduler is a Python library and runs the same service code. It runs in its own container with exactly one instance, because a scheduler inside the API process would send a reminder several times if the API had several workers. The reminder table stays the source of truth, and each job records what has been sent, so a restart does not repeat it.

AD-8 and AD-9 are design decisions; the modules are not implemented yet (DIP-32, DIP-34 and the reminders).

## 2. System context diagram
![Figure 1 – System context diagram](images/architecture/figure-1-system-context.png)

*Figure 1 – System context diagram*

Figure 1 shows the system as one box and everything it exchanges with its environment.

- **Patient and parent:** log readings, meals and insulin and receive charts, alerts, the bedtime risk and coach answers. A parent can enter data for a young child.
- **Doctor:** sees a weekly report and an urgent flag, but only after the patient shares an invite code; the panel states that the doctor does not monitor the patient in real time (FR-12).
- **Administrator:** manages users and roles and reviews the audit log, without access to clinical data by default.
- **External services:** Firebase Cloud Messaging receives only the alert type and the recipient token; the LLM provider receives only the anonymised question and guideline excerpts. The CITY dataset is used offline and is not connected at runtime.

## 3. Use case diagram
![Figure 2 – Use case diagram](images/architecture/figure-2-use-case.png)

*Figure 2 – Use case diagram*

Figure 2 shows 19 use cases in four groups. Each use case is labelled with the functional requirements it implements, so every Must requirement appears in at least one use case. The patient is the main actor. The parent shares two logging use cases with the patient (UC-05, UC-06) because in 5 of 20 surveyed families the child does not log data alone. “Send critical alert” (UC-07) and “Show emergency screen” (UC-08) extend “Log glucose reading” only when the value is critical; “Calculate meal bolus” (UC-10) optionally extends meal logging and can itself be extended by food photo recognition (UC-11, Could). Every bedtime risk result includes its reason (UC-14), because a warning without a reason is not allowed (FR-15).

## 4. Component diagram (draft)
![Figure 3 – Component diagram](images/architecture/figure-3-component.png)

*Figure 3 – Component diagram (draft)*

*Table 2 – Components and their responsibilities*

| Component | Responsibility | Requirements | Main data |
| --- | --- | --- | --- |
| Mobile app: UI, local rule check, offline queue | Screens for logging, charts, alerts, coach and sharing; checks thresholds on the phone and shows the emergency screen; keeps readings while offline and syncs later | FR-02, FR-07, FR-10, FR-20, NFR-10 | local store |
| Doctor web panel | Patient list, weekly report with urgent flag, admin console | FR-11, FR-12 | — |
| HTTPS reverse proxy | Ends TLS; plain HTTP is refused or redirected | NFR-01 | — |
| REST API layer | Routers, Pydantic validation, JWT + role + consent check, audit record for every read of another user's data | NFR-03, NFR-05 | audit_log |
| Auth and users | Registration, login, profile, hashed passwords, export and deletion of own data | FR-01, FR-06, FR-21, NFR-02 | user, patient_profile |
| Consent and sharing | Invite codes, links, revoke, parent visibility | FR-08, FR-09, NFR-04 | invite_code, care_link |
| Health log | Readings, meals, insulin, medication, activity, symptoms, context tags; range check and deduplication | FR-02, FR-03, FR-19 | glucose_reading, log_entry |
| Alert engine | Classifies each reading, applies personal thresholds and quiet hours, creates alerts | FR-04, FR-05, FR-06 | alert |
| Notification dispatcher | Sends pushes through FCM, retries, stores delivery status | FR-05, FR-18, NFR-08 | alert_delivery, device_token |
| Scheduler | Reminders and the bedtime risk run | FR-14, FR-18 | reminder |
| Reports and trends | Weekly report, share of readings in range, averages by time of day, repeated lows/highs | FR-11, FR-16 | glucose_reading, log_entry, alert |
| Bolus calculator | Carbohydrates / doctor-set ratio; blocked below 3.9 mmol/L; maximum dose; user confirms | FR-13 | patient_profile, log_entry |
| Risk model service | Builds features from sparse readings, checks data sufficiency, runs the gradient-boosting model, turns SHAP values into a plain-language reason | FR-14, FR-15 | risk_prediction, model file |
| AI coach | Input guardrails, anonymiser, retrieval from ADA guideline index, LLM call, output filter and disclaimer | FR-17, NFR-07 | guideline index |
| Food recognition (optional) | Estimates carbohydrates from a photo; the user confirms the value | FR-22 | log_entry |
| Training pipeline (offline) | CITY → sparse meter sampling → training and evaluation of B0, B1, M1, R1 → model file | FR-14 | model file |

Bedtime risk flow: when the patient logs a bedtime reading (or at the bedtime set in the profile), the scheduler calls the risk model service. The service checks that there are enough recent readings (otherwise it returns “Not enough data”), builds the features, runs the model, keeps the top SHAP factors and saves the result with the model version. A high risk is shown to the patient with its reason and, if the parent link allows alerts, sent to the parent.

## 5. Data model (draft)

![Figure 4 – Data model](images/architecture/figure-4-data-model.png)

*Figure 4 – Data model (draft)*

- **Patient profile:** Medical data belongs to patient_profile, not to the login account. The profile has its own id. user_id links it to the account that owns it and may be empty: a child under 11 has a profile without an account, created and managed by a parent (Stage 5). The parent may give the profile an optional display name so that several children can be told apart. Age 11 is a product milestone for when a child may hold their own account, not a confirmed legal age of consent; the legal-consent rule is kept configurable and is subject to separate legal review in Kazakhstan.
- **Moving to an own account (Stage 6):** the primary parent (or, for a guardian-managed profile, a guardian with full access) issues a one-time claim code and gives it to the child, who registers a new patient account with it. The new account becomes the owner of the existing profile: the profile id never changes, no second profile is created, and parent links stay as they were. Claiming works only through a new registration; existing accounts never merge profiles or change role. The minimum claim age (11 by default) is a configurable product rule, not a legal threshold; age and consent rules need confirmation by the supervisor and legal review in Kazakhstan. While the patient is a minor they cannot remove their last guardian, but can switch them to alerts only (product safety policy pending supervisor, medical and legal review).
- **Who entered the data (DIP-25):** the patient, or a parent with an active full-access care link and legal-representative consent while the patient is a minor, may create, change and delete glucose readings and log entries. Doctors are read-only. Readings and log entries record created_by_id, updated_at, deleted_at and deleted_by_id, so entries made by the patient can be told apart from entries made by a parent. Rows written before DIP-25 have no recorded author. Reminders do not yet record an author.
- **Health records and their history (DIP-25):** six categories are stored: glucose readings (glucose_reading) and meal, insulin, activity, symptom and medication entries (log_entry, with a per-kind details document in JSONB). Deleting a record is a soft delete: the row is kept, hidden from the API and exported. Every create, change and delete appends a full before/after snapshot to health_record_revision and writes a metadata-only audit row, in the same transaction as the change; if either fails, nothing is saved. health_record_revision is append-only, like audit_log, and its snapshots never appear in audit rows, admin views or logs.
- **Deleting an account:** the user must re-enter their current password. The user row is not deleted: it becomes an anonymised placeholder (email replaced, password removed, deleted_at set), so audit authorship, care-link history and alert-delivery history keep a valid reference. The profile and the whole medical history are kept and profile.user_id is set to NULL. Device tokens are deleted; unused invitations are expired, and their rows are kept. Revoked care links keep their rows. The operation is written to audit_log as new rows (account.deleted, sharing.revoked, profile.detached); existing audit rows are never changed. AI coach history, once that module stores it, is removed with the account.
  - *Adult patient:* every care link is revoked, so parents and doctors lose access on their next request and the profile receives no alerts. Without a guardian nobody can issue a claim code, so the profile cannot be claimed.
  - *Minor patient* (under 18, or no date of birth recorded): parents with an active link and legal consent keep access and alerts; the profile becomes guardian-managed. Other parent links and all doctor links are revoked.
  - *Parent or doctor:* only their own links are revoked; children's profiles, records and other members' links are untouched.
  - *Refusals (HTTP 409, nothing changes):* deleting the last guardian of a profile without an account, also when they try to revoke that link; deleting the last active administrator. Concurrent requests are serialised by locking the affected profile rows, so two parents cannot both leave at once.
- **Consent:** A parent or doctor is linked to a patient through care_link. Every request for patient data checks that an active link exists; revoking sets status = revoked, so access stops on the next request (NFR-04, E2E-4).
- **Readings:** Values are stored in mmol/L (two decimals); a value sent in mg/dL is converted with 18.0182 mg/dL per mmol/L. Values outside 1.1–33.3 mmol/L and probable unit mix-ups are refused, not saved. client_uuid prevents double counting when the offline queue resends a reading: an identical resend returns the existing reading, a different payload with the same client_uuid is refused. Log entries have no such key.
- **Explainability:** risk_prediction stores the result, top factors and model version, so any warning can be explained and traced to the model that produced it (FR-15).
- **Audit:** audit_log is append-only: records are added and never changed (NFR-05).

*Table 2a – PatientProfile refactoring status*

| Stage | Change | Status |
| --- | --- | --- |
| 1 | patient_profile gets its own id; user_id becomes nullable and unique; created_by_id added (migration b3e8d5f0c1a7). Existing profiles keep their identifier: their new id equals their old user_id. Application code never assumes that the two are equal | Done (applied to dev database) |
| 2 | Access checks, sharing, export and registration work with profile ids. One module (app/services/patient_profiles.py) translates a profile to the value still stored in patient_id columns | Done (code only, no migration) |
| 3 | glucose_reading, log_entry, risk_prediction, reminder, care_link and invite_code reference patient_profile.id through profile_id (migration c5f1a9e2d7b3). care_link.member_id stays a user id. created_by_id on entries is added together with the health-log creation APIs | Done (applied to dev database) |
| 4 | Account deletion keeps the profile and medical history (rules above). The user row becomes an anonymised placeholder; foreign keys to user and to patient_profile change to ON DELETE RESTRICT, so no hard delete can remove history (migration d9e4b7a2c6f8) | Done (applied to dev database) |
| 5 | Parent-created child profiles without an account (user_id NULL, created_by_id = the parent), optional display_name (migration e7a3c9d2b5f1), /api/v1/children endpoints. Only the creating parent with an active consented link (the primary parent) edits the profile; other linked parents never gain that right. Rules in docs/backend_auth.md | Done (applied to dev database) |
| 6 | Patient account claiming: a one-time claim code (only its SHA-256 hash stored, table profile_claim_code, migration f2b8d4e6a1c3) lets a child register a new account that owns the existing profile; minors cannot remove their last guardian. Rules in docs/backend_auth.md | Done (applied to dev database) |

With migration c5f1a9e2d7b3, medical records, reminders, care links and invites reference the profile through profile_id. With migration d9e4b7a2c6f8, account deletion keeps the profile and records, and the database refuses (RESTRICT) any hard delete of an account or profile that still has history. API paths such as /patients/{patient_id} stay unchanged for backward compatibility and take a profile id.

*Table 2b – Health data API status (DIP-25)*

| Part | Change | Status |
| --- | --- | --- |
| Database foundation | Author, update and soft-delete columns on glucose_reading and log_entry; append-only health_record_revision (migration a4c7e9b2d1f5); log_entry.details converted from JSON to JSONB without data change (migration b6d2f8a1c9e4) | Done (applied to dev database after a verified backup) |
| Authorization and revisions | Separate read and write checks (require_access, require_health_write); one service (app/services/health_records.py) writes the record, the revision and the audit row atomically | Done |
| Glucose readings API | Create, list, read, change and soft-delete; mmol/L storage, mg/dL conversion, range and unit mix-up checks, idempotent resend by client_uuid | Done |
| Log entries API | Meal, insulin, activity, symptom and medication entries with a schema per kind; filters by kind and time | Done |
| Data export 1.3 | Authors, update and soft-delete metadata, and the revision history of the user's own profile | Done |

Endpoints, access rules, field schemas and the status of each validation limit are listed in docs/backend_auth.md. DIP-25 does not include the bolus calculator, reading classification and alerts (DIP-26), push notifications (FCM), AI or ML modules, CGM synchronisation or food photo recognition.

Alert routing is defined in one function, alert_recipients() in app/services/alert_routing.py. Recipients are the profile's owner (if the account is active) and parents with an active link that meets the consent rule. Deleted accounts, revoked links and doctors (FR-12) are never recipients. The future alert dispatcher must take its recipients only from this function, at send time.

### Implementation status of the clients

*Table 2c – Mobile app status (DIP-28, DIP-29)*

| Part | Where | Status |
| --- | --- | --- |
| Units, input check, classification, trends | mobile/lib/domain/ | Done |
| Encrypted local storage and offline queue for glucose readings, resend by client_uuid | mobile/lib/core/, mobile/lib/state/ | Done |
| Screens: sign-in, onboarding, home, new entry, emergency, diary, trends, access and consent, profile (RU, KK, EN) | mobile/lib/screens/ | Done |
| Offline queue for meals, insulin and other log entries | — | Not possible yet: log entries have no client_uuid |
| Automatic token refresh | — | Waits for an endpoint (DIP-23) |
| Push alerts, delivery status, parent view | — | Planned (DIP-26, DIP-30) |
| Doctor web panel | — | Planned (DIP-33) |

The local rule check opens the emergency screen before the reading is saved or sent. The limit of 3.0 mmol/L is fixed: personal thresholds do not change it, and the lower personal limit cannot be set below 3.9 mmol/L.

## 6. Key scenario: critical low reading at bedtime
![Figure 5 – Sequence diagram for a critical low reading](images/architecture/figure-5-sequence-critical-low.png)

*Figure 5 – Sequence diagram for a critical low reading (E2E-3)*

Figure 5 follows scenario E2E-3 and shows how the components work together. The phone shows the emergency screen first, even without internet (steps 1–3). The server then validates and saves the reading, the alert engine ignores quiet hours for an urgent low, finds the parents with an active link and the dispatcher sends the push (steps 4–15). If the push fails, the patient sees “Parent not yet notified” (steps 16–17). The doctor sees the urgent flag later in the weekly report, and this access is written to the audit log (steps 20–24).

## 7. Alignment of requirements, components, data and scenarios

Table 3 traces each functional requirement through the diagrams to its test. Table 4 shows which part of the architecture implements each Must non-functional requirement.

*Table 3 – Traceability of functional requirements*

| FR | Use case | Component | Data | Verified by |
| --- | --- | --- | --- | --- |
| FR-01 | UC-01 | Auth and users | user, patient_profile | E2E-1 |
| FR-02 | UC-05 | Health log | glucose_reading | E2E-2 |
| FR-03 | UC-06 | Health log | log_entry | Unit, API tests |
| FR-04 | UC-05 | Alert engine, local rule check | glucose_reading.level | Unit tests, E2E-2 |
| FR-05 | UC-07 | Alert engine, consent, dispatcher | alert, alert_delivery, care_link | E2E-3, delivery tests |
| FR-06 | UC-09 | Auth and users, alert engine | patient_profile | Unit tests |
| FR-07 | UC-08 | Mobile: local rule check | on device | E2E-3 |
| FR-08 | UC-02, UC-03 | Consent and sharing | invite_code, care_link | E2E-1, E2E-4 |
| FR-09 | UC-02 | Consent and sharing | care_link.visibility | Access tests |
| FR-10 | UC-16, UC-05 | Mobile UI, health log | glucose_reading | E2E-2, E2E-3 |
| FR-11 | UC-17 | Reports and trends, web panel | glucose_reading, log_entry, alert | API tests, E2E |
| FR-12 | UC-17 | Doctor web panel | — | Manual check |
| FR-13 | UC-10 | Bolus calculator | patient_profile, log_entry | Unit tests |
| FR-14 | UC-13 | Scheduler, risk model service | risk_prediction | Eval. 3.1, E2E-6 |
| FR-15 | UC-14 | Risk model service | risk_prediction.top_factors | Eval. 3.1 |
| FR-16 | UC-12 | Reports and trends | glucose_reading | Eval. 3.2 |
| FR-17 | UC-15 | AI coach | guideline index | Eval. 3.3, E2E-5 |
| FR-18 | UC-09 | Scheduler, dispatcher | reminder | Unit tests |
| FR-19 | UC-05 | Health log | glucose_reading.context | Unit tests |
| FR-20 | UC-01 | Mobile UI | user.language | Usability test |
| FR-21 | UC-04 | Auth and users, audit log | all patient tables, audit_log | API tests |
| FR-22 | UC-11 | Food recognition | log_entry | Eval. 3.4 |

*Table 4 – Must non-functional requirements in the architecture*

| NFR | Where it is implemented | Verified by |
| --- | --- | --- |
| NFR-01 HTTPS only | HTTPS reverse proxy (TLS 1.2+) | Integration test |
| NFR-02 Password hashing | Auth and users; user.password_hash | Unit test, DB inspection |
| NFR-03 Role-based access | REST API layer: JWT + role check for every request | Access control tests |
| NFR-04 Grant and revoke consent | Consent and sharing; care_link.status checked on every request | E2E-1, E2E-4 |
| NFR-05 Audit log | REST API layer writes audit_log; append-only table | API tests, E2E-4 |
| NFR-06 No secrets or real data | Training pipeline and datasets kept outside the repository; secrets in environment variables | Security checks in CI |
| NFR-07 No doses or diagnoses from AI | AI coach guardrails and output filter; bolus calculator separate from AI | AI safety set (3.3) |
| NFR-08 Fast critical alerts | Local rule check, alert engine, dispatcher with retries | Alert delivery tests |

## 8. Open points for pre-defense 2

- **Decided for pre-defense 2:** the guideline index for RAG is a file index (AD-8), and scheduled jobs run with APScheduler (AD-9).
- **To confirm with a doctor (health log limits):** the DIP-25 API uses temporary technical limits that are not clinical rules: insulin dose maximum (1000 units) and precision (none), the list of insulin types, medication dose units (free text) and maximum, meal and activity limits, and the thresholds of the glucose unit mix-up check. Bread units (FR-03) are not implemented; meals are recorded in carbohydrate grams. The full list is in docs/backend_auth.md.
- **Future requirement – permanent erasure of medical history:** not implemented. Account deletion keeps the profile and the history, so a request to erase health data completely cannot yet be fulfilled. Before it is built, it needs a legal review of Kazakhstan's personal-data and medical-record retention rules: which records must be kept and for how long, and who may authorise erasure. It also needs an admin-only, audited process that keeps the audit trail of the erasure itself.
- **Out of scope for the MVP:** glucometer and CGM synchronisation (future development; manual glucose entry stays in scope). The AI coach remains in the MVP.
- **To add:** a deployment diagram (Docker Compose services) after the first deployment; the component diagram is updated as modules are implemented.
