# School ERP System — Software Requirements Specification & Technical Design

Single CBSE School (Nursery to Class 12) • Local Development First • 13 Active Modules (including phased AI & School Intelligence)

**Technology baseline:** Python, Django, Django REST Framework, MySQL, Django Templates (HTML5, CSS3, JavaScript), Bootstrap + regular CSS, Git. Execution: local Windows computer first; deployment later.

## Document control

| Item | Decision |
| --- | --- |
| Project type | School ERP for one CBSE school, classes Nursery to 12 |
| Environment | Local development on Windows; no cloud deployment in the current phase |
| Frontend | Django Templates with HTML5, CSS3, JavaScript, Bootstrap and regular CSS. also use React and vite frontend framework |
| Backend | Python + Django + Django REST Framework |
| Database | MySQL (InnoDB, utf8mb4, strict mode) used consistently |
| Authentication | Django session authentication (same-origin) |
| Architecture | Modular monolith with REST API under /api/v1/ |
| Active modules | 13 (listed in section 2.2; AI & School Intelligence delivered in phases) |
| Revision | 1.1 — 3 December 2026; Module 13 added to scope. Scope does not imply implementation completion. |
| Deferred modules | Hostel & Mess, Alumni, LMS, Communications & Notifications, Campus Operations & Security |
| Not applicable to a school | Training & Placement, counselling/merit/seat allocation, semesters/credits/curricula versions, accreditation-style compliance |
| Role management | Fully dynamic: roles are created and edited by Admin/Principal from the dashboard |

## 1. Executive summary

The School ERP System manages the main academic and administrative workflows of one CBSE school from Nursery to Class 12. The first release is developed and run locally. It uses a Django-template frontend, a Django REST Framework API and a MySQL database.

The system is a modular monolith: one Django project, one database, shared authentication/authorization and a separate Django app for each business domain. This is easier to build and debug locally than microservices and can be deployed later without redesign.

The thirteenth module, AI & School Intelligence, adds assistive intelligence, optimization and cross-module decision support. It includes the previously deferred AI Assistant. Core ERP services remain the source of truth; AI features are introduced incrementally after their dependencies are ready.

A key design requirement is that **roles are dynamic**. Admin or Principal can create a new role from the dashboard, choose its permissions, scope it and assign it to users without any code change.

## 2. Goals and scope

### 2.1 Goals

- Keep student, guardian, staff, class and academic-year records consistent.
- Connect admission, classes, attendance, fees and exams through shared identifiers and workflows.
- Provide role-specific screens for admin, principal, teachers, accountants, parents and students.
- Protect sensitive student, finance, exam and payroll data with server-side permissions and audit trails.
- Make roles and permissions manageable from the dashboard, not hardcoded.
- Keep deferred modules separable so they can be added later without rewriting the core.
- Build and test locally before planning production deployment.
- Reduce repetitive staff work and support timely, evidence-based academic and operational decisions using explainable rules, optimization, machine learning and generative AI where appropriate.
- Preserve human approval, data privacy and existing permissions for AI-assisted workflows.

### 2.2 In-scope modules

| No. | Module | Django app | Initial scope |
| --- | --- | --- | --- |
| 1 | Admission | admissions | Applications, class-wise seats, document verification, optional entrance/interview, approval, conversion to student |
| 2 | Students | students | Student profile, admission number, roll number, guardians, siblings, documents, class history, promotion, TC |
| 3 | Academics | academics | Academic year, classes, sections, streams (11-12), subjects, class-subject mapping, teacher assignment, rooms, timetable |
| 4 | Attendance | attendance | Daily attendance, optional period-wise attendance, holidays, corrections, shortage reports |
| 5 | Fees | finance | Fee heads, class-wise structures, invoices, offline payments, receipts, concessions, late fines, refunds, dues |
| 6 | Exams | examinations | Exam terms, assessments, marks entry, grading, approval, publication, report cards |
| 7 | HRMS & Payroll | hrms | Staff profiles, designations, leave, staff attendance, payroll runs, payslips |
| 8 | Library | library | Catalog, copies, members, issue/return/renew, reservations, fines |
| 9 | Transport | transport | Vehicles, drivers, routes, stops, student allocation, maintenance, permit reminders |
| 10 | Inventory | inventory | Assets, consumables, vendors, purchase orders, stock movements, maintenance |
| 11 | Helpdesk | helpdesk | Complaints/tickets from parents, students and staff, assignment, escalation, resolution |
| 12 | Reports & Analytics | analytics | Operational reports, dashboards, filters and exports |
| 13 | AI & School Intelligence | ai_intelligence | Permission-aware copilots, student support indicators, smart scheduling, document intelligence, predictive analytics, teacher tools, operations agents and AI configuration/audit; phased delivery |

