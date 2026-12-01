# Jobeller

Track new job postings from top companies in near real time. Filter by title, level,
location, years of experience, degree requirement and post date, and get notified by
email as soon as a new job matches.

> Current repo status: the core job-board MVP is implemented. Users can sign up or
> log in, filter and paginate jobs with shareable URL state, open job details, and
> save favorites and searches. The scraper syncs 20 configured companies across
> Greenhouse and Lever on demand or hourly. Saved searches email users when new jobs match.

## Tech stack

### Frontend — Next.js (TypeScript) + Tailwind CSS
*(signup/login/Google OAuth callback, filters, pagination, job details, profile, and favorites are implemented)*

- Next.js ships routing out of the box and supports SSR. SEO matters a lot for a job
  board — SSR lets each company's job listing/detail pages rank well on Google, which
  brings free organic traffic.
- Tailwind lets you style directly in class names for fast iteration; shadcn/ui gives a
  mature component set to quickly assemble filter/list/detail pages.

### Core backend API — Python + FastAPI + SQLAlchemy (async) + PostgreSQL

- FastAPI has native `async/await` support, which paired with SQLAlchemy 2.0's async
  ORM keeps throughput high for I/O-heavy filtering/query workloads.
- Auto-generated OpenAPI/Swagger docs (`/docs`) mean the frontend and the scraper don't
  need separately maintained API documentation.
- Compared to Django/Flask, FastAPI's type hints + Pydantic validation make declaring
  and validating request parameters (filter conditions) very direct.

### Scraping engine — Playwright + Scrapy + httpx
*(chosen, not yet implemented)*

- Big tech career sites and mainstream job platforms (Workday, LinkedIn, etc.) have
  strict anti-bot measures; plain HTTP requests get blocked easily. Playwright can
  fake real browser fingerprints for sites that need JS execution or have strong
  anti-bot protection.
- Not every target needs a headless browser though: many SPA career pages are actually
  backed by a clean JSON API (e.g. Greenhouse). For those, hitting the API directly
  with `httpx` is 10-100x faster and far cheaper on resources than running Playwright
  end to end.
- Scrapy handles the simple, highly-concurrent-friendly targets (like the Greenhouse
  API); Playwright is reserved for sites that genuinely need interaction, have no
  usable API, or have strong anti-bot protection.

### Authentication rate limits — Redis

- Redis tracks authentication rate limits. The job alert queue is in PostgreSQL so
  matching alerts and accepted job changes commit together.

### Primary database — PostgreSQL

- Compared to MySQL, Postgres is stronger at complex queries, JSON columns, and
  potential future geo calculations (e.g. distance to a job), and it's currently the
  more popular choice in the community.

## Project infrastructure

- **Code layout**: monorepo with independent top-level directories — `frontend/`,
  `backend/`, `scraper/` — no extra monorepo tooling (turborepo/nx) for now.
