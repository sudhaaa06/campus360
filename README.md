# Campus360 – Smart College Management and Academic Automation Platform

Campus360 is an enterprise-grade, role-based Smart College Management and Academic Automation Platform built with **Django**, **Django REST Framework**, **Django Channels**, **Celery**, **PostgreSQL**, **Redis**, **Google OR-Tools** (with deterministic Python CSP fallback), **Gemini API**, **Tailwind CSS**, **Lucide Icons**, and **Chart.js**.

> **Status:** Production-Prepared, Simplified & Performance-Optimized (Phases 1–8 Optimization Upgrade Complete; Open Access Demo Mode Enabled)

---

## 1. Problem Statement & Objectives

### Problem Statement
Academic institutions commonly manage attendance registers, examination marks, assignments, timetables, leave approvals, campus grievances, fee ledgers, placements, and parent communication across disconnected spreadsheets and legacy portals. This fragmentation creates manual scheduling conflicts, delayed attendance shortage intervention, opaque academic standing, duplicate/inconsistent records, and weak institutional data isolation.

### Objectives
- Unify institutional operations into a single modular Django platform with strict database-level constraints and role-scoped access control across **7 institutional roles** (`Super Admin`, `College Admin`, `HOD`, `Faculty`, `Student`, `Parent`, `Placement Officer`).
- Automate complex academic workflows: constraint-based **OR-Tools timetable generation**, configurable **credit-weighted GPA/CGPA** & publication approvals, **smart attendance calculators**, **multi-stage leave workflows**, **simulated immutable fee ledgers**, **company placement eligibility engines**, **real-time WebSocket & Celery notifications**, and **AI-assisted student guidance & document Q&A**.
- Deliver a unified **12-group expandable sidebar**, **Indigo (`#4F46E5`) & Dark Slate (`#0F172A`) enterprise UI** with Inter/Manrope typography, clickable database-driven KPI cards across role dashboards, consolidated **In-App & Email** notifications, centralized `/ai/` Gemini Assistant, and production deployment readiness (Docker, Compose, CI, health checks, and OpenAPI Swagger documentation).