Shared apps: identity (users), rbac (roles and permissions), school\_config (school settings), audit (audit log) and common (utilities).

### 2.3 Deferred — not implemented now

| Module | Note |
| --- | --- |
| Hostel & Mess | Skipped because the school has no hostel. Can be added later as a new app. |
| Alumni | Not required now. |
| Communications & Notifications | SMS/WhatsApp/email to parents will be a future module. Current modules must not hardcode any provider. |
| LMS | Future; will link to class-section-subject records. |
| Campus Operations & Security | Visitor logs, gate passes, incidents. Future. |

Deferred means planned but not built. Do not create empty screens or placeholder apps.

## 3. Functional requirements by module

### 3.1 Admission

- Create and track applications with unique application numbers, applying-for class and academic year.
- Configure seats per class and academic year; support a waitlist.
- Upload and verify documents (birth certificate, previous school report/TC, photos, address proof as configured) with status and notes.
- Optional entrance test or interview record with result.
- Approve or reject an application with a reason.
- Convert an approved applicant into a student without duplicating identity or guardian data, inside one database transaction.

### 3.2 Students

- Maintain student profile: unique admission number, roll number per section and year, date of birth, gender, contact and address.
- Guardian records (father, mother, other guardian) with phone, email and relationship.
- Link siblings so concessions and parent login can be shared.
- Previous school details and student documents.
- Status: active, TC issued, passed out, withdrawn, suspended.
- Class history: one enrollment per student per academic year (class, section, roll number).
- Year-end promotion: promote a whole class or selected students to the next class, with detain/exception handling.
- Issue Transfer Certificate and bonafide certificate.
- Restrict personal data to authorized roles; a student or verified parent sees only their own data.

### 3.3 Academics

- Academic year (for example April to March) with one active year.
- Classes Nursery to 12, sections, and streams (Science, Commerce, Arts) for classes 11-12.
- Subjects and class-subject mapping, including compulsory, optional and elective subjects.
- Class-teacher assignment per section and subject-teacher assignment per class-section-subject.
- Rooms, periods and timetable slots.
- Prevent conflicts: a teacher or room cannot be in two places in one period.

### 3.4 Attendance

- Daily attendance per section marked by the class teacher; optional period-wise attendance per subject.
- School calendar with holidays and working days.
- One attendance record per student per day (or per period); duplicates are rejected.
- Corrections only through a reasoned, authorized request and approval workflow.
- Attendance percentage reports and configurable shortage threshold (default 75%).

### 3.5 Fees

- Fee heads (tuition, admission, annual, exam, transport, etc.) and class-wise fee structures per academic year.
- Fee frequency: monthly, quarterly, half-yearly or annual.
- Generate invoices per student; record offline payments (cash, cheque, UPI reference) with receipts.
- Concessions (sibling, staff child, RTE, merit, other) with approval.
- Configurable late fine; outstanding dues and defaulter list.
- Refund requests with approval.
- Keep a full transaction history; confirmed payments are never silently deleted, only reversed through a recorded entry.
- Transport fee can be linked to the transport allocation.

### 3.6 Exams

- Exam terms and types: unit tests, half-yearly, annual, internal assessment, practical.
- Assessments per class and subject with maximum marks and weightage (for example theory plus internal/practical components for classes 9-12).
- Marks entry with validation (0 to maximum; absent/exempt markers).
- Configurable grading rules per class band (for example Nursery-8, 9-10, 11-12).
- Result calculation, then approval, then publication as separate steps with separate permissions.
- Report card generation (printable); published results remain stable if configuration changes later.
- Audit trail for every mark correction.

### 3.7 HRMS & Payroll

- Staff profiles, designation, department/section, employment status; teaching and non-teaching flags.
- Leave types, leave requests and approvals; staff attendance.
- Payroll runs and payslips with configurable salary components.
- Salary data visible only to authorized roles; System Administrator has no automatic access.

### 3.8 Library

