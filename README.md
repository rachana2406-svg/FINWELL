# Credit Default Risk Management System

A local full-stack workspace for one Risk Advisor to manage applications, review credit-risk predictions, and explore cost-sensitive model evaluation.

---

## 🚀 Quick Start

### 1. Prerequisites
- Python 3.10+ (runtime `scikit-learn==1.9.1`, pinned in `requirements.txt` and required to load `credit_default_model.pkl`)
- MySQL 8.x running locally
- Copy `.env.example` to `.env` and configure `DATABASE_URL`, `SECRET_KEY`, `CORS_ORIGINS`, and `ENVIRONMENT`

### 2. Run Everything (Windows)
```
Double-click START_APP.bat
```
OR manually:
```bat
pip install -r requirements.txt
python setup_db.py --password YOUR_MYSQL_PASSWORD
alembic upgrade head
uvicorn main:app --reload --port 8000
cd frontend && python -m http.server 5500
```

### 2b. Controlled Database Schema Migrations (Alembic)
Importing or starting the FastAPI app does **not** automatically create or modify database tables. Schema changes are applied explicitly via Alembic using an explicitly exported `DATABASE_URL` environment variable (`alembic/env.py` does **not** auto-load `.env` and never stores credentials in `alembic.ini`):

1. **Install dependencies** (includes `alembic`):
   ```bat
   pip install -r requirements.txt
   ```
2. **Set `DATABASE_URL` in your shell and inspect migration status/history**:
   ```bat
   set DATABASE_URL=mysql+pymysql://USER:PASSWORD@HOST:PORT/credit_risk_db
   alembic current
   alembic history --verbose
   ```
3. **Create a fresh database from the baseline migration**:
   - Create an empty MySQL database (e.g. `credit_risk_db` with `utf8mb4`), export `DATABASE_URL` in the current shell environment (using your own local credentials), and run:
     ```bat
     alembic upgrade head
     ```
4. **Existing / pre-populated databases (do NOT stamp automatically)**:
   - Always take a full database backup and compare the existing table columns, nullability, enums, indexes, foreign keys, and server defaults against `alembic/versions/0001_baseline_schema.py` before deciding whether to stamp (`alembic stamp 0001_baseline_schema`) or migrate.
   - **SQLite checks do not prove MySQL compatibility**: offline or SQLite-based test runs do not validate MySQL DDL, enum behavior, or server defaults. Validate schema changes against a disposable MySQL database before applying them to a real database.

### 3. Open the App (Local Development)
- **Frontend**: http://localhost:5500/index.html
- **API Docs (development only)**: http://localhost:8000/docs
- The app automatically starts its one Risk Advisor session in local development. No app username, password, or role selection is required.

### 3b. Health Endpoints (Liveness vs. Readiness)
- **`GET /health/live`** *(liveness)*: Confirms the FastAPI process is alive and responding without touching the database.
  - Healthy response (`200 OK`): `{"status": "alive"}`
- **`GET /health`** *(compatibility liveness alias)*: Preserved for existing callers; aliases liveness (`200 OK`, `{"status": "healthy", "check": "liveness"}`) and does **not** check database connectivity.
- **`GET /health/ready`** *(readiness)*: Executes `SELECT 1` against the database and verifies the frozen ML model is loaded in memory.
  - Ready response (`200 OK`): `{"status": "ready", "checks": {"database": "ready", "model": "ready"}}`
  - Not ready response (`503 Service Unavailable`): `{"status": "not_ready", "checks": {"database": "unavailable", "model": "ready"}}` (returns generic component states only; never exposes database URLs, credentials, SQL, stack traces, or exception text)

Example checks (no authentication or credentials required):
```bat
curl -i http://localhost:8000/health/live
curl -i http://localhost:8000/health/ready
```

### 4. Environment & API Configuration (Development vs. Production)
- **Local Development (`ENVIRONMENT=development`)**:
  - `frontend/js/config.js` defaults `window.APP_CONFIG.apiBaseUrl` to `http://localhost:8000` when opened from `localhost`, `127.0.0.1`, or `[::1]`.
  - Backend `CORS_ORIGINS` defaults to `http://localhost:5500,http://127.0.0.1:5500` when unset in development.
