# RentAja Backend

Backend service for the RentAja student-housing marketplace.

This repository holds the **API and backend implementation**. The product docs and frontend live in the main repo: [javesonfrancoisliu/ILMUcode-Jom-Bina-Hackathon](https://github.com/javesonfrancoisliu/ILMUcode-Jom-Bina-Hackathon).

## Documentation

| Doc | What it covers |
|---|---|
| [`docs/backend-architecture.md`](docs/backend-architecture.md) | Stack, folder layout, request pipeline, quota/contact/matching services, data model, local setup, env vars, deploy |
| [`docs/3-Day-Build-Plan.md`](docs/3-Day-Build-Plan.md) | Three-day build plan, backend gates, feature allocation and checkpoints |
| [`docs/RentAja-Tech-and-Wireframes.md`](docs/RentAja-Tech-and-Wireframes.md) | Full product/tech reference and wireframes |
| [`docs/RentAja-Product-Documentation.md`](docs/RentAja-Product-Documentation.md) | Product overview and scope |

## Stack

FastAPI 0.115.x · Python 3.12 · SQLAlchemy 2.0 + Alembic · PostgreSQL 16 · Clerk JWT · DeepSeek · Stripe (test) · Resend · Render

## Local setup

See [`docs/backend-architecture.md` §10](docs/backend-architecture.md#10-local-setup).

```bash
docker compose up -d postgres
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
python -m scripts.seed_demo
uvicorn app.main:app --reload --port 8000
```

API docs: <http://localhost:8000/docs>

## Matching agent (P2)

The matching slice is runnable end-to-end today, independent of the API layer:

```bash
# one match run for the seeded demo student
python -m app.services.matching --email aina@student.demo

# tests (no database or network required)
pytest
```

Pipeline: `service.run_match` loads the student profile, returns `needs_input` when
required preferences are missing, hard-filters published units and matchable
roommates, scores them with the deterministic rubric, then lets DeepSeek rerank
and explain at most three bundles. Every LLM answer is fact-checked and its
scores recomputed before `match_runs` / `match_bundles` are written.

- Scores come from `app/services/matching/scoring.py`; the model never sets them.
- `MATCH_AGENT_ENABLED=false` (or a missing `DEEPSEEK_API_KEY`) skips the LLM and
  still returns bundles via the deterministic fallback.
- Bundle `agent` summaries expose name, agency, verified and response time only —
  never phone, WhatsApp or email. Contact goes through the contact-request flow.

## Rules

- Bearer JWT only — no cookies.
- Money is integer **sen** in every payload.
- Contact fields are only returned by `POST /units/{id}/contact-request`.
- Quota violations return `402`.
- `MATCH_AGENT_ENABLED=false` must still complete a match run.

## Core API (P1)

Implemented via `app/main.py`, `app/shared/`, and `app/features/{health,auth,units,quota,admin,billing}/` on top of `app/models/*`:

- `GET /healthz`, `GET /api/v1/stats/public`, `GET /api/v1/me`
- `GET /api/v1/units`, `GET /api/v1/units/{unit_id}` (public, zero contact PII)
- `POST /api/v1/properties`, `POST /api/v1/units`, `PATCH /api/v1/units/{unit_id}`, `POST /api/v1/units/{unit_id}/photos`, `POST /api/v1/units/{unit_id}/publish` (`402 LISTING_LIMIT_REACHED`)
- `GET /api/v1/agent/units`, `GET /api/v1/agent/dashboard`, `GET /api/v1/billing/plan`
- `GET/PATCH /api/v1/admin/verifications`, `GET/PATCH /api/v1/admin/listings`

```bash
ruff check app/shared app/features app/main.py tests/test_p1_*.py
mypy --follow-imports=silent app/shared app/features app/main.py tests/test_p1_*.py
pytest -q
```