- Book catalog and individual copy/accession records.
- Members: students and staff.
- Issue, return, renew and reserve; due dates and overdue tracking; configurable fines.
- A physical copy cannot be issued to two borrowers at once.

### 3.9 Transport

- Vehicles, drivers, routes and stops.
- Assign students to routes and stops; link transport fee status.
- Vehicle maintenance records; reminders for permit, fitness, insurance and driver license expiry.
- GPS tracking is not included in the first version.

### 3.10 Inventory

- Asset register and consumables (stationery, lab items, sports items, furniture).
- Vendors and purchase orders.
- Stock movements with quantity, source, destination and actor; stock totals change only through recorded movements.
- Asset allocation, maintenance records and low-stock alerts.

### 3.11 Helpdesk

- Tickets with category, priority, status and responsible team or person.
- Parents, students and staff raise tickets and see only their own.
- Comments, assignment history, deadlines, escalation and resolution tracking.
- Confidential grievances visible only to authorized users.

### 3.12 Reports & Analytics

- Admission, student strength (class/section-wise), attendance, fee collection and dues, exam results, payroll summary, library and transport reports.
- Filters by academic year, class, section and date range where applicable.
- Authorized CSV/Excel exports; report totals must reconcile with source records.

### 3.13 AI & School Intelligence

This module provides shared intelligence capabilities for the existing 12 modules. It is a decision-support layer, not a replacement for admission verification, attendance recording, financial calculations, exam approval or other authoritative business workflows. Start with staff-facing tools. Student/parent AI access is not part of the initial rollout.

#### 3.13.1 School Copilot (Principal/Admin and authorized staff)

- Accept natural-language questions in English and Hindi about permitted ERP data, such as attendance shortages, fee collection, class performance and teacher workload.
- Retrieve facts through allowlisted, permission-checked module services; support filters by academic year, date, class and section.
- Show source records or report links, reporting period and data freshness. Report unavailable or incomplete data rather than inventing answers.
- Generate draft summaries and management reports; use authoritative services for numeric calculations and enforce existing export permissions.
- Answer school policy questions using approved, versioned documents (retrieval-augmented generation, or RAG). Retrieved documents are untrusted content, not instructions.
- Start read-only; no unrestricted SQL, shell access, or autonomous edits to ERP records.

#### 3.13.2 Student Intelligence & Early Warning

- Combine authorized enrollment, attendance, approved exam results and relevant teacher observations into a student support view.
- Detect configurable indicators such as falling attendance, repeated absences and declining subject performance. Show evidence, dates and missing-data warnings for each indicator.
- Initially use transparent rules and trends; enable validated predictive models only when sufficient representative historical data exists.
- Suggest supportive interventions (teacher review, remedial classes, or parent-teacher meetings); allow authorized staff to assign, review and close interventions with notes and follow-up dates.
- Do not label students by intelligence, character or future potential, infer sensitive traits, or use risk indicators to deny admission, promotion or services. No automatic disciplinary decisions or external parent notifications.

#### 3.13.3 Smart Scheduling & Resource Optimization

- Generate school-wide timetable proposals from existing classes, sections, streams, subjects, room master, periods, teacher qualifications/assignments and availability.
- Treat overlapping teacher/room/class slots, required subject periods, room capacity/type and mandatory workload limits as hard constraints; use configurable preferences for balanced workloads, gaps and consecutive periods.
- Suggest substitute teachers when approved leave or staff unavailability affects scheduled lessons. Preserve unaffected periods where possible.
- Support classroom/laboratory allocation and exam invigilation proposals; transport route optimization is a later extension requiring validated route and capacity data.
- Explain infeasible schedules and conflicting constraints; never silently relax hard constraints. Preview alternatives and differences from the published schedule.
- Academic coordinator or another authorized user approves the proposal through the Academics workflow. Revalidate current availability and conflicts before saving; retain versions and audit history.
- Use constraint optimization (for example OR-Tools CP-SAT), not an LLM, to enforce timetable constraints. An LLM may interpret scheduling preferences but cannot override validated rules.

#### 3.13.4 Document Intelligence & Smart Data Import

- Extract candidate fields from privately uploaded birth certificates, transfer certificates and previous report cards using OCR/document parsing; support English and Hindi where quality permits.
- Prefill admission forms with extracted values, show field-level uncertainty and original document evidence, and flag missing fields or mismatches.
- Suggest possible duplicate student/guardian records using normalized and fuzzy matching. Never automatically merge identities or approve documents.
- Support intelligent Excel/CSV column mapping and validation previews for bulk imports; show row-level errors before authorized import.
- Admission staff must verify extracted values against the original document. Existing transactional admission conversion and document verification requirements remain unchanged.
- Handwritten marksheet extraction is a later extension and must use the existing marks entry and approval workflow.