> **Note on Disabled Optional Modules:** Per the platform simplification upgrade (`CAMPUS360_FEATURES` in [settings.py](file:///p:/campus360/campus360/settings.py)), separate Parent Portal (`/auth/dashboard/parent/`), Simulated Payment Gateway, ML risk predictions, Offline Sync/Manifest (`/offline/`, `/manifest.webmanifest`), Multi-Language Switcher, Certificate Generator, and legacy login routes (`/auth/login/`) are safely disabled at route/UI level while preserving all underlying database schemas and historical records.

---

## 2. Features & Modular Applications

| App / Module | Capabilities Implemented |
| --- | --- |
| `apps.accounts` | Custom email `User` model (7 roles), Open Access role-switcher middleware (with RBAC scoping preserved), role-scoped consolidated Admin/HOD/Faculty/Student/Placement dashboards, Permissions Matrix (`/auth/permissions/`), System Settings (`/auth/system-settings/`), 12-group permission-filtered sidebar, global search (`/auth/search/`), `LoginActivity` & `AdminAuditLog`, `seed_demo` & `seed_scale` |
| `apps.academics` | `Department`, `AcademicYear`, `Semester`, `Course`, `Subject`, `Section`, `AcademicEvent` (calendar/holidays) with soft archival, advisor allocation, **Smart Timetable Generator** (lazy `OR-Tools CP-SAT` with deterministic backtracking CSP fallback preventing faculty/room/section conflicts, lab constraints, unavailability, manual editor & PDF export) |
| `apps.students` | Student CRUD & archival, photo upload, Digital Student ID Card (HTML + PDF), two-step transactional Bulk CSV import with preview & validation, permission-protected CSV/PDF exports |
| `apps.faculty` | Faculty CRUD, employee ID uniqueness, experience & qualification tracking, availability status, subject allocation |
| `apps.attendance` | Faculty register, Approved On-Duty policies, HMAC-signed expiring QR check-in, Smart Attendance Calculator (recovery classes & missable buffer), deduplicated Smart Alerts, shortage PDF/CSV reports, correction audit trail, and **Digital Leave Management** (Student → Advisor → HOD workflow + overlap blocking) |
| `apps.examinations` | Configurable `GradingScheme` & `GradeScaleBand`, internal/semester exams, marks validation, bulk CSV upload, `DRAFT -> SUBMITTED -> APPROVED -> PUBLISHED` lock workflow, credit-weighted GPA/CGPA calculator, PDF marksheets & HOD performance reports |
| `apps.assignments` | Private non-public file storage (`PRIVATE_STORAGE_ROOT`), file signature/extension validation, study material distribution, coursework submissions, grading & feedback |
| `apps.notifications` | Announcements, **In-App & Email** notifications across **13 institutional event types**, `event_key` uniqueness preventing duplicates, **Django Channels WebSockets** (`ws/notifications/`), **Celery** async email delivery with retries & `NotificationDeliveryLog`, Celery Beat due/deadline/shortage reminders, multi-channel `NotificationPreference`, and legacy Service Worker safe cleanup |
| `apps.fees` | `DecimalField` semester `FeeStructure`, `StudentFeeAccount` with scholarships & installments, Admin **Official Payment Recording** (`BANK_TRANSFER` / `CHALLAN` with duplicate idempotency & zero card storage), immutable payment/reversal ledger, watermarked PDF receipts & financial CSV/PDF reports |
| `apps.placements` | `Company` & `PlacementDrive` management, private resume PDFs, **Smart Eligibility Engine** (`ELIGIBLE`, `NOT_ELIGIBLE`, `INCOMPLETE_PROFILE` without treating missing data as passing), shortlisting, interview scheduling, live placement analytics & reports |
| `apps.complaints` | 8 categories, auto-generated `CMP-YYYY-XXXX` tickets, private evidence uploads, SLA escalation, strict state transitions, and student feedback |
| `apps.analytics` | Live ORM-driven bulk-aggregated KPIs, Line/Bar/Doughnut Chart.js visualizations, semester performance trends & attendance vs marks comparison |
| `apps.ai_assistant` | Centralized **Campus360 AI Assistant** (`/ai/`) backed by Gemini API & deterministic authorized Django tools (zero AI SQL, strict cross-student isolation, PII minimization, rate limiting, timeout/offline fallback), page-cited institutional Document Q&A (`pypdf` + pure-Python TF-IDF), rule-based **Academic Support Indicators**, and personalized recommendations |

---

## 3. Technology Stack

- **Backend:** Python 3.14, Django 6.1.4, Django REST Framework 3.18.3, Django Channels, Daphne, Celery, `drf-spectacular` (OpenAPI 3 / Swagger)
- **Database & Broker:** PostgreSQL 16 (`psycopg[binary]`, with SQLite fallback flag `DB_BACKEND=sqlite` for isolated offline evaluation), Redis
- **AI, Optimization & Documents:** `google-genai`, `pypdf`, `ortools` (lazy-loaded with deterministic Python CSP fallback), `fpdf2`, `qrcode`, `Pillow`
- **Frontend:** HTML5, Tailwind CSS, JavaScript ES6, Django Templates, Lucide Icons, Chart.js 4, Inter & Manrope typography
- **Testing & DevOps:** Django `TestCase`/`TransactionTestCase`, `pytest`, `pytest-django`, `selenium`, `locust`, Docker, Docker Compose, GitHub Actions CI

---

## 4. System Architecture Diagram

```mermaid
flowchart LR
    Client["Browser / Mobile PWA\n(Tailwind + Chart.js + SW + WebSocket)"]
    Daphne["Daphne ASGI Server\nHTTP + WebSocket"]
    Django["Django Apps & DRF API\n(13 Domain Modules + RBAC)"]
    Channels["Channel Layer\n(Redis / InMemory)"]
    Celery["Celery Worker & Beat\n(Emails, Retries, Reminders)"]
    DB[("PostgreSQL 16\nPrimary Relational Store")]
    Redis[("Redis 7\nBroker, Cache & PubSub")]
    PrivateFS[("Private Storage Root\nPDFs, Resumes, Docs")]
    Gemini["Gemini Interactions API\n(Server-side Key + PII Stripped)"]

    Client -- "HTTPS / WSS" --> Daphne
    Daphne --> Django
    Daphne <--> Channels
    Django <--> DB
    Django <--> Redis
    Django <--> PrivateFS
    Django --> Channels
    Django --> Celery
    Django -. "Optional HTTPS" .-> Gemini
    Channels <--> Redis
    Celery <--> Redis
    Celery <--> DB
```

---

## 5. Entity-Relationship (ER) Overview

```mermaid
erDiagram
    User ||--o| StudentProfile : "1:1"
    User ||--o| FacultyProfile : "1:1"
    User ||--o| ParentProfile : "1:1"
    Department ||--o{ Course : "offers"
    Department ||--o{ StudentProfile : "enrolls"
    AcademicYear ||--o{ Semester : "contains"
    Course ||--o{ Section : "groups"
    Section ||--o{ StudentEnrollment : "registers"
    StudentProfile ||--o{ StudentEnrollment : "attends"
    Section ||--o{ AttendanceSession : "tracks"
    AttendanceSession ||--o{ AttendanceRecord : "marks"
    Section ||--o{ Examination : "schedules"
    Examination ||--o{ StudentMark : "records"
    StudentProfile ||--o{ StudentFeeAccount : "owes"
    StudentFeeAccount ||--o{ FeeTransaction : "ledgers"
    Company ||--o{ PlacementDrive : "hosts"
    PlacementDrive ||--o{ PlacementApplication : "receives"
    User ||--o{ Notification : "receives"
    Notification ||--o{ NotificationDeliveryLog : "audits"
    CollegeDocument ||--o{ DocumentChunk : "indexes"
```

---

## 6. Database, API & Security Architecture

### Key Database Guarantees
- UUID primary keys across models, immutable `LoginActivity` & `AdminAuditLog` records, `AdminAuditLog` tracking creates/updates/imports/exports/archives.
- Composite uniqueness constraints preventing duplicate enrollments (`uniq_enroll_student_sec_sem`), duplicate attendance records (`uniq_att_record_session_student`), duplicate timetable slots, duplicate fee transactions (`idempotency_key`), and duplicate notifications per `(recipient, event_key)` (`uniq_notif_recipient_event_key`).
- Indexed query paths on `(recipient, is_read, -created_at)`, `(recipient, event_type, -created_at)`, `(status, due_date)` on fee accounts, and `(document, page_number)` on RAG chunks.

### OpenAPI / Swagger Endpoints
- **Health Check:** `GET /health/` (checks database, cache, and channel layer readiness)
- **OpenAPI Schema:** `GET /api/schema/`
- **Swagger UI:** `GET /api/docs/`
- **ReDoc UI:** `GET /api/redoc/`

---

## 7. Local Setup & Seed Commands

### Windows Command Prompt (`cmd.exe`)
```cmd
cd /d p:\campus360
python -m venv .venv
.venv\Scripts\activate.bat
pip install -r requirements.txt
copy .env.example .env

REM Optional: isolated SQLite evaluation when PostgreSQL is unavailable
set DB_BACKEND=sqlite
set DJANGO_DEBUG=True

python manage.py makemigrations --check --dry-run
python manage.py migrate
python manage.py check
python manage.py seed_demo --write-file

REM Start Daphne ASGI Server on http://127.0.0.1:8000/
.venv\Scripts\python.exe -m daphne -b 127.0.0.1 -p 8000 campus360.asgi:application
```

### Windows PowerShell
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

Update `.env` with PostgreSQL credentials (`DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`) and optional `GEMINI_API_KEY`. For isolated local evaluation without PostgreSQL, set `$env:DB_BACKEND='sqlite'`.

### 2. Migrate, Seed Demo & Scale Data, and Run Server
```powershell
python manage.py makemigrations --check --dry-run
python manage.py migrate
python manage.py check

# Fast 18-account institutional demo dataset (sample institutional records)
python manage.py seed_demo --write-file

# Full-scale benchmark dataset (5 departments, 500 students, 40 faculty, attendance, marks, fees, complaints, notifications)
python manage.py seed_scale --write-file

# Run Daphne ASGI server (supports HTTP + WebSockets)
.\.venv\Scripts\python.exe -m daphne -b 127.0.0.1 -p 8000 campus360.asgi:application
```

Locally generated credentials are written strictly to gitignored `.demo-credentials.local.txt` and `.demo-scale-credentials.local.txt`.

### 3. Running Redis & Celery Workers
```powershell
# With Redis active and USE_REDIS=True, CELERY_TASK_ALWAYS_EAGER=False in .env:
celery -A campus360 worker --loglevel=info --pool=solo
celery -A campus360 beat --loglevel=info
```

---

## 8. Testing & Performance Verification

```powershell
# Django Unit & Integration Tests (68 tests)
.\.venv\Scripts\python.exe manage.py test apps -v 2

# Pytest Functional Audit, Defensive Security, OpenAPI & Scale Verification
.\.venv\Scripts\python.exe -m pytest -v -m "not selenium"

# Selenium Headless Browser E2E Suite (requires WebDriver access)
.\.venv\Scripts\python.exe -m pytest -v -m selenium

# Controlled Locust Load Benchmark against running Daphne instance
.\.venv\Scripts\python.exe -m locust -f locustfile.py --headless -u 15 -r 5 -t 20s --host http://127.0.0.1:8000
```

See [PROJECT_STATUS.md](file:///p:/campus360/PROJECT_STATUS.md) for verified test totals and measured benchmark metrics.

---

## 9. Deployment Guide (Docker & Cloud Hosting)

Campus360 includes production-ready [Dockerfile](file:///p:/campus360/Dockerfile), [docker-compose.yml](file:///p:/campus360/docker-compose.yml), and CI workflow [ci.yml](file:///p:/campus360/.github/workflows/ci.yml):

```powershell
Copy-Item .env.example .env
# Set DJANGO_DEBUG=False, strong DJANGO_SECRET_KEY, DJANGO_ALLOWED_HOSTS, DJANGO_CSRF_TRUSTED_ORIGINS, DB_PASSWORD
docker compose up --build -d
```

- **Cloud Hosting Compatibility:** Ready for container deployments on **Render**, **Railway**, **Fly.io**, **Google Cloud Run** (with managed Cloud SQL PostgreSQL & Memorystore Redis), or an **Ubuntu VPS + Nginx reverse proxy**. Set `DJANGO_DEBUG=False`, enable TLS termination at the load balancer (`SECURE_PROXY_SSL_HEADER` is pre-configured), point `DATABASE_URL` and `REDIS_URL` to managed services, and mount persistent storage for `PRIVATE_STORAGE_ROOT`.

---

## 10. Future Enhancements
- Managed external object storage (GCS/S3) backend for `PRIVATE_STORAGE_ROOT` across multi-replica containers.
- Automated WhatsApp/SMS gateway adapter built on `NotificationDeliveryLog`.
- Institutional SSO (Google Workspace / SAML2) alongside existing email authentication.