- **Python package management**: [`uv`](https://github.com/astral-sh/uv) — currently
  the fastest Python package manager; dependencies declared via `pyproject.toml` +
  `uv.lock`.
- **Local infrastructure**: `docker-compose.yml` spins up PostgreSQL + Redis with one
  command.
- **DB migrations**: Alembic, using the async engine + `run_sync` pattern (the
  officially recommended approach); migration files live in
  `backend/migrations/versions/`.

## Current status

| Module | Status |
| --- | --- |
| `backend/` — FastAPI app, `Job` data model, filter API, Alembic migrations | ✅ Done |
| `backend/` — verified email signup/login + safe Google OAuth account linking | ✅ Done |
| `frontend/` — Next.js auth pages (signup/login/Google OAuth callback) | ✅ Done |
| `frontend/` — job list, URL-synced filters, pagination, and job details | ✅ Done |
| `frontend/` + `backend/` — user profile and job favorites | ✅ Done |
| `scraper/` — Greenhouse and Lever public job boards (15 Greenhouse, 5 Lever) | ✅ Done |
| Company directory, company subscriptions, and closed-job status | ✅ Done |
| `scraper/` — hourly scheduled fetching for all configured companies | ✅ Done |
| `scraper/` — persistent run statistics (counts, duration, failures) | ✅ Done |
| `backend/` — mark missing jobs inactive after a complete company sync | ✅ Done |
| Sync snapshot validation and stable per-board source scopes | ✅ Done |
| Atomic job upserts, per-board sync locking, and stale snapshot rejection | ✅ Done |
| Production config validation, protected job writes, OAuth state binding, auth rate limits | ✅ Done |
| Revocable sessions with short access tokens and rotating HttpOnly refresh cookies | ✅ Done |
| Core regression tests — login, filters, favorites, sync, and URL state | ✅ Done |
| `scraper/` — Playwright/Scrapy engine for non-API career sites | ⏳ Not started |
| Saved searches and subscription management | ✅ Done |
| Job alert worker, retries, email unsubscribe, and monitoring | ✅ Done |

## Running locally

> Ports are intentionally offset from another similar project on this machine
> (Postgres `5433`, Redis `6380`, backend API `8001`, frontend `3001` later) so both
> can run side by side without conflicts.

### Prerequisites

- [Docker](https://www.docker.com/)
- [`uv`](https://github.com/astral-sh/uv) (`brew install uv`, or see the official docs)

### Steps

1. **Start the database and Redis.** This reads `docker-compose.yml` and boots two
   containers — `jobeller-postgres-1` (the app's database, exposed on host port
   `5433`) and `jobeller-redis-1` (authentication rate limits, exposed on `6380`).
   Data is kept in the `pgdata` Docker
   volume, so it survives container restarts.

   ```bash
   docker compose up -d postgres redis
   ```

2. **Install backend dependencies.** `uv sync` reads `backend/pyproject.toml`, resolves
   versions into `backend/uv.lock`, creates a virtualenv at `backend/.venv`, and
   installs everything into it (FastAPI, SQLAlchemy, asyncpg, Alembic, etc.).

   ```bash
   cd backend
   uv sync
   ```

   > If your network can't reach pypi.org directly, `backend/uv.toml` is already
   > configured to use the internal mirror at `artifactory.corp.ebay.com`
   > (`pypi-remote`) — `uv sync` will use it automatically.

3. **Copy the env file.** `app/core/config.py` reads `backend/.env` for settings like
   `DATABASE_URL`/`REDIS_URL`/`CORS_ORIGINS` and authentication secrets.

   ```bash
   cp ../.env.example .env
   ```

   If you only need `/api/jobs`, the hardcoded defaults in
   `backend/app/core/config.py` already match the ports in `docker-compose.yml`, so
   this step can be skipped. **But Google login needs a real `.env`:**
   `GOOGLE_CLIENT_ID`/`GOOGLE_CLIENT_SECRET` default to empty, so without a
   `backend/.env` containing real values the Google OAuth flow fails immediately.
   To enable it:

   1. Create an OAuth 2.0 Client ID at the
      [Google Cloud Console](https://console.cloud.google.com/apis/credentials)
      (application type: Web application).
   2. Fill `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` in `backend/.env` with the
      values from that client.
   3. Add `http://localhost:8001/api/auth/google/callback` as an Authorized redirect
      URI on that client — it must match `GOOGLE_REDIRECT_URI` in `.env` exactly.
   4. Make sure `FRONTEND_URL` in `.env` matches the port the frontend actually runs
      on (`http://localhost:3001` by default) — the backend redirects here after a
      successful Google login.

   Email/password registration sends a link to verify the email and choose a
   password. Opening the link does not activate the account. The link goes directly
   to `FRONTEND_URL`. Set `SMTP_HOST`, `SMTP_PORT`, and `SMTP_FROM_EMAIL` (plus SMTP
   credentials when required). For local development, run `docker compose up -d mailhog`,
   set `SMTP_HOST=localhost`, `SMTP_PORT=1025`, `SMTP_FROM_EMAIL=jobeller@example.test`,
   and `SMTP_STARTTLS=false`, and open the local inbox at `http://127.0.0.1:8025`.
   Production startup requires SMTP configuration.

   Uvicorn omits query strings from access logs for the legacy verification path.
   Configure any reverse proxy, CDN, or APM to omit query strings for
   `/api/auth/verify-email` and to exclude its POST body and redirect `Location`
   header from capture. These can contain an active verification token or a password.

   Google login only creates a new account or reclaims an unverified pre-registration;
   reclaiming removes its unknown password and revokes older sessions. If the email
   already belongs to a verified password account, the user must log in first and use
   **Link Google account** on the profile page.

   `SECRET_KEY` signs user tokens and OAuth state. `SCRAPER_API_KEY` protects job
   creation and synchronization; the scraper sends the same value through its
   `JOBELLER_API_KEY` environment variable. Development defaults work locally. For
   production, set `APP_ENV=production` and generate independent values of at least
   32 bytes, for example with `openssl rand -hex 32`. Production startup rejects
   default or short secrets, missing Google or SMTP settings, non-HTTPS frontend,
   backend, or callback URLs, wildcard CORS, and non-HTTPS CORS origins.

   Login, signup, and Google OAuth initiation are rate-limited through Redis. If
   Redis is unavailable, development remains usable; production authentication
   returns `503` so the protection cannot be silently bypassed.

4. **Run database migrations.** This connects to the Postgres container from step 1
   and applies every migration under `backend/migrations/versions/` in order —
   currently fourteen migrations, which create jobs, users, favorites, saved searches,
   job alerts, and auth sessions,
   add salary and visa fields, add email verification/session versioning, and add
   stable source scopes and snapshot state for reliable job synchronization.

   Migration `0005` intentionally invalidates legacy JWTs. Existing password-only
   users must request email verification before logging in again. Existing accounts
   that already contain both Google and password credentials keep Google access but
   have the old password removed because the previous automatic merge could not prove
   who created it.

   Migration `0008` introduces server-side sessions. Access tokens issued before this
   release do not contain a session ID and are rejected, so existing users must sign
   in once after deployment.

   ```bash
   cd backend
   uv run alembic upgrade head
   ```

5. **Start the backend API.** This runs the FastAPI app defined in `app/main.py` with
   auto-reload on code changes, listening on port `8001` (chosen to not collide with
   the `jobeller` project's backend on `8000`).

   ```bash
   cd backend
   uv run uvicorn app.main:app --reload --port 8001
   ```
   ```bash
   lsof -i :8001 -sTCP:LISTEN   # 查出占用 8001 端口的进程 PID
   kill 26016 26020             # kill 掉这些进程
   ```
6. **Install frontend dependencies and start the dev server.** This installs the
   Next.js app under `frontend/` and runs it on port `3001` (configured in
   `frontend/package.json`'s `dev` script).

   ```bash
   cd frontend
   npm install
   npm run dev
   ```

   `frontend/.env.local` sets `NEXT_PUBLIC_API_URL=http://localhost:8001` so the
   frontend knows where to reach the backend; there's a `.env.local.example` to copy
   from if `.env.local` doesn't exist yet.

### Open in the browser

- **Backend Swagger docs** (interactive API explorer, auto-generated from the FastAPI
  routes): http://localhost:8001/docs
- **Backend health check**: http://localhost:8001/health
- **Frontend**: http://localhost:3001 — signup/login (email or Google) and the job
  board (paginated list of job cards).

### Common commands

```bash
# Run backend API regression tests (uses an isolated in-memory SQLite database)
(cd backend && uv run pytest -q)

# Scraper safety tests (no live API requests)
(cd scraper && uv run python -m unittest discover -s tests -v)

# Real PostgreSQL integration tests: use a dedicated test database. Tests create
# and drop generated schemas only; no production database should be used.
(cd backend && POSTGRES_TEST_URL='postgresql+asyncpg://user:password@localhost:5432/jobeller_test' uv run pytest -q -m postgres)

# Run frontend static checks, URL-state tests, and a production build
(cd frontend && npm run lint && npm run typecheck && npm test && npm run build)

# After adding/changing Job model fields, generate a new migration
(cd backend && uv run alembic revision --autogenerate -m "describe the change")

# Stop local infrastructure (keeps data)
docker compose down
```

```
# Stop and wipe the data volumes
docker compose down -v
```

> **Migration state out of sync?** If `alembic upgrade head` fails with
> `Can't locate revision identified by '...'`, your local Postgres remembers a
> migration that isn't in `backend/migrations/versions/` on your current branch
> (commonly happens after switching branches with different migrations applied).
> Since local data is disposable, the easiest fix is to wipe and rebuild:
>
> ```bash
> docker compose down -v          # from the repo root
> docker compose up -d postgres redis
> cd backend && uv run alembic upgrade head
> ```

## Running the scraper

`scraper/` fetches real job postings and pushes them into the backend via
`POST /api/jobs/sync`. Greenhouse and Lever both provide public JSON APIs.
For an existing deployment, apply migration `0014` and update the backend before
starting the new scraper. The migration preserves long location strings and the
updated backend suppresses new-board alerts during the first accepted sync.

1. **Make sure the backend is running** (see "Running locally" above) — the scraper
   talks to it over HTTP, it does not touch Postgres directly.

2. **Install scraper dependencies:**

   ```bash
   cd scraper
   uv sync
   ```

3. **Run a fetch** with the board's URL slug and company name. Single-board
   commands default to Greenhouse. Pass `--source lever` for a Lever board.

   ```bash
   uv run python -m app.main airbnb Airbnb
   uv run python -m app.main --source lever zoox Zoox
   ```

   Sync all enabled boards in the bundled `boards.json` in one run:

   ```bash
   uv run python -m app.main --all
   ```

   This prints how many jobs were created, updated, and deactivated. Re-running it is
   safe — jobs are upserted by `(source, source_scope, external_id)`, so nothing gets
   duplicated; jobs missing from a complete board snapshot are marked inactive.
   Both platforms use the stable board slug as `source_scope`.

   `updated` counts only existing jobs whose content changed or which were
   reactivated. An unchanged job only refreshes `last_seen_at`, preserving its
   `updated_at`. Content changes (including fields cleared to null) and reactivation
   advance `updated_at`; equivalent `posted_at` timezone representations do not
   count as changes. Newly inserted jobs count as `created`, and missing active jobs
   count as `deactivated`. A new fetch of identical job content reports zero updates.

   Nonempty snapshots have integrity protection. A count drop of **more than
   50%**, or disappearance of more than 50% of the currently active job IDs, isolates
   the entire snapshot (`status: quarantined`) without changing jobs or lowering
   the accepted baseline. A second independent complete fetch with the same ID set
   can apply it after at least one hour (both fetch and backend arrival times).
   Retries and equal fetch timestamps do not count. Different ID sets, a reported
   scrape failure, or recovery restart/cancel confirmation; pending evidence expires
   after three confirmation intervals.

   A complete empty snapshot is quarantined when it would close existing jobs or
   establish the baseline for a new or re-enabled board. A second independent
   complete empty fetch applies it only after one confirmation interval has
   elapsed in both fetch time and backend arrival time. A failed fetch or any
   nonempty result resets the empty confirmation sequence. A board already
   confirmed empty can continue to sync empty snapshots normally.

   Each fetch submits a fresh UUID `fetch_id`, `snapshot_complete`, `raw_count`,
   `http_status`, and SHA-256 `response_hash` of the upstream response. Greenhouse
   hashes the response bytes and validates `meta.total` when supplied. Lever hashes
   length-prefixed page bodies in order and includes the final empty page. A request
   failure, malformed page, or duplicate posting ID rejects the entire Lever fetch.
   The raw count must equal the submitted job count. Failed fetches report incomplete
   evidence (HTTP status `0` / null hash when no response was received), record a
   rejection, and reset pending confirmation. If failure reporting itself cannot
   reach the backend, it cannot immediately reset server state; the expiry still
   limits how long a pending candidate can be reused. HTTP 200 and matching hashes
   are evidence for diagnosis, not proof that an upstream response is complete.

   Operators with backend database access can review and approve the current
   quarantined snapshot, or configure a particular source scope:

   ```bash
   cd backend
   uv run python -m app.commands.snapshots list
   uv run python -m app.commands.snapshots approve <snapshot_id> --reason "Verified the company board manually"
   uv run python -m app.commands.snapshots set-policy greenhouse <board_token> --threshold 0.5 --interval 3600
   ```

   Approval is scoped to an exact stored snapshot, records the reason/time, and
   refuses superseded candidates. There is no public-user approval endpoint.
   Defaults are configurable through `SYNC_DROP_THRESHOLD` and
   `SYNC_CONFIRMATION_INTERVAL_SECONDS`. The accepted baseline initializes lazily
   from active jobs for existing boards; a new empty board has no historical
   reference for detecting a partial first fetch. Stored snapshots include submitted
   job payloads and fetch metadata; raw response bodies are not retained.

   HTTP errors, invalid JSON, malformed response structures, and invalid job
   records stop the entire snapshot before job data is applied. A quarantined
   empty snapshot leaves existing jobs unchanged while it awaits the next fetch.

   After confirming that a specific board truly has no jobs, allow an empty snapshot
   for that single company explicitly:

   ```bash
   uv run python -m app.main --source <greenhouse_or_lever> <board_token> "Company name" --allow-empty-snapshot
   ```

   This can deactivate all jobs in that board's source scope immediately. The
   flag is rejected with `--all`, `--schedule`, and `--stats`. Scheduled and batch
   runs use automatic confirmation. Single-company commands exit nonzero if the
   snapshot is quarantined or rejected.

   By default the scraper targets `http://localhost:8001` and uses the matching local
   development service key. Set `JOBELLER_API_URL` to point it elsewhere and
   `JOBELLER_API_KEY` to the backend's `SCRAPER_API_KEY` value.

4. **Run the hourly scheduler** to fetch every enabled company configured in
   `jobeller-boards/src/jobeller_boards/boards.json`. It runs one fetch immediately on startup and then
   repeats every hour. Keep this process running in a supervisor, container, or
   terminal; press `Ctrl+C` to stop it:

   ```bash
   cd scraper
   uv run python -m app.main --schedule
   ```

   The scheduler continues after an individual run fails and retries on the next
   hourly interval. It does not require Redis or a separate cron service.

5. **View recent scrape statistics.** Each run is appended to
   `scraper/data/scrape_history.jsonl`, including per-company results, duration,
   errors, and aggregate fetched/created/updated/deactivated counts. The runtime data
   directory is ignored by Git. Show the 10 most recent runs with:

   ```bash
   uv run python -m app.main --stats
   ```

   Set `SCRAPER_STATS_FILE` to store the JSONL history at a different path.

   > Greenhouse doesn't expose structured `level`/`education`/`employment_type`/years-
   > of-experience fields — only a title and a freeform description — so those columns
   > are left `null` for Greenhouse-sourced jobs for now.
   > Lever supplies employment type via `categories.commitment` and a posting date
   > via `createdAt` when available.

## Running job alerts

Apply migration `0013` with `uv run alembic upgrade head` from `backend/` before
starting the updated API and worker. Run the worker as a separate supervised
process with the same database, `SECRET_KEY`, public `BACKEND_URL` and
`FRONTEND_URL`, and `SMTP_*` settings as the API.

```bash
cd backend
uv run python -m app.commands.job_alerts
```

The first accepted snapshot for each source and board establishes a baseline
without sending alerts. Later applied snapshots queue one email per verified
active user and newly inserted job, even when several searches match. Snapshot
replays, updates, and reopened jobs do not enqueue again. The worker checks job
availability and the originally matching searches before each send. Delivery
errors retry after 1 minute initially, then double up to an hour. The
worker records a terminal failure after `JOB_ALERT_MAX_ATTEMPTS` attempts, eight
by default. SMTP acceptance followed by a lost connection or worker crash can
lead to another delivery attempt. Retries reuse the same `Message-ID`.

The email link opens a confirmation page that pauses the matching searches when
confirmed. An HTTPS backend also enables the email client's one-click POST flow.
Configure the SMTP relay to DKIM-sign both unsubscribe headers for clients that
require it. Uvicorn redacts the credential and query string for
`/api/job-alerts/unsubscribe/` requests. Configure any reverse proxy, CDN, or APM
that logs request URLs to redact or omit these request targets as well. [RFC 8058](https://www.rfc-editor.org/rfc/rfc8058.html#section-4)

Poll `GET /health/job-alerts` from the deployment's monitor with the scraper
service bearer key. The response includes the worker heartbeat, queue counts and
ages, recent terminal failures, and each observed board's last applied and observed
snapshot plus failures since the last apply. It returns `503` for a stale worker,
overdue delivery or retry, recent terminal failure, or stale or quarantined source.
Enabled boards without a successful sync appear in `never_applied_sources` and
also cause a `503`. The scraper, directory, and monitor share the bundled board
manifest.
The alert thresholds are in `.env.example`. Keep `/health` as the API liveness probe.

## Backend and scraper deployment bundles

Run `bash scripts/package-services.sh` from the repository root to build
`dist/jobeller-backend.tar.gz` and `dist/jobeller-scraper.tar.gz`. CI also
publishes both archives. Extract each archive into its own deployment directory,
then run `uv sync --frozen --no-dev` from the extracted `backend/` or `scraper/`
directory. Keep the included `jobeller-boards/` directory beside the service
directory so uv can install it. Apply the backend migrations with
`uv run --frozen --no-dev alembic upgrade head` before starting the API.

Both archives include the same default `boards.json`. To customize it, set
`JOB_BOARD_MANIFEST` to the local absolute path of the replacement in each
service's environment. The API and scraper validate the manifest at startup.
A missing file or invalid content fails startup with the path and reason.
Restart both services after changing the manifest.
Setting `enabled: false` for a board hides its jobs and cancels its pending
alerts when the API starts. Bookmarks and email links still open the job
details with a source-unavailable status. For rolling deployments, set
`JOB_BOARD_POLICY_REVISION` on the backend to the same positive integer on every
instance using the same manifest. Increase it with every policy change so an
older manifest cannot overwrite the recorded decision. A manifest without a
revision can suspend an unmanaged board. To restore a suspended board, publish
`enabled: true` with a newer revision, restart the services, and let a fresh
complete snapshot be applied. The migration keeps existing suspended boards
disabled until a revision explicitly restores them. Apply migration `0018`
before rolling out this change.

## API overview

- `GET /api/companies` — enabled companies, open job counts, and most recent
  accepted sync time. Company directory links and subscriptions use the
  `companies` filter to match the selected company name exactly.

- `GET /health` — health check
- `GET /api/jobs` — list jobs; supports filtering by `title`, `company`, `level`,
  `location`, `region`, `workplace_type`, `min_years`, `max_years`, `education`, `posted_after`, `posted_before`,
  `is_active`, plus pagination via `page`/`page_size`
- `GET /api/jobs/{id}` — job detail
- `POST /api/jobs` — create a job (for admin tooling); requires the service Bearer key
  Job writes require nonblank source/scope/external ID/company/title and enforce
  database string limits (title/company/scope/ID: 255; location: 2048; source and
  level/education/employment type/visa type: 50; URL: 1024). Salaries and experience
  are nonnegative JSON integers within PostgreSQL's signed 32-bit range; when both
  endpoints exist, the minimum cannot exceed the maximum. One-sided ranges and zero
  are allowed. URLs must be valid HTTP(S) addresses and are stored as normalized
  strings, with the final encoded length checked again. Blank optional labels become
  null, posting timestamps normalize to UTC (naive timestamps are treated as UTC),
  and NUL characters are rejected. Invalid writes return field/index-specific `422`
  details. A single invalid job rejects the whole sync snapshot before any job,
  snapshot record, or sync-state write. These checks apply only to writes so legacy
  data remains readable; no database migration is required.
- `POST /api/jobs/sync` — bulk upsert jobs by
  `(source, source_scope, external_id)`; used by `scraper/` to idempotently re-run
  fetches. Pass `source`, stable `source_scope`, `company`, timezone-aware
  `snapshot_at`, and the complete `jobs` snapshot. Every nested job must match the
  three snapshot identity fields and external IDs must be unique; inconsistent
  requests are rejected with `422` before any write. PostgreSQL atomically upserts
  jobs and serializes each source scope. A snapshot older than the latest accepted
  snapshot returns `409`, so a delayed run cannot overwrite newer data. Jobs absent
  from the same source scope are marked inactive. A complete empty snapshot
  follows the confirmation rules above. The boolean `allow_empty_snapshot: true`
  allows a manually verified empty snapshot to apply immediately. This override
  retains service authentication, per-scope locking, and stale-snapshot rejection. Requires
  `Authorization: Bearer <SCRAPER_API_KEY>`.
  Requests must also include the fetch evidence described above; deploy the updated
  backend and scraper together after running `alembic upgrade head` (migration
  `0009`). Responses include `status`, `snapshot_id`, `reason`, and the existing
  counts. `quarantined` and `rejected` are recorded outcomes with zero job writes,
  not successful applications; the scraper records them as unsuccessful runs.
  Reusing the same `fetch_id` with an identical payload returns its recorded outcome;
  changing its payload returns `409`. Superseded candidates return `superseded`.
- `POST /api/auth/signup` — accepts an email and optional name and sends a verification link
- `GET /api/auth/verify-email` — redirects previously issued email links to the password setup page
- `POST /api/auth/verify-email` — accepts the link token and a new password, and activates the account once
- `POST /api/auth/resend-verification` — sends a new link for a pending account
- `POST /api/auth/login` — email + password login for verified accounts; returns a
  15-minute JWT access token and sets a rotating HttpOnly refresh cookie backed by a
  revocable server-side session. The frontend keeps the access token only in memory.
- `POST /api/auth/refresh` — rotates the HttpOnly refresh token and returns a new
  short-lived access token. Refresh and logout lock the same session row in
  PostgreSQL. A fixed 10-second window makes concurrent current/predecessor refresh
  requests return the same successor cookie; requests within this window do not
  rotate again or extend the window. The predecessor is rejected after the window.
  `REFRESH_ROTATION_GRACE_SECONDS` is configurable from 1 to 30 seconds. The database
  stores only token hashes; an HMAC using the server secret reconstructs the same
  successor for a valid retry. Expiry, revocation, and user-version checks still
  apply on every refresh, and the absolute session expiry is not extended.
- `POST /api/auth/logout` — revokes the current server-side session and deletes the
  refresh cookie; access tokens from that session immediately stop working.
  Logout validates the current credential (or its still-valid predecessor), so a
  session ID alone cannot revoke a session. The frontend uses Web Locks to serialize
  refresh/logout requests across same-origin tabs and BroadcastChannel to clear
  other tabs on logout. Access tokens are never broadcast or stored persistently.
  Browsers without these APIs retain backend concurrency protection. Explicit
  logout persists a noncredential intent before clearing local authentication;
  reloads do not refresh a session while that marker exists. Network recovery and
  bounded exponential retries complete server revocation. The acknowledged logout
  marker remains until an explicit successful password login or a new Google-login
  navigation. Both login paths first finish any outstanding logout under the same
  session lock. Tokens are never stored in the marker; its session identifier only
  binds retries to the original session. Pending logout also works across tabs via
  storage events, with a noncredential cookie fallback when localStorage is blocked.
  If all persistent storage is unavailable, the page reports that sign-out must be
  completed online before closing it; an offline intent cannot survive reload in
  that environment.

  The browser's deferred logout sends optional JSON
  `{ "session_id": "<original session ID>", "clear_cookie": false }`. The endpoint
  still authenticates the cookie secret, only revokes a matching session, and omits
  `Set-Cookie` so delayed logout responses cannot erase a new login cookie. Clients
  omitting the body retain the existing cookie-deletion behavior. Deploy updated
  backend and frontend together; this change needs no database migration.
- `GET /api/auth/google/login` — redirects to Google's OAuth consent screen
- `POST /api/auth/google/link` — starts explicit Google linking for the current user
- `GET /api/auth/google/callback` — Google's redirect target; on success, creates the
  same cookie-backed session and redirects to `{FRONTEND_URL}/auth/callback` without
  putting credentials in the URL. The signed OAuth state must match the short-lived,
  HttpOnly browser cookie created by `/google/login`.

Migration `0010` adds nullable predecessor-hash/grace-deadline columns and preserves
existing sessions. Run `cd backend && uv run alembic upgrade head` before deploying
the updated backend. PostgreSQL integration tests cover concurrent refreshes,
refresh/logout ordering, predecessor rejection after grace, and migration round trips.
- `GET /api/auth/me` — current user, requires `Authorization: Bearer <token>`
- `GET /api/favorites` — current user's saved jobs, requires authentication
- `POST /api/favorites/{job_id}` / `DELETE /api/favorites/{job_id}` — save or remove
  a job, requires authentication. Both are idempotent: concurrent saves use the
  existing `(user_id, job_id)` unique constraint with `ON CONFLICT DO NOTHING`,
  and removing an absent favorite returns 204. Conflicting save/remove requests
  follow database execution order. No new migration is required. The UI blocks
  repeated clicks for a pending job and restores its previous state with a retry
  message if the request fails. Real PostgreSQL tests cover overlapping saves,
  repeated removals, and user isolation.
- `GET /api/saved-searches` / `POST /api/saved-searches` — list or create the current
  user's searches. Save applied title, company, location, region, and work arrangement filters from the job
  board. At least one is required. Each account can save up to 20 searches, including
  paused searches. A duplicate or an attempt to exceed the limit returns `409`.
- `PATCH /api/saved-searches/{id}` / `DELETE /api/saved-searches/{id}` — rename,
  replace the filters, pause or resume with `is_enabled`, or delete the search.
  Opening a saved search uses the same active-job filters as the job board.

## Data model: `Job`

`backend/app/models/job.py`, key fields:

- `source` / `source_scope` / `external_id`: source system, stable board/company ID,
  and the source's internal job ID; their combined unique constraint lets scrapers
  upsert without duplicates and confines deactivation to one source board
- `company` / `title` / `level` / `location`: base filter fields
- `min_years_experience` / `max_years_experience` / `education` / `employment_type`:
  years of experience, degree requirement, employment type
- `url`: link to the job detail page; different job identities may share a URL.
  Identity and upserts use `(source, source_scope, external_id)`, so multiple
  sources/boards can collect the same application link without failing a batch.
  Shared URLs are also allowed within one board when external IDs differ; list
  results retain these separate records rather than merging their content.
- `posted_at`: when the company posted the job; `first_seen_at` / `last_seen_at`: when
  the scraper first/most recently saw this job, used to detect closed postings
- `is_active`: whether the job is still open

Migration `0011` removes the global URL uniqueness constraint and preserves all
existing jobs and the source/scope/external-ID unique constraint. Before deploying,
run `cd backend && uv run alembic upgrade head`. Downgrading to `0010` restores URL
uniqueness and fails transactionally if shared URLs exist; it never deletes or
merges records automatically. Resolve those duplicates explicitly before a downgrade.