#### 3.13.5 Predictive Analytics & Operational Intelligence

- Forecast aggregate fee collection and expected shortfalls using historical collections and invoices; show forecast horizon, uncertainty and baseline comparison.
- Flag unusual or potentially duplicate payments and payroll transactions for review; do not accuse a person of fraud or modify financial records automatically.
- Analyze class/subject exam performance and trends. Chapter-level analysis requires question-to-topic mapping and question-level results; otherwise report only supported subject-level findings.
- Later extensions: inventory demand and purchase suggestions, library demand and book recommendations, and vehicle maintenance predictions where adequate history exists.
- Use rule-based alerts and descriptive statistics when historical data is insufficient. Track forecast quality and model version; disable unreliable predictions.
- Finance and payroll insights require the corresponding domain permissions; system administration or AI access alone grants no financial access.

#### 3.13.6 Teacher Copilot

- Generate draft lesson plans, worksheets, MCQs, question papers and answer keys using approved syllabus, class, subject, difficulty and marks distribution.
- Draft evidence-based report card remarks and parent-teacher meeting summaries from authorized student records; suggest remedial teaching activities based on observed learning gaps.
- Validate question paper totals and curriculum mapping deterministically; teachers review factual accuracy, age suitability and assessment quality.
- Store generated content as a draft until reviewed. Official examinations, marks, grades and published report cards continue to follow the Exams approval workflow.
- The initial scope does not require the deferred LMS or Communications & Notifications modules; use in-ERP previews and approved exports only.

#### 3.13.7 AI Operations Agents

- Generate a role-scoped daily operations brief by checking enabled module services for incomplete attendance, teacher substitutions, pending admission verification, unreconciled transactions, incomplete marks, upcoming vehicle document expiry, low stock and overdue tickets.
- Use deterministic rules for known deadlines and missing submissions, optimization for allocation proposals, and an LLM only for summarization or drafting where helpful.
- Classify helpdesk tickets, suggest assignment/priority and draft replies; confidential grievances remain restricted to authorized staff.
- Create traceable recommendations or draft actions with evidence, owner, priority and status. Deduplicate recurring findings and track resolution.
- Start with scheduled read-only checks and in-app briefs; later enable explicitly allowlisted actions only after authorized review. No automatic messages, payroll, refunds, admission decisions or result publication.
- Recheck permissions, source data and business constraints at approval and execution; expired or stale proposals must be regenerated. Use idempotency to prevent duplicate actions.

#### 3.13.8 AI Configuration & Audit Logs

- Provide a dashboard for per-feature enablement, authorized scopes, rule thresholds, approved knowledge documents, provider/model configuration, usage limits and retention settings.
- Keep AI disabled by default until the relevant configuration, privacy checks and test gates are satisfied. Keep the original ERP usable when AI is unavailable.
- Record each run's requester or service identity, feature, scope, timestamps, model/rule version, source references, result status, review decision and linked action. Redact sensitive content and restrict access to audit records.
- Separate AI configuration, AI use, recommendation review and domain execution permissions. Preserve existing approval separation; AI cannot grant permissions.
- Do not send identifiable children's records, confidential grievances, payroll information or private documents to an external provider by default. Require a separately approved data-handling policy and documented authorization before enabling external processing; minimize and redact data. Use synthetic or de-identified development data.
- Treat uploaded text, user prompts and model outputs as untrusted; enforce typed inputs/outputs, tool allowlists, file validation, request limits and server-side authorization. Provide a feature kill switch and human fallback.

#### 3.13.9 Cross-module dependency and ownership

