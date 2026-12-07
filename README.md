# RentAja Backend

Backend service for the RentAja student-housing marketplace.

This repository holds the **API and backend implementation**. The product docs and
frontend live in the main repo:
[javesonfrancoisliu/ILMUcode-Jom-Bina-Hackathon](https://github.com/javesonfrancoisliu/ILMUcode-Jom-Bina-Hackathon).

## Documentation

| Doc | What it covers |
|---|---|
| [`docs/backend-architecture.md`](docs/backend-architecture.md) | Stack, folder layout, request pipeline, quota/contact/matching services, data model, local setup, env vars, deploy |
| [`docs/3-Day-Build-Plan.md`](docs/3-Day-Build-Plan.md) | Three-day build plan, backend gates, feature allocation and checkpoints |
| [`docs/RentAja-Tech-and-Wireframes.md`](docs/RentAja-Tech-and-Wireframes.md) | Full product/tech reference and wireframes |
| [`docs/RentAja-Product-Documentation.md`](docs/RentAja-Product-Documentation.md) | Product overview and scope |

## Stack

FastAPI 0.115.x · Python 3.12 · SQLAlchemy 2.0 + Alembic · PostgreSQL 16 ·
Clerk JWT · ILMU API (DeepSeek fallback) · Resend (optional) · Stripe (deferred) · Render

## Quick start

Prerequisites: Python 3.12 and Docker Desktop.

```powershell
# 1. Postgres
docker compose up -d postgres

# 2. Python environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 3. Configuration
Copy-Item .env.example .env
# edit .env (see "Environment" below)

# 4. Schema and demo data
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m scripts.seed_demo

# 5. API
.\.venv\Scripts\python.exe -m scripts.dev_server
```

API docs: <http://localhost:8000/docs>

On Linux/macOS, use `uvicorn app.main:app --reload --port 8000` instead of
`scripts.dev_server`. On Windows, `scripts.dev_server` is required because
psycopg's async driver cannot run on the default `ProactorEventLoop`.

## Environment

`.env` is git-ignored. `.env.example` is committed and must stay secret-free.

| Variable | Required | Purpose |
|---|---|---|
| `DATABASE_URL` | yes | Postgres URL; the app adds `+psycopg` if omitted |
| `ILMU_API_KEY` | for AI | Enables primary ILMU rerank/chat paths (`ilmu-glm-5.3`); falls back to DeepSeek/rules |
| `ILMU_BASE_URL` | no | Primary ILMU OpenAI-compatible URL (default `https://api.ilmu.ai/v1`) |
| `ILMU_MODEL` | no | Primary ILMU model (default `ilmu-glm-5.3`) |
| `DEEPSEEK_API_KEY` | fallback | Optional DeepSeek fallback when ILMU is unset/unavailable; empty means rules-only |
| `CLERK_JWKS_URL` | for auth | Clerk Frontend API URL + `/.well-known/jwks.json` |
| `CLERK_ISSUER` | for auth | Clerk Frontend API URL, no trailing slash |
| `CLERK_AUDIENCE` | no | Optional token audience; blank skips `aud` verification |
| `CORS_ORIGINS` | for frontend | Comma-separated or JSON array of frontend origins |
| `RESEND_API_KEY` | no | Enables contact-request emails; empty skips email |
| `NOTIFICATION_FROM_EMAIL` | no | Sender address on a Resend-verified domain |
| `APP_ENV` | no | `local` (default), `test`, `production` |
| `FREE_LISTING_LIMIT` | no | Free listing quota (default `5`) |
| `FREE_QUOTE_ALLOWANCE` | no | Free-plan monthly quote allowance (default `10`) |
| `DAILY_CONTACT_LIMIT` | no | Max contact requests per student in 24h (default `10`) |
| `MATCH_*` | no | Matching timeouts, tool calls, top units/roommates, bundle cap, reuse hours |
| `CHAT_*` | no | Chat timeout, history size, reply cap, message cap, token cap |
| `NOMINATIM_BASE_URL` | no | Geocoding endpoint base URL (default `https://nominatim.openstreetmap.org`) |
| `NOMINATIM_USER_AGENT` | no | User-Agent sent to Nominatim (`RentAja/1.0 (...)`) |

Matching, chat, quota, and geocoding defaults (safe to omit unless tuning):

```dotenv
APP_ENV=local
FREE_QUOTE_ALLOWANCE=10
DAILY_CONTACT_LIMIT=10

MATCH_AGENT_ENABLED=true
MATCH_TIMEOUT_SECONDS=45
MATCH_MAX_TOOL_CALLS=6
MATCH_TOP_UNITS=8
MATCH_TOP_ROOMMATES=12
MATCH_MAX_BUNDLES=3
MATCH_REUSE_HOURS=24

CHAT_TIMEOUT_SECONDS=30
CHAT_MAX_TOOL_CALLS=3
CHAT_MAX_HISTORY=12
CHAT_MAX_REPLY_CHARS=800
CHAT_MAX_MESSAGES_PER_SESSION=50
CHAT_MAX_TOKENS=900

NOMINATIM_BASE_URL=https://nominatim.openstreetmap.org
NOMINATIM_USER_AGENT=RentAja/1.0 (+https://rentaja-web.vercel.app)
PHOTON_BASE_URL=https://photon.komoot.io
SEED_IMAGE_BASE_URL=https://rentaja-web.vercel.app/seed
```

Restart the API after editing `.env`; settings are cached in-process.

## Clerk auth

The backend verifies Clerk session JWTs with Clerk's public JWKS.

```dotenv
CLERK_JWKS_URL=https://your-instance.clerk.accounts.dev/.well-known/jwks.json
CLERK_ISSUER=https://your-instance.clerk.accounts.dev
CLERK_AUDIENCE=
```

- `CLERK_JWKS_URL` is the Frontend API URL plus `/.well-known/jwks.json`.
- `CLERK_ISSUER` is the Frontend API URL, without the JWKS path or a trailing slash.
- `CLERK_AUDIENCE` is optional. Leave it blank unless your tokens carry an `aud`.
- The frontend sends `Authorization: Bearer <clerk session token>`.

Roles are read from `public_metadata.role` in the token (`student`, `agent`,
`admin`), defaulting to `student`. New non-admin users can choose `student` or
`agent` via `POST /api/v1/me/role` (which creates a blank `AgentProfile` for
agents and rejects `admin`). Clerk's default session token does not include
`public_metadata`; either customize the session token (verified `public_metadata.role == "admin"`
syncs automatically in `get_current_user`) or promote the row after the first sign-in:

```sql
UPDATE users SET role = 'agent' WHERE clerk_user_id = '<sub>';
```

To attach the seeded demo accounts to real Clerk users:

```powershell
.\.venv\Scripts\python.exe -m scripts.seed_demo `
  --student-clerk-sub "<student sub>" `
  --agent-clerk-sub "<agent sub>"
```

## Demo data

`scripts/seed_demo.py` is idempotent and creates a demo world with:

- 9 users: 2 agents, 1 admin, 6 students
- 4 properties, 11 units, 30 photos
- A complete Sunway student (`aina@student.demo`) plus roommate candidates
- Published, draft, late, gender-mismatched and over-budget units

```powershell
.\.venv\Scripts\python.exe -m scripts.seed_demo
```

## Features

### Student and agent profiles

- `GET/PUT/PATCH /api/v1/me/profile`
- `PATCH /api/v1/me/profile/visibility`
- `GET/PUT/PATCH /api/v1/me/agent-profile`
- `GET /api/v1/universities` (public Malaysian university directory supporting `?q=` and `?type=`)

Profiles hold university, budget range, move-in date, lease length, preferences,
bio, phone and channel opt-ins. Matching resolves campus coordinates from the
DB `universities` table (`0006_universities`), normalizing short codes and aliases. Budget ordering is validated on the merged
profile.

### Matching

- `POST /api/v1/matches/run` → `202 {run_id}`
- `GET /api/v1/matches/runs/{run_id}` → status, steps, bundles, `missing_info`
- `GET /api/v1/matches/{bundle_id}`

Pipeline: load profile → hard filters → deterministic rubric → ILMU rerank
(automatic DeepSeek fallback) and explanation → validation/fact-check → persist. Rules-only mode still works
with `MATCH_AGENT_ENABLED=false` or no configured LLM key. Recent runs are reused for 24
hours unless `force_refresh` is set.

### Contact requests

- `POST /api/v1/units/{unit_id}/contact-request`
- `GET /api/v1/units/{unit_id}/contact-request` (student, active reveal within cooldown)
- `GET /api/v1/contact-requests/{request_id}` (student)
- `GET /api/v1/agent/contact-requests` (agent inbox)
- `POST /api/v1/agent/contact-requests/{request_id}/status`

Reveal is server-side and per-channel opt-in. Rules: published units only, agent
contact enabled, 30-day student–unit cooldown, 10 requests/day, and
`Cache-Control: no-store`.

### Inquiries, quotes and credits

- `POST /api/v1/inquiries` (student)
- `GET /api/v1/agent/inquiries` (agent)
- `GET /api/v1/agent/quota`
- `POST /api/v1/inquiries/{inquiry_id}/quotes`

One active inquiry per student–unit pair. Sending a quote appends a `-1`
`credit_entries` row under a per-agent advisory lock. An exhausted balance returns
`402 QUOTE_LIMIT_REACHED`. Credits are currently lifetime; billing is deferred.

### Multi-turn chat

- `POST /api/v1/matches/runs/{run_id}/chat`
- `GET /api/v1/matches/chat/{session_id}`

The run snapshots its ranked units, roommates and bundles. Each chat session
copies that snapshot and remembers it across turns. The assistant only sees the
snapshot and safe fields (no contact data), uses the same scoped tools as the
matcher, and returns `{session_id, reply, suggestions, citations, fallback}`.
Unknown citations are dropped; contact leaks and invented prices are replaced
with safe fallback copy.

```json
{
  "message": "Why is the top unit a good fit?",
  "session_id": null
}
```

The first turn omits `session_id`; later turns send the returned id.

### Notifications

If `RESEND_API_KEY` is set, a new contact request emails the agent. Notification
is best-effort and never fails the request; without a key, emails are skipped.

## API summary

```text
GET    /healthz
GET    /api/v1/stats/public
GET    /api/v1/me
GET    /api/v1/me/profile
PUT    /api/v1/me/profile
PATCH  /api/v1/me/profile
PATCH  /api/v1/me/profile/visibility
GET    /api/v1/me/agent-profile
PUT    /api/v1/me/agent-profile
PATCH  /api/v1/me/agent-profile

GET    /api/v1/units
GET    /api/v1/units/{unit_id}
POST   /api/v1/properties
PATCH  /api/v1/properties/{property_id}
POST   /api/v1/units
PATCH  /api/v1/units/{unit_id}
GET    /api/v1/geocode/search
GET    /api/v1/agent/units
GET    /api/v1/agent/dashboard

POST   /api/v1/matches/run
GET    /api/v1/matches/runs/{run_id}
GET    /api/v1/matches/{bundle_id}
POST   /api/v1/matches/runs/{run_id}/chat
GET    /api/v1/matches/chat/{session_id}

POST   /api/v1/units/{unit_id}/contact-request
GET    /api/v1/units/{unit_id}/contact-request
GET    /api/v1/contact-requests/{request_id}
GET    /api/v1/agent/contact-requests
POST   /api/v1/agent/contact-requests/{request_id}/status

POST   /api/v1/inquiries
GET    /api/v1/agent/inquiries
GET    /api/v1/agent/quota
POST   /api/v1/inquiries/{inquiry_id}/quotes
```

P1 listing CRUD, publish/quota, admin verification/moderation and billing plan
routes remain under `/api/v1` as before.

## Data model and migrations

Latest head: `0007_university_coords`.

| Revision | Adds |
|---|---|
| `0001_initial` | users, profiles, properties, units, photos, match runs/bundles |
| `0002_contact_requests` | contact requests |
| `0003_inquiries_credits` | plans, subscriptions, credit ledger, inquiries, quotes |
| `0004_match_diagnostics` | internal fallback/warning/rewrite diagnostics |
| `0005_chat_sessions` | run context snapshot, chat sessions and messages |
| `0006_universities` | Malaysian universities directory table and initial seed |
| `0007_university_coords` | idempotent backfill of campus coordinates for all catalog universities |

`0001` uses `Base.metadata.create_all`; later revisions use guarded DDL so they
work on both fresh and existing databases.

## Matching and validation

- Unit weights: budget 25, commute 20, amenities 20, lease 15, trust 10, room type 10.
- Roommate weights: university 20, budget 25, move-in 20, lease 15, lifestyle 20.
- Bundle score: `0.7 × unit_fit + 0.3 × roommate_fit`; bands: strong ≥ 80, good ≥ 65.
- Hard filters: published units only, budget, lease, move-in window, gender policy;
  same-university roommates with budget overlap and close dates.
- The model never sets final scores. It receives a precomputed comparison-facts
  block (min/max rent, cheapest/priciest/nearest, upfront cost) plus
  server-computed commute/room-type data.
- Validation rejects contact leaks, missing amenities, false price/distance
  superlatives and malformed output; unsafe prose is replaced with deterministic copy.
- If the model is unavailable, the rules-only fallback still returns up to 3 bundles.

## Testing and quality gates

```powershell
# all tests (DB tests need Postgres; conftest handles the Windows event loop)
.\.venv\Scripts\python.exe -m pytest -q

# lint and types
.\.venv\Scripts\python.exe -m ruff check app/shared app/features app/services/matching app/main.py
.\.venv\Scripts\python.exe -m mypy --follow-imports=silent app/shared app/features app/services/matching app/main.py

# schema drift
.\.venv\Scripts\python.exe -m alembic check
```

The suite currently covers **87 tests**. `scripts/check.sh` is the bash gate for
Linux/macOS; the GitHub workflow is manual (`workflow_dispatch`).

## Known limitations

- **Billing/Stripe is deferred.** `GET /billing/plan` is still a stub; checkout,
  quote packs and webhooks are not implemented. `STRIPE_*` keys are ignored.
- **Chat is non-streaming.** Each turn returns a complete JSON reply; SSE/WebSocket
  can be added later.
- **Stretch flows are cut:** quote acceptance, roommate intros and saved units.
- **CI is manual-only.**
- Real Clerk-authenticated smoke testing requires a frontend session token; the
  test suite mints its own JWTs.
- Resend requires a verified sender domain; without it, notifications are skipped.

## Project layout

```text
app/
  main.py                 FastAPI factory, middleware, router wiring
  shared/                 settings, DB session, errors, logging, pagination, models
  models/                 SQLAlchemy models and Alembic metadata
  features/
    auth/                 Clerk JWT verification and user provisioning
    health/               health and public stats
    units/                listings, photos, publish, quota, agent dashboard
    agent_profile/        agent profile and channel toggles
    student_profile/      student onboarding profile
    matches/              match runs, polling, bundles, ownership
    chat/                 multi-turn chat sessions and messages
    contacts/             contact reveal, cooldown/caps, agent inbox
    inquiries/            inquiries, quotes, credit ledger, quota
    billing/              P1 billing stub (deferred)
    admin/                verification and listing moderation
  services/matching/      scoring, LLM agent, tools, validation, chat
alembic/                  migrations
scripts/                  dev server, demo seed, check.sh
tests/                    P1 + P2 unit, HTTP, DB and golden-set tests
```

## Rules

- Bearer JWT only — no cookies.
- Money is integer **sen** in every payload.
- Contact fields are only returned by the contact-request flow.
- Quota/credit violations return `402`.
- `MATCH_AGENT_ENABLED=false` must still complete a match run.
- Student/agent ownership is enforced on every run, session and inbox query.