- **Future Production Configuration (`ENVIRONMENT=production`)**:
  - Serve the frontend over **HTTPS**; non-local pages loaded over plain HTTP are rejected by `frontend/js/config.js` even for relative paths.
  - Set `window.APP_CONFIG.apiBaseUrl` in `frontend/js/config.js` to either an explicit `https://` backend API URL or a valid same-origin path (a same-origin prefix such as `"/api"` works **only** when your reverse proxy or web server routes that path prefix to FastAPI; otherwise configure the exact mounted path or full `https://` backend URL). On non-local hosts, the frontend does **not** fall back to `localhost` and displays a configuration error if `apiBaseUrl` is missing or invalid. Never store secrets or credentials in `config.js`.
  - Set `CORS_ORIGINS` in the backend environment to explicit `https://` frontend origin(s) (no wildcards, no `http://`, no credentials, no paths, and no localhost/loopback origins). Startup fails fast if `CORS_ORIGINS` is missing or invalid in production.

---

## Single-User Local Access

In local development, FINWELL starts one automatic **Risk Advisor** session. There is no sign-in screen, account switcher, or user-management page. The Risk Advisor can use the Home dashboard, Applications, Prediction, and Analytics.

This no-login session is restricted to local development requests from `localhost` or `127.0.0.1` by default. Production can enable `PUBLIC_DEMO_ANALYST_MODE=true` only as an explicit shared demo mode: every visitor shares the Risk Advisor identity and database records, so synthetic data only. This is not authentication or tenant isolation. The app's user-management and audit-log routers are not mounted. Existing database user rows are preserved so historical audit and foreign-key records are not deleted, but the FINWELL interface no longer exposes those accounts.

See [DEPLOYMENT_READINESS.md](DEPLOYMENT_READINESS.md) for the prepared single-origin Docker runtime, Render + external MySQL setup, pre-launch checks, and public demo limitations.

---

## 📂 Project Structure

```
CreditDefault/
├── main.py                        ← FastAPI application (extended)
├── database.py                    ← SQLAlchemy engine + session
├── alembic.ini                    ← Alembic configuration (reads DATABASE_URL from env)
├── alembic/                       ← Versioned database migrations
│   ├── env.py
│   └── versions/
│       └── 0001_baseline_schema.py
├── requirements.txt               ← Python dependencies
├── run.bat                        ← Windows startup script
├── credit_default_model.pkl       ← Trained LightGBM model
├── .env                           ← MySQL connection string
│
├── backend/
│   ├── init_db.sql                ← MySQL schema + seed data
│   ├── models/                    ← SQLAlchemy ORM models
│   │   ├── user.py
│   │   ├── application.py
│   │   ├── prediction.py
│   │   └── audit_log.py
│   ├── schemas/                   ← Pydantic validation schemas
│   │   ├── user.py
│   │   ├── application.py
│   │   └── prediction.py
│   ├── auth/
│   │   └── jwt_handler.py         ← JWT + bcrypt auth
│   └── routers/
│       ├── auth.py                ← POST /auth/login, /auth/logout
│       ├── applications.py        ← GET/POST/PUT/DELETE /applications
│       ├── users.py               ← Legacy router; not mounted in this single-user app
│       └── analytics.py           ← GET /analytics/*
│
└── frontend/
    ├── index.html                 ← Shared vanilla-JavaScript SPA shell and main views
    ├── dashboard.html             ← Legacy route redirect to the SPA
    ├── applications.html          ← Legacy route redirect to the SPA
    ├── predict.html               ← Legacy route redirect to the SPA
    ├── analytics.html             ← Legacy route redirect to the SPA
    ├── users.html                 ← Legacy URL redirects to Home
    ├── css/style.css              ← Shared responsive design system
    └── js/
        ├── config.js              ← Runtime API base URL configuration
        ├── api.js                 ← Fetch wrapper + toast helpers
        ├── auth.js                ← Session, login/logout, and role controls
        ├── spa.js                 ← Client-side routing and view lifecycle
        ├── dashboard.js           ← Dashboard data loading
        ├── applications.js        ← Application search and CRUD operations
        ├── predict.js             ← Prediction form, result, and provenance
        ├── analytics.js           ← Live summaries and offline SVG visualizations
        └── users.js               ← Legacy module; not loaded by the SPA
```