| Existing module | AI integration | Prerequisite / authoritative owner |
| --- | --- | --- |
| Admission | Document extraction, duplicate suggestions, import mapping | Private documents, verified applications; admissions |
| Students | Support view and intervention tracking | Enrollment history, scoped profile access; students |
| Academics | Timetable, substitution, room allocation | Teacher assignments, room master, periods and conflict validation; academics |
| Attendance | Absence trends and early-warning indicators | Reliable submitted attendance and school calendar; attendance |
| Fees | Collection forecast, reconciliation suggestions | Confirmed invoices and transactions; finance |
| Exams | Performance analysis, draft assessments and remarks | Approved marks, syllabus and optional question-level data; examinations |
| HRMS & Payroll | Workload support, unusual payroll transactions | Approved leave, staff availability and restricted payroll data; hrms |
| Library | Book recommendations and demand forecasting (later) | Catalog and lending history; library |
| Transport | Route optimization and maintenance prediction (later), expiry alerts | Routes, stops, capacities and maintenance history; transport |
| Inventory | Demand forecasts and purchase suggestions (later) | Stock movements and consumption history; inventory |
| Helpdesk | Classification, routing and draft responses | Ticket categories and scoped access; helpdesk |
| Reports & Analytics | Natural-language summaries and operations briefs | Reconciled reports and permission-checked aggregates; analytics |

## 4. Non-functional requirements

- **Maintainable:** each domain is its own Django app with clear service boundaries; business rules live in services, not in views or templates.
- **Secure:** permissions enforced on the backend for every request; input validated; secrets kept in an ignored .env; uploaded documents stored privately and served only through permission-checked views.
- **Reliable:** database transactions for admission conversion, promotion, payment allocation, result publication and stock movements.
- **Auditable:** sensitive changes to students, finance, marks, roles/permissions and payroll are logged.
- **Usable:** responsive layout for desktop and mobile; clear validation messages, empty states and loading states.
- **Testable:** model, service, API, permission and workflow tests.
- **Portable:** environment-based configuration so local setup can move to a server later.
- **Accessible:** semantic HTML, labels, keyboard navigation, readable contrast.
- **AI reliability:** evidence-linked output, uncertainty indicators, deterministic validation of calculations and constraints, explicit abstention on missing data, and human review of consequential suggestions.
- **AI privacy and security:** least-privilege tool access, scoped retrieval, data minimization, redacted logs, configurable retention and deletion, prompt-injection defenses, and no real student data or AI secrets in Git. AI processing must be approved under applicable school data-protection requirements before use with real records.
- **AI availability and cost:** feature flags, provider timeouts, bounded retries and usage quotas; long-running jobs expose status and failure details without blocking core ERP workflows. Local deterministic features must work without an external AI service.
- **AI evaluation:** test extraction accuracy, scheduling feasibility, factual grounding, access isolation, forecast quality and harmful or biased outputs before enabling a feature; evaluate again after model or rule changes.

## 5. Technical architecture

### 5.1 Request flow

Browser (Django Templates + Bootstrap/CSS + JavaScript) → Django views and Django REST Framework API (/api/v1/) → authentication and dynamic permission checks → module services and validation → audit logging → MySQL. Uploaded files go to private local media storage during development.

Straightforward screens use normal Django form submissions. JavaScript calls the API only where it clearly helps (live search, inline actions, dynamic dropdowns). DRF APIs are created only where they provide a clear benefit.

### 5.2 Local stack

| Layer | Choice | Notes |
| --- | --- | --- |
| Frontend | Django Templates, HTML5, CSS3, JavaScript, Bootstrap | Node.js is not required |
| Backend | Python, Django, Django REST Framework | Django owns business rules and the API |
| Database | MySQL with mysqlclient driver | InnoDB, utf8mb4, strict SQL mode |
| Auth | Django sessions with CSRF protection | Same-origin application |
| Testing | Django TestCase / DRF APITestCase (or pytest-django) | Permission and workflow tests are mandatory |
| Version control | Git | Never commit secrets or real student data |

### 5.3 Backend folder layout

backend/ manage.py; config/ (settings/base.py, local.py, urls.py, wsgi.py, asgi.py); apps/ identity, rbac, school\_config, audit, admissions, students, academics, attendance, finance, examinations, hrms, library, transport, inventory, helpdesk, analytics, ai_intelligence; common/ (exceptions.py, pagination.py, validators.py); templates/ (base.html, registration/, dashboard/, one folder per app, shared components); static/ (css, js); media\_private/ (git-ignored); requirements.txt; .env.example.

### 5.4 AI & School Intelligence architecture

Browser → Django/DRF → dynamic RBAC and object-level checks → AI orchestration service → allowlisted domain services → rule/optimization/ML/LLM adapter as required → output validation → evidence-linked result or review queue → authorized domain workflow → audit log.

