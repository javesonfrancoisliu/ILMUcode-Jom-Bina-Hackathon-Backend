# Rent Aja - Backend API

> Malaysia's first AI-powered agentic matching platform for compatible student housemates and verified accommodation.

- **Frontend Repository:** [ILMUcode-Jom-Bina-Hackathon-Frontend](https://github.com/javesonfrancoisliu/ILMUcode-Jom-Bina-Hackathon-Frontend)
- **Backend Repository:** [ILMUcode-Jom-Bina-Hackathon-Backend](https://github.com/javesonfrancoisliu/ILMUcode-Jom-Bina-Hackathon-Backend)
- **Live Web App:** [rentaja-web.vercel.app](https://rentaja-web.vercel.app)

---

## About Rent Aja

**Rent Aja** is Malaysia's first AI-powered agentic matching platform designed to help students find compatible housemates and secure suitable accommodation together.

With over **1.26 million** students across universities, polytechnics, and community colleges, and an estimated **47.1%** experiencing roommate conflicts, nearly **590,000** students face challenges in finding a compatible living environment. Rent Aja addresses this problem by intelligently analyzing lifestyle preferences, budgets, living habits, location requirements, and housing needs to match students with like-minded housemates and accommodation that best fits their collective preferences. By reducing compatibility issues and minimizing the risk of unsuitable housing choices, Rent Aja creates a smarter, more reliable, and stress-free student housing experience, helping students find not just a room, but the right people to live with.

Rent Aja provides a comprehensive ecosystem for both students and property agents through a wide range of intelligent features:
- **Secure Auth & Role Isolation:** Clerk RS256 JWKS verification (`student`, `agent`, `admin`) with server-side role locking (`POST /api/v1/me/role`) and ownership checks (`404` on non-owner mutations).
- **Privacy-First Profiles & Affinity:** Student profiles (`GET/PUT/PATCH /api/v1/me/profile`), normalized Malaysian campus lookup (`GET /api/v1/universities`), lifestyle habits, languages, hobbies, nationality, and optional background affinity (`race` is redacted before public responses or LLM prompts via `Prefs.public()`).
- **AI Match Studio & Explanations:** Agentic bundle generation (`POST /api/v1/matches/run`) pairing scored units with compatible roommates, structured fact verification to block fabricated prices or contact leaks, deterministic rules-only fallback, and multi-turn contextual match chat (`POST /api/v1/matches/runs/{run_id}/chat`).
- **Unit-Scoped Roommate Discovery:** Authenticated students browsing any published room can rank compatible housemates for that specific unit (`GET /api/v1/units/{unit_id}/roommates`).
- **Inquiries, Quotes & Contact Reveal Controls:** Direct student-agent inquiry threads (`/api/v1/inquiries`), agent quote issuance under transactional credit locks (`402 QUOTE_LIMIT_REACHED`), consent-gated contact card reveals with a 30-day cooldown and daily request limits (`Cache-Control: no-store`), and best-effort Resend email notifications.
- **Agent Listings & Admin Governance:** Property/unit CRUD, OpenStreetMap/Photon geocoding, concurrency-safe publish quota locks (`pg_advisory_xact_lock`, `402 LISTING_LIMIT_REACHED`), REN agent verification queue, and listing moderation (`/api/v1/admin/*`).

---

## Tech Stack (Hackathon MVP)

| Layer | Technology | Notes |
|---|---|---|
| **Runtime & Framework** | Python 3.12+ (tested on 3.14), FastAPI (`>=0.115`), Uvicorn | Vertical feature modules under `app/features/` + `app/shared/` |
| **ORM & Database** | SQLAlchemy 2.0 (`AsyncSession`), `psycopg` v3, Alembic (`>=1.13`), PostgreSQL 16 | Integer `sen` currency, UTC timestamps, `pg_advisory_xact_lock` for quotas |
| **Authentication** | Clerk JWKS (`PyJWT[crypto]` RS256 Bearer tokens) | Cookie-free cross-origin JWT auth with server-side RBAC |
| **AI & Matching Engine** | OpenAI SDK -> **ILMU (`ilmu-glm-5.3`)** primary, **DeepSeek (`deepseek-chat`)** fallback | Deterministic scoring rubric + validation guardrail + rules-only fallback |
| **Geocoding & Email** | Nominatim + Photon fallback, Resend API (optional) | Campus-aware commute scoring and non-blocking agent email alerts |
| **Quality & Hosting** | `pytest` (140 tests), `ruff`, `mypy`, GitHub Actions, Render Web Service + Managed Postgres | Pairs with Next.js 15 frontend deployed on Vercel |

---

## Production Architecture & Scalability Roadmap

Today's hackathon MVP runs cleanly on Render (FastAPI) + Managed PostgreSQL + Vercel (Next.js) for fast iteration. For full production scale and multi-region resilience, Rent Aja is architected to transition onto a **fully serverless AWS stack**:

```mermaid
flowchart LR
    Users["Students, Agents & Admins"] -->|"HTTPS"| CF["Amazon CloudFront + WAF"]
    CF -->|"Static UI & Photos (OAC)"| S3["Amazon S3 Buckets"]
    Users -->|"OIDC / Campus SSO"| Cognito["Amazon Cognito User Pools"]
    CF -->|"REST API + JWT Authorizer"| APIGW["Amazon API Gateway"]
    APIGW -->|"Sync Handlers"| Lambda["AWS Lambda (FastAPI / Domain Handlers)"]
    Lambda -->|"Single-Table / GSI + TransactWriteItems"| DDB[("Amazon DynamoDB")]
    Lambda -->|"Async Match Queue"| SQS["Amazon SQS"]
    SQS -->|"Match Worker"| Worker["AWS Lambda + Amazon Bedrock (Claude / Nova + Guardrails)"]
```

### MVP to Production AWS Serverless Mapping

| Capability | Hackathon MVP | Production AWS Serverless | Production Benefit |
|---|---|---|---|
| **Web Edge & Assets** | Vercel + Cloudinary | **Amazon CloudFront + S3 (OAC)** + AWS WAF | Global edge caching, presigned uploads, zero origin exposure |
| **Authentication** | Clerk RS256 JWKS | **Amazon Cognito** (User Pools + Groups + SAML/OIDC) | Native API Gateway JWT authorizer + `.edu` campus SSO federation |
| **Compute & API** | Render Web Service | **API Gateway + AWS Lambda** (+ **SQS** for long match runs) | Zero idle server cost, automatic intake burst scaling, avoids 29s sync timeout |
| **Primary Data & Quotas** | PostgreSQL 16 + `pg_advisory_xact_lock` | **Amazon DynamoDB** (`TransactWriteItems` + GSIs) | Single-digit ms reads, atomic conditional quota enforcement, On-Demand scaling |
| **AI Inference & Safety** | External LLM HTTP APIs | **Amazon Bedrock** + Bedrock Guardrails | IAM-authenticated inference, regional data residency, built-in PII/leak guardrails |

### Expansion Stages: Campus -> City -> Region -> Worldwide

1. **Stage 1 - Single Campus Pilot (Live MVP):** Curated Malaysian campus directory (`universities` catalog with coordinates), deterministic + LLM bundle matching, verified REN agent onboarding, live on Vercel + Render + Managed Postgres.
2. **Stage 2 - Multi-Campus & Citywide Expansion (Malaysia):** Partition DynamoDB keys by `CITY#<id>` and `CAMPUS#<id>` with GSIs for budget, gender policy, and availability filters; onboard `.edu.my` university SSO through Cognito; offload photo bursts directly to S3 presigned URLs behind CloudFront.
3. **Stage 3 - Regional Southeast Asia Scale:** Support localized currencies, lease norms, and cross-border student workflows with region-scoped Amazon Bedrock models, Bedrock Guardrails for PDPA privacy compliance, and SQS/Step Functions async match pipelines.
4. **Stage 4 - Worldwide Multi-Region Scale:** Enable **DynamoDB Global Tables** (`ap-southeast-1`, `eu-west-1`, `us-east-1`), Route 53 latency-based DNS routing, CloudFront global edge caching, and regional Bedrock endpoints for low-latency matching and strict local data residency worldwide.

---

## Repository Structure

```text
app/
  main.py                 FastAPI factory, origin allowlist, trace middleware, router wiring
  shared/                 Settings, AsyncSession DB engine, error envelope, normalization, logging
  models/                 SQLAlchemy models and Alembic metadata
  features/
    auth/                 Clerk JWKS verification, /me, and server-side role lock
    health/               Health probe (/healthz) and public marketplace stats
    units/                Properties, units CRUD, photos, unit-scoped roommate ranking, agent dashboard
    agent_profile/        Agent REN profile and consent-gated contact channel toggles
    student_profile/      Student onboarding profile, affinity fields, and visibility
    universities/         Public Malaysian university directory (?q=, ?type=)
    geocode/              Nominatim + Photon location search and reverse lookup
    matches/              Match runs, async polling, bundles, ownership
    chat/                 Contextual match chat sessions and grounded responses
    contacts/             Contact reveal gating, 30-day cooldown, daily caps, agent inbox
    inquiries/            Student-agent inquiries, reply messages, quotes, credit ledger
    quota/                Concurrency-locked publish checks (402 quota enforcement)
    billing/              Plan allowance summary endpoint
    admin/                REN agent verification queue and listing moderation
  services/
    matching/             Deterministic rubric, unit-roommate ranker, LLM agent, fact validator, chat
    universities/         Canonical campus catalog and idempotent directory seeding
alembic/versions/         Database migrations (0001_initial through 0009_user_role_locked)
scripts/                  Local dev server, idempotent demo seed, quality gate script
tests/                    Unit, HTTP, DB, schema, and golden-set test suites
```

---

## Quick Start

Prerequisites: Python 3.12+ and Docker Desktop (for local PostgreSQL 16).

### macOS / Linux

```bash
docker compose up -d postgres
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# configure .env (see Environment below)
.venv/bin/python -m alembic upgrade head
.venv/bin/python -m scripts.seed_demo
.venv/bin/uvicorn app.main:app --reload --port 8000
```

### Windows (PowerShell)

```powershell
docker compose up -d postgres
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# configure .env (see Environment below)
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m scripts.seed_demo
.\.venv\Scripts\python.exe -m scripts.dev_server
```

Open interactive OpenAPI docs at [http://localhost:8000/docs](http://localhost:8000/docs).

---

## Environment Variables

`.env` is git-ignored; only the secret-free [`.env.example`](.env.example) template is committed.

| Variable | Required | Purpose |
|---|---|---|
| `DATABASE_URL` | yes | PostgreSQL connection URL (async `+psycopg` added automatically if omitted) |
| `CLERK_JWKS_URL` | for auth | Clerk Frontend API URL + `/.well-known/jwks.json` |
| `CLERK_ISSUER` | for auth | Clerk Frontend API URL (without trailing slash) |
| `CLERK_AUDIENCE` | no | Optional JWT `aud` claim check |
| `CORS_ORIGINS` | for frontend | Comma-separated or JSON array of allowed browser origins |
| `ILMU_API_KEY` | for AI | Primary ILMU OpenAI-compatible API key (`ilmu-glm-5.3`) |
| `ILMU_BASE_URL` | no | Primary ILMU base URL (default `https://api.ilmu.ai/v1`) |
| `ILMU_MODEL` | no | Primary ILMU model identifier |
| `DEEPSEEK_API_KEY` | fallback | Optional DeepSeek fallback when ILMU is unavailable |
| `MATCH_AGENT_ENABLED` | no | Set `false` to run purely on deterministic scoring rules (`default: true`) |
| `RESEND_API_KEY` | no | Optional Resend key for agent contact-request email alerts |
| `NOTIFICATION_FROM_EMAIL` | no | Verified Resend sender identity |
| `FREE_LISTING_LIMIT` | no | Published unit quota on free tier (`default: 5`) |
| `FREE_QUOTE_ALLOWANCE` | no | Lifetime free quote credits (`default: 10`) |
| `DAILY_CONTACT_LIMIT` | no | Max student contact reveals per 24h (`default: 10`) |
| `NOMINATIM_BASE_URL` / `PHOTON_BASE_URL` | no | Geocoding endpoints for listing locations |

---

## Matching Engine & Guardrails

- **Unit rubric (`UNIT_WEIGHTS`):** Budget `25`, Commute `20`, Amenities `20`, Lease `15`, Trust `10`, Room Type `10`.
- **Roommate rubric (`ROOMMATE_WEIGHTS`):** University `15`, Budget `25`, Move-in Date `15`, Lease `15`, Lifestyle `15`, Affinity `15`.
- **Bundle composition:** `0.7 * unit_fit + 0.3 * roommate_fit` (`strong >= 80`, `good >= 65`).
- **Privacy & fact validation:** `race` is normalized with `prefer_not_to_say` support, never returned in public/unit-roommate APIs, and never forwarded to LLM prompts. Fact-checkers strip unverified citations, superlatives, invented prices, or contact leaks and substitute safe deterministic explanations when needed.

---

## API Overview

```text
GET    /healthz
GET    /api/v1/stats/public
GET    /api/v1/universities
GET    /api/v1/geocode/search
GET    /api/v1/geocode/reverse

GET    /api/v1/me
POST   /api/v1/me/role
GET/PUT/PATCH /api/v1/me/profile
PATCH  /api/v1/me/profile/visibility
GET/PUT/PATCH /api/v1/me/agent-profile

GET    /api/v1/units
GET    /api/v1/units/{unit_id}
GET    /api/v1/units/{unit_id}/roommates
POST   /api/v1/properties
PATCH  /api/v1/properties/{property_id}
POST   /api/v1/units
PATCH  /api/v1/units/{unit_id}
POST   /api/v1/units/{unit_id}/photos
POST   /api/v1/units/{unit_id}/publish
GET    /api/v1/agent/units
GET    /api/v1/agent/dashboard

POST   /api/v1/matches/run
GET    /api/v1/matches/runs/{run_id}
GET    /api/v1/matches/{bundle_id}
POST   /api/v1/matches/runs/{run_id}/chat
GET    /api/v1/matches/chat/{session_id}

POST/GET /api/v1/units/{unit_id}/contact-request
GET    /api/v1/contact-requests/{request_id}
GET    /api/v1/agent/contact-requests
POST   /api/v1/agent/contact-requests/{request_id}/status

GET/POST /api/v1/inquiries
POST   /api/v1/inquiries/{inquiry_id}/messages
POST   /api/v1/inquiries/{inquiry_id}/quotes
GET    /api/v1/agent/inquiries
GET    /api/v1/agent/quota
GET    /api/v1/billing/plan

GET/PATCH /api/v1/admin/verifications
GET/PATCH /api/v1/admin/listings
```

---

## Testing & Quality Gates

```bash
# Run full lint, type-check, and pytest suite (Linux / macOS)
./scripts/check.sh

# Or run individual tools
.venv/bin/ruff check app tests scripts
.venv/bin/mypy --follow-imports=silent app/shared app/features app/services/matching app/services/universities app/main.py
.venv/bin/pytest -q
.venv/bin/alembic check
```

The automated test suite covers **140 tests** across unit scoring, schema validation, auth/RBAC isolation, quota locks, contact cooldowns, matching fallbacks, unit roommate ranking, and HTTP routes.