---

## 🌐 API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET  | `/health/live` | Liveness probe — API process responds (`200`, no DB check) |
| GET  | `/health` | Compatibility alias for liveness (`200`, no DB check) |
| GET  | `/health/ready` | Readiness probe — verifies DB (`SELECT 1`) + loaded ML model (`200` or `503`) |
| POST | `/auth/login` | Legacy password authentication; disabled for the local single-user workspace |
| GET  | `/auth/csrf` | Obtain/refresh session-bound CSRF token for authenticated session |
| GET  | `/auth/me` | Current authenticated user profile |
| POST | `/auth/logout` | Logout (audit logged, clears cookie, revokes token version) |
| GET  | `/applications` | List applications (paginated, filterable) |
| POST | `/applications` | Create new application |
| GET  | `/applications/{id}` | Get single application |
| PUT  | `/applications/{id}` | Update application |
| DELETE | `/applications/{id}` | Soft-delete application |
| POST | `/predict` | Run ML prediction (saves to DB) |
| GET  | `/analytics/summary` | KPI summary stats |
| GET  | `/analytics/threshold-curves` | CSV threshold data |
| GET  | `/analytics/cost-scenarios` | CSV scenario data |

---

## 🗄️ Database Tables

| Table | Purpose |
|-------|---------|
| `users` | Risk Advisor identity used by the local session and audit foreign keys; legacy rows may remain but aren't exposed by the app |
| `applications` | Customer loan application records |
| `predictions` | ML model output per application |
| `audit_log` | Every CRUD action is logged here |

---

## Workspace Access

The local interface has a single Risk Advisor identity with access to the application workflow: dashboard, applications, predictions, and analytics. There is no role switching or account administration in the interface.

---

## 🧠 Model Info

- **Algorithm**: LightGBM (trained on Home Credit Default Risk dataset)
- **Required Runtime**: `scikit-learn==1.9.1` (pinned in `requirements.txt` and enforced via `REQUIRED_SKLEARN_VERSION` in `backend/model_config.py`)
- **Runtime Guard**: Before deserializing `credit_default_model.pkl`, `main.py` checks both the frozen SHA-256 (`MODEL_FREEZE.md`) and `sklearn.__version__ == "1.9.1"`. If the installed `scikit-learn` version differs, the app intentionally refuses to load or predict with the model: liveness (`GET /health/live`, `GET /health`) can remain available (`200`), `GET /health/ready` reports the model unavailable (`503`), and `POST /predict` returns `503`.
- **Testing Note**: Running tests in a mismatched local environment (e.g., `scikit-learn` `1.6.1`) does not verify successful model loading under `1.9.1`; real frozen-artifact loading must be verified using an interpreter with `scikit-learn==1.9.1` installed.
- **Live threshold**: Fixed at `0.11` by the frozen submitted model configuration. Offline candidate cost-minimizing thresholds do not change the live model threshold, and `0.11` is not stakeholder-validated for lending use.
- **Offline comparison cost logic**: In the hypothetical primary scenario, false-negative cost is credit exposure × assumed LGD (`40%`), and false-positive cost is credit exposure × assumed profit margin (`5%`). These assumptions are not stakeholder-approved; the exported source-dataset costs do not establish a currency denomination.
- **Features**: EXT_SOURCE_2/3, AMT_CREDIT, AMT_ANNUITY, AMT_INCOME_TOTAL, DAYS_BIRTH, DAYS_EMPLOYED, DAYS_ID_PUBLISH, REGION_RATING_CLIENT, CNT_FAM_MEMBERS, CODE_GENDER, NAME_EDUCATION_TYPE + engineered ratios

---

> ⚠️ **Academic demonstration only. Not for actual lending decisions.**

## Assessment Evidence and Limits

See [`ASSESSMENT_EVIDENCE_GUIDE.md`](ASSESSMENT_EVIDENCE_GUIDE.md) for the outcome-by-outcome map of project evidence and the additional student, team, stakeholder, and sustainability evidence that software cannot create. It deliberately does not claim that legal compliance, fairness, stakeholder approval, teamwork, or environmental impact have been established.