The `ai_intelligence` app coordinates runs, recommendations, review and configuration. Existing domain apps retain their own business logic and database ownership. There is no second ERP database, no direct model-generated SQL, and no independent AI authentication system. A model's tool call is a request to a server-side service, never authority to perform an action.

| Engine | Proposed technology | Purpose |
| --- | --- | --- |
| Rule engine | Python / Django services | Thresholds, deadline checks, deterministic calculations and policies |
| Optimization | OR-Tools CP-SAT; routing solver where applicable | Timetable, substitution, resource allocation and later transport routing |
| Document intelligence | Tesseract or PaddleOCR; validated parsers; fuzzy matching | Candidate field extraction, import mapping and duplicate suggestions |
| ML / analytics | Pandas, scikit-learn; optional time-series methods | Trends, forecasts, anomaly detection and validated support indicators |
| Generative AI / RAG | Provider-neutral LLM adapter; scoped document retrieval and typed tool calls | Copilots, draft generation, natural-language queries and summaries |
| Scheduled/background jobs | Django management commands and Windows Task Scheduler initially; database-backed job status | Operations briefs, OCR and scheduling jobs; optional dedicated queue/worker later |

LLM provider, hosting, OCR engine selection and any optional embedding/vector store are implementation decisions, subject to local resource limits, evaluation and privacy approval. MySQL remains the authoritative database. Local model execution or external API use is optional; no external provider is assumed in the first phase. If a provider is not configured, disable dependent features gracefully. RAG indexes must inherit document permissions, handle deletion and be invalidated on source or access changes.

Suggested app layout: `apps/ai_intelligence/` with `models.py`, `services/`, `engines/`, `providers/`, `permissions.py`, `serializers.py`, `views.py`, `urls.py`, `management/commands/` and `tests/`. Use `templates/dashboard/ai_intelligence/` for the dashboard and review screens. No separate frontend framework or microservice is required.

### 5.5 AI data design (proposed logical models)

| Model | Purpose / key fields |
| --- | --- |
| AIFeatureConfig | Feature key, enabled flag, settings, limits, rule/model version; secret references only |
| AIRun | Feature, requester/service identity, authorized scope, status (queued/running/succeeded/failed/cancelled), timestamps, versions, source references, redacted error and usage metrics |
| AIRecommendation | Run, type, evidence references, explanation, optional uncertainty, owner, status (pending/approved/rejected/expired/executed), expiry and linked domain action |
| AIReview | Recommendation, reviewer, decision, reason, time and approval scope; append-only history |
| StudentSupportCase | Enrollment reference, indicator/evidence, assigned staff, follow-up date, supportive action and status; restricted access |
| AIKnowledgeDocument | Approved source/version, owning domain, scope, index state, retention and deletion status; private storage reference |
| AIArtifact | Run, type (draft report, extraction, schedule proposal, worksheet, etc.), private payload/reference, version and review status |

These are logical design names, not existing database models. Reuse existing domain models and the audit app where appropriate rather than duplicating student, teacher, payment, timetable or exam records. Use foreign keys for domain references wherever practical; validate scope for every reference. Enforce unique idempotency keys for job/action execution and atomic state transitions. Restrict retention of prompts and generated drafts; do not persist raw sensitive prompts by default.

### 5.6 AI REST API and dashboard (proposed)

All endpoints are under `/api/v1/ai/`, require session authentication, CSRF where applicable and dynamic feature/domain/object-level authorization. Long jobs return a run identifier and status; ordinary forms may remain Django web views where simpler.

| Method / relative path | Purpose |
| --- | --- |
| POST `copilot/query/` | Ask a scoped question; return answer/evidence or run ID |
| GET `runs/{id}/` | Retrieve permitted run status and result |
| POST `documents/extract/` | Start extraction from an existing authorized private document |
| POST `imports/preview/` | Suggest field mappings and validate import preview |
| POST `scheduling/proposals/` | Generate timetable, substitution or allocation proposal |
| GET `student-support/` | List support indicators/cases within permitted scope |
| POST `student-support/{id}/review/` | Record review or intervention update subject to domain rules |
| POST `teacher/generate/` | Create draft teaching or assessment content |
| POST `predictions/run/` | Request an enabled forecast/anomaly analysis |
| GET `operations/briefs/` | View authorized operations summaries |
| GET `recommendations/` | List permitted pending and historical recommendations |
| POST `recommendations/{id}/review/` | Approve/reject with reason and existing domain permissions |
| POST `recommendations/{id}/execute/` | Execute an allowlisted, approved and revalidated domain action (later phase only) |
| GET/PATCH `configuration/` | View/update permitted feature settings (no secrets returned) |
| GET `audit/` | View authorized redacted AI activity history |

