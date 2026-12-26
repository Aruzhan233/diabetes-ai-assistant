# Project Management and Risks

This section shows how the work is organised and traced: the Git repository, the YouTrack project, who is responsible for what, the milestones, the dependencies on other people and services, and the main risks with their mitigation. It extends Tables 3 and 4 of the Project Proposal; the same milestones and risks are used.

## 1. Repository and task tracking

**GitHub repository:** [Aruzhan233/diabetes-ai-assistant](https://github.com/Aruzhan233/diabetes-ai-assistant)

**YouTrack project (key DIP):** [diabetes-ai-diploma.youtrack.cloud](https://diabetes-ai-diploma.youtrack.cloud)  

*Table 1 – Repository structure*

| Folder | Content |
| --- | --- |
| docs/ | Proposal, evidence of relevance, literature review, comparisons, requirements, verification plan, this section |
| diagrams/ | PlantUML and Mermaid sources; PNG exports of Figures 1–5 are in docs/images/architecture/ |
| mobile/ | Flutter app for patient and parent with its tests; the doctor web panel (Flutter Web) is planned here |
| backend/ | FastAPI service: API layer, core services, AI modules (planned); Alembic migrations; pytest suites in backend/tests/ |
| ml/ | Offline training pipeline (planned): data download scripts (no data), sparse sampling, training, evaluation |
| tests/ | Placeholder for tests across components |
| .github/workflows/ | CI: tests, coverage report, secret scanning on every pull request |
| root | README.md, .gitignore, .env.example with placeholder values, docker-compose.yml |

Rules of work, followed from the start of the project:

- **Branches:** main is the reviewed baseline and is protected; work is done in task branches named after the YouTrack task, for example DIP-23-database-schema.
- **Commits:** each commit is one coherent change and starts with the task ID, for example “DIP-23: Add initial database schema and ER diagram”. Each student commits from her own GitHub account.
- **Pull requests:** every change reaches main through a pull request that references the YouTrack task, explains the change and how it was checked; the other team member reviews it before merging.
- **YouTrack tasks:** each task has an assignee, an expected outcome, acceptance criteria, a deadline and a priority (Must / Should / Could, as in the requirements). Its status goes Open → In progress → Review → Done, and Done is set only when the acceptance criteria are met and the pull request link is added to the task.
- **Tags:** the exact version submitted for each stage is tagged pre-defense-1, pre-defense-2 and final-pre-defense; tags are never moved.
- **Confidential data:** no passwords, API keys, real patient data or restricted datasets are committed (NFR-06); secret scanning runs in CI.

## 2. Allocation of responsibilities

Each student owns one part of the system and presents it at the defence. The split is visible in YouTrack (assignee of each task), in GitHub (commits and pull requests in her own modules) and in the documents.

*Table 2 – Responsibilities of the team members*

|   | Aruzhan Toktarbekova | Ainur Boranova |
| --- | --- | --- |
| Area | Backend, data and AI | Client applications, reports, testing and documentation |
| Components | FastAPI: authentication, roles, invite codes, consent, audit log, health log, alert engine, notification dispatcher; database and migrations; Docker and CI; risk model and its offline pipeline; AI coach with guardrails and RAG | Flutter mobile app for patients and parents; doctor web panel (Flutter Web); weekly doctor report, trends and bolus calculator (API and UI); push notifications in the app |
| Technologies | FastAPI, PostgreSQL, SQLAlchemy, JWT, FCM, Docker; pandas, scikit-learn, XGBoost / LightGBM, SHAP, LLM API | Dart, Flutter, Flutter Web, FCM; FastAPI for the report module |
| Requirements | FR-05, FR-14, FR-15, FR-17; NFR-01–NFR-09, NFR-11; the server side of FR-01–FR-10, FR-19 and FR-21 | FR-11–FR-13, FR-16, FR-20; NFR-10, NFR-12; the client side of FR-01–FR-10, FR-19 and FR-21 |
| Documents | Supervisor progress report; backend and data model documentation; AI evaluation | README, synchronisation of the project documents, test scripts and usability report |
| YouTrack tasks | DIP-20, DIP-22 – DIP-26, DIP-32, DIP-34 | DIP-21, DIP-27 – DIP-31, DIP-33 |

The split was changed for pre-defense 2 (December 2026). At pre-defense 1 Aruzhan was responsible for the whole platform and Ainur for AI and data; the documents of that stage were written under the earlier split.

Done together: interviews and the survey, the API contract between the backend and the risk model service, assembly of the documents and slides, and review of each other’s pull requests and sections.

## 3. Milestones and plan

*Table 3 – Milestones*

| Milestone | Date | Deliverables | Tag |
| --- | --- | --- | --- |
| Pre-defense 1 | 24 Oct 2026 | Proposal, evidence of relevance, literature review, system and technology comparisons, requirements, architecture and diagrams, UX prototype, verification plan, this section; repository and YouTrack set up | pre-defense-1 |
| Pre-defense 2 | [date] | Core platform (all Must FR of the platform): authentication, roles and consent, logging, charts, alerts, parent mode, doctor access, audit log; tests in CI; risk model baselines B0 and B1 on CITY | pre-defense-2 |
| Final pre-defense | [date] | AI modules integrated (risk model M1, trends, AI coach); full verification and evaluation against baselines; usability and load tests; final documentation | final-pre-defense |
| Final defense | [date] | Presentation and demonstration of the completed system | — |

The two-week sprint plan from pre-defense 1 was replaced by the YouTrack tasks DIP-20 – DIP-34. Current statuses are in [YouTrack](https://diabetes-ai-diploma.youtrack.cloud/projects/DIP).

*Table 4 – Tasks for pre-defense 2 (status on 26 December 2026)*

| Task | Content | Assignee | Status |
| --- | --- | --- | --- |
| DIP-22 | Backend skeleton, Docker Compose, database schema, CI | Aruzhan | Merged |
| DIP-23 | Authentication and users | Aruzhan | Merged; token refresh is not implemented |
| DIP-24 | Consent and sharing, audit log, child profiles | Aruzhan | Merged |
| DIP-25 | Health data API | Aruzhan | Merged |
| DIP-26 | Alert engine and notification dispatcher | Aruzhan | Not merged yet |
| DIP-32 | Risk pipeline and endpoint stub | Aruzhan | Not merged yet |
| DIP-34 | AI coach safety skeleton | Aruzhan | Not merged yet |
| DIP-20 | Progress report for the supervisor | Aruzhan | See YouTrack |
| DIP-21 | README and synchronisation of the documents | Ainur | In review |
| DIP-28 | Mobile app: sign-in, onboarding, home, settings, emergency screen | Ainur | In review |
| DIP-29 | Mobile app: diary, trends, access and consent | Ainur | In review |
| DIP-27 | Weekly doctor report and bolus calculator | Ainur | Planned |
| DIP-30 | Parent view and push notifications | Ainur | Planned; push needs DIP-26 |
| DIP-31 | Client tests, end-to-end scenarios, usability check | Ainur | Unit and widget tests exist; the rest is planned |
| DIP-33 | Doctor web panel | Ainur | Planned |

## 4. Dependencies

*Table 5 – Dependencies*

| Dependency | Needed for | Status | If it is late or unavailable |
| --- | --- | --- | --- |
| CITY dataset (Jaeb Center), data-use terms | Training and evaluation of the risk model (FR-14) | Requested | Start on simglucose synthetic data; report the limitation |
| Endocrinologist interview and review | Thresholds, bolus calculator (FR-13), alert wording | Planned | Review by the general practitioner and the supervisor; bolus calculator stays “Should” |
| General practitioner feedback | Mockups, sample weekly report, SHAP plausibility check | Agreed | Supervisor review only; stated as a limitation |
| LLM provider API (access and cost) | AI coach (FR-17) | Not started | Self-hosted open model or rule-based FAQ bot (fallback in the technology comparison) |
| Firebase Cloud Messaging | Push alerts to parents (FR-05, NFR-08) | Not started | Local notifications on the patient’s phone always work; parent sees alerts on the next sync |
| Server in Kazakhstan for deployment | Hosting of health data | Not started | Demonstration on a local Docker deployment with synthetic data only |
| Internal: API contract backend ↔ risk model service | Integration of the AI modules | Planned (DIP-32) | Backend uses a stub that returns “Not enough data” |
| Internal: database schema → health log → alert engine → reports | Order of platform work | Schema and health log done; alert engine (DIP-26) and reports (DIP-27) next | Tasks are ordered in YouTrack with “depends on” links |

## 5. Risks

Probability (P) and impact (I) are rated High / Medium / Low. Each risk has an owner who watches its early sign and starts the mitigation. The risk list is reviewed at every supervisor meeting.

*Table 6 – Risk register*

| ID | Risk | P | I | Mitigation | Owner |
| --- | --- | --- | --- | --- | --- |
| R1 | Medical harm from incorrect AI advice | M | H | Recommendation-only AI; no doses or diagnoses; bolus calculator is a deterministic formula with doctor-set ratio, low-glucose block and maximum dose; AI safety test set with 100% pass | Aruzhan |
| R2 | Leak of sensitive health data | L | H | Role-based access, consent and revoke, audit log, HTTPS, hashed passwords; no identifiers or glucose history sent to the LLM; data on servers in Kazakhstan; no real data in the repository | Aruzhan |
| R3 | The ML model does not beat the rule baseline | M | M | Fixed evaluation protocol and baselines; the result is reported honestly – it is also a valid finding; the app keeps the rule-based alerts | Aruzhan |
| R4 | No or late access to CITY data | M | H | Request sent early; synthetic simglucose data as fallback; evaluation code prepared in advance | Aruzhan |
| R5 | Not enough time for all features | H | M | Must / Should / Could priorities; Must features first; food recognition is optional; scope reviewed at each milestone | Both |
| R6 | Critical alerts are not delivered (no internet, push failure) | M | H | Local alert on the phone without internet; retries and delivery status; “Parent not yet notified” shown; delivery tests (NFR-08) | Aruzhan |
| R7 | Integration problems between the backend and the AI modules | M | M | API contract agreed before integration; stub service (DIP-32); integration tests in CI | Both |
| R8 | One team member is unavailable for some time | L | M | Code review of every pull request and shared documents, so each student knows the other’s part | Both |
| R9 | Regulatory classification as a medical device | L | M | Positioned as an informational research prototype; disclaimer in the app; no clinical use without certification | Both |
| R10 | Doctors and parents do not trust or use the app | M | M | Reasons shown for every warning; mockups reviewed by the doctor; usability test with 5 participants; Kazakh and Russian interface | Ainur |

## 6. Next steps to pre-defense 2

- **Both:** set the date of pre-defense 2 in Table 3; review each other's pull requests.
- **Aruzhan:** alert engine (DIP-26), risk endpoint stub (DIP-32), token refresh, visibility choice when an invite is created.
- **Ainur:** parent view (DIP-30), doctor report (DIP-27), doctor web panel (DIP-33), end-to-end scenarios (DIP-31).
- **Both:** arrange the endocrinologist interview and send the app screens and the emergency wording for review.
