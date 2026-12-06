# FINWELL deployment readiness (Render + MySQL)

## Current status

The app is prepared as one Docker service: FastAPI serves the vanilla-JS SPA on the same origin. The frozen model is verified before loading, and `/health/ready` checks model and database availability.

The app is **not deployed**. Do not enter real customer information in a public classroom demo.

## Access mode

The production no-login Risk Advisor mode is controlled by `PUBLIC_DEMO_ANALYST_MODE` and defaults to `false`. If explicitly enabled with `ENVIRONMENT=production`, every visitor gets the same analyst identity and can read, add, edit, predict on, and delete shared records. Use only synthetic/demo records. This is not authentication or tenant isolation. Keep it off for any real or confidential data. Password login and user administration stay disabled in the single-user demo mode.

## Render and database requirements

- Render can host the Docker web service. Its free web instance sleeps after 15 minutes idle, takes about a minute to wake, has an ephemeral filesystem, and does not provide a persistent disk. Treat it as a classroom/demo host, not production hosting.
- Render's free database offering is PostgreSQL, which does not satisfy this project's MySQL requirement. A MySQL database must be provisioned separately and be reachable from Render over TLS. Do not point a public deployment at the laptop's localhost MySQL.
- A free Render web service does not support a pre-deploy command. For a new empty demo database, run the Alembic migration once using a trusted operator environment before opening the public app. Never run a baseline migration over an existing schema or records without backup and review.
- Docker image includes the frozen model and saved offline analytics artifacts; `.dockerignore` excludes `.env`, the training CSV, notebooks, tests, caches, and archives.

## Render configuration checklist

1. Put this project in a GitHub repository and connect it to Render. Set the service root to the folder containing `Dockerfile`.
2. Create a **Docker Web Service**. Health check path: `/health/ready`. Render supplies `$PORT`; the Docker command already binds to `0.0.0.0` and uses it.
3. Set service environment variables in Render (never commit secrets):
   - `ENVIRONMENT=production`
   - `DATABASE_URL` = connection URL for a separate MySQL 8 database, URL-encoding reserved password characters
   - `SECRET_KEY` = newly generated high-entropy secret
   - `CORS_ORIGINS=https://<exact-render-service-hostname>`
   - `PUBLIC_DEMO_ANALYST_MODE=true` only for a public, synthetic-data classroom demonstration; otherwise leave it `false`
4. Before the first app start, apply `alembic upgrade head` against the empty production demo schema from a trusted environment with the same database URL. Confirm the resulting schema and revision before sharing the URL.
5. Verify `/health/ready`, SPA loading, demo access mode, creating/searching an application, prediction persistence, analytics updates, and database persistence. Keep real customer data out of the demo.

## Known deployment caveats

- Docker is required to build this image; if Docker is unavailable locally, let Render build from the repository and inspect its build logs.
- The free Render instance can be resource-constrained for Python, LightGBM, and scikit-learn. Confirm the deployed service reaches `/health/ready` and can make a prediction; upgrade compute if it runs out of memory or restarts.
- Free hosting terms, quotas, and provider availability change. Check current pricing and retention before relying on a free tier for a presentation.
- No hosting account, database, repository, or deployment has been changed by this preparation.