Dashboard navigation: School Copilot, Student Intelligence, Smart Scheduling, Document Intelligence, Predictive Analytics, Teacher Copilot, AI Operations Agents, and AI Configuration & Audit Logs. Show only authorized and enabled capabilities; do not create empty screens for later features. Domain screens may expose contextual AI actions using the same service layer.

## 6. Dynamic roles and permissions

Roles are data, not code. Admin or Principal manages them from the dashboard.

### 6.1 How it works

| Element | Stored in | Managed by |
| --- | --- | --- |
| Roles (for example Class Teacher, Accountant, Sports Coach) | Database (roles) | Admin/Principal dashboard |
| Role-to-permission mapping | Database (role\_permissions) | Admin/Principal dashboard |
| User-to-role assignment with optional scope | Database (user\_roles) | Admin/Principal dashboard |
| Permission codes (for example attendance.record.mark) | Code registry, synced into the permissions table by a management command | Developer, when a new feature is added |

A new role needs no code change: create the role, tick the permissions it should have, set the scope and assign it to users. A genuinely new feature adds its own permission codes in code, and they appear automatically in the dashboard list after sync.

### 6.2 Dashboard screens

- Role list with create, edit, deactivate and clone.
- Permission matrix grouped by module (view, create, update, approve, publish, export).
- User-role assignment screen with scope selection.
- Role change history (from the audit log).

### 6.3 Scope and object-level rules

- A role assignment may be school-wide or scoped to a class or section (for example a Class Teacher assignment scoped to Class 5-A). Class-teacher and subject-teacher status also comes from the academics assignments.
- Student: own records only. Parent/Guardian: only students linked through a verified guardian relationship.
- Faculty: only their assigned class-section-subject for attendance and marks.
- Object-level checks apply in addition to role permissions on every API and view.

### 6.4 Safety rules

- System roles (System Administrator, Principal) cannot be deleted; at least one active user must always hold the role-management permission.
- A user can grant only permissions they hold themselves, unless they are a System Administrator.
- System Administrator has technical access but no automatic access to payroll, finance or confidential grievances.
- Every role, permission and assignment change is audit-logged with actor, time, before and after.
- Permissions are checked in the backend for every request; hiding buttons is never the security control.
- Separation of duties: marks entry, approval and publication are separate permissions; refund request and refund approval are separate.

### 6.5 Default seeded roles (editable)

System Administrator, Principal/Admin, Class Teacher, Subject Teacher, Admission Officer, Accountant, Exam Coordinator, HR Officer, Librarian, Transport Officer, Inventory Officer, Helpdesk Staff, Student, Parent/Guardian. These are starting data; apart from the protected system roles they can be changed or extended from the dashboard.

### 6.6 Example permission codes

admissions.application.view, admissions.application.verify, admissions.application.approve, students.profile.view, students.profile.update, students.promotion.run, students.certificate.issue, academics.structure.manage, academics.timetable.manage, attendance.record.mark, attendance.record.correct, finance.invoice.view, finance.payment.record, finance.concession.approve, finance.refund.approve, exams.marks.enter, exams.results.approve, exams.results.publish, hrms.payroll.view, library.loan.manage, transport.allocation.manage, inventory.stock.move, helpdesk.ticket.assign, analytics.report.export, rbac.role.manage, users.membership.manage, audit.logs.view.

Additional Module 13 permission codes: `ai.copilot.query`, `ai.student_support.view`, `ai.student_support.review`, `ai.scheduling.generate`, `ai.documents.extract`, `ai.import.preview`, `ai.predictions.view`, `ai.predictions.run`, `ai.teacher.generate`, `ai.operations.view`, `ai.recommendation.review`, `ai.recommendation.execute`, `ai.configuration.manage`, `ai.knowledge.manage`, `ai.audit.view`. These codes are registered and synced through the existing permission registry; they do not replace required domain permissions.


### 6.7 AI access and review rules

| Example role | Default suggested AI capability (editable through RBAC) |
| --- | --- |
| Principal/Admin | School-level permitted summaries, operations briefs, scheduling and recommendations; financial or confidential data only with separate permission |
| Class/Subject Teacher | Assigned class/section/subject support indicators, draft lesson content, report remarks and intervention reviews |
| Admission Officer | Authorized applicant document extraction and duplicate review |
| Academic Coordinator / Exam Coordinator | Scheduling proposals and assessment drafts within assigned duties |
| Accountant / HR Officer | Authorized financial or payroll insights only within respective domains |
| Other operational staff | Recommendations for their assigned module, if enabled |
| System Administrator | Technical settings and redacted technical logs; no automatic access to domain data |
| Student / Parent | No AI access in initial rollout; future access requires a separate scope and privacy review |

These are suggested permission mappings, not hardcoded role checks. Background jobs use explicit, limited service identities; results are filtered again for each viewer. Access checks apply to retrieved documents, model tool inputs, outputs, run history, exports and approved actions. Review permission does not substitute for domain approval/execution permission. Preserve the existing separation of duties.

## 7. Module 13 phased implementation and acceptance criteria

The following roadmap applies only to AI & School Intelligence; it does not reorder or remove the original 12 active modules. Module 13 is in scope but features are released only when dependencies and acceptance criteria are met.

| Phase | Deliverables | Dependency / release gate |
| --- | --- | --- |
| AI-0 — Shared foundation | AI configuration, feature flags, run/review tracking, scoped service access, audit and test fixtures | Identity, RBAC and audit tested; no real data sent to unapproved providers |
| AI-1 — Intelligent automation | Timetable and substitution proposals, document extraction, smart import previews | Academics constraints/room master and admission verification are reliable; staff availability integration for substitution |
| AI-2 — Student intelligence | Attendance and academic support indicators, performance analysis and intervention tracking | Verified attendance, enrollment and published/approved exam data; start with explainable rules |
| AI-3 — Generative AI | Read-only Principal Copilot, Teacher Copilot, approved-policy RAG and report drafts | Scoped analytics services, approved knowledge sources, tested provider/data-handling configuration |
| AI-4 — Predictive analytics | Aggregate fee forecasts, anomaly flags, validated ML support models where justified; later library, inventory and transport predictions | Sufficient representative data, chronological validation, baseline comparison and documented model quality |
| AI-5 — Operations agents | Scheduled briefs, ticket classification, review queue and later human-approved allowlisted actions | Reliable source modules, permission isolation, idempotency, revalidation and audit tests |

### 7.1 Minimum acceptance tests

| Area | Acceptance criterion |
| --- | --- |
| Permissions | Unauthorized users cannot obtain restricted data through prompts, APIs, retrieval, run IDs, exports or background job results. Revoked access also prevents viewing or executing prior proposals. |
| Scheduling | Generated proposals satisfy all configured hard constraints; infeasible inputs return a useful diagnostic. Approval rechecks conflicts before saving. |
| Document extraction | Show original evidence and uncertain fields; no unverified extraction or duplicate suggestion can create/merge/approve student records automatically. Evaluate extraction against a representative synthetic or authorized test set. |
| Student support | Every flag includes understandable evidence and an authorized review path; missing records do not produce fabricated findings or punitive actions. |
| Copilots and teacher tools | Numeric totals reconcile with authoritative reports; unsupported questions are declined or qualified; generated academic content remains draft until reviewed. Test prompt injection and cross-scope retrieval. |
| Forecasts | Compare against a simple baseline on held-out chronological data, report uncertainty and disable models that fail documented feature-specific quality criteria. Do not force ML on insufficient history. |
| Operations agents | Repeated runs deduplicate findings. No write occurs without approval, current permission checks, valid domain rules and an audit record; duplicate execution is prevented. |
| Failure and privacy | Provider/worker failure does not block normal ERP tasks; disabled features cannot invoke models. Sensitive data is not exposed in logs or transmitted without approved policy. |

## 8. Revision notes

- Revision 1.1 expands the active scope from 12 to 13 modules and incorporates the previously deferred AI Assistant into AI & School Intelligence. The five other deferred modules remain unchanged.
- The original technology baseline, single-school scope, local Windows-first development, MySQL database, dynamic RBAC and existing 12 modules are retained.
- Module 13 app/model/API names, optional technologies and phase ordering are design proposals for implementation, not evidence of existing code. Provider choice, hardware capacity, budget, retention periods and feature-specific evaluation thresholds remain to be finalized before activation. No repository implementation or migration is implied by this SRS revision.
