# RentAja Backend

Backend service for the RentAja student-housing marketplace.

This repository holds the **API and backend implementation**. The product docs and frontend live in [javesonfrancoisliu/ILMUcode-Jom-Bina-Hackathon-Frontend](https://github.com/javesonfrancoisliu/ILMUcode-Jom-Bina-Hackathon-Frontend).

## Documentation

| Doc | What it covers |
|---|---|
| [`docs/api.md`](docs/api.md) | Frozen API contract: auth, conventions, error envelope, endpoint index, payloads, privacy rules |
| [`docs/backend-architecture.md`](docs/backend-architecture.md) | Stack, folder layout, request pipeline, quota/contact/matching services, data model, local setup, env vars, deploy |
| [`docs/p1-p2-tasks.md`](docs/p1-p2-tasks.md) | P1/P2 ownership, day-by-day tasks, backend gates, feature allocation, checkpoints, definition of done |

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
python -m app.seed
uvicorn app.main:app --reload --port 8000
```

API docs: <http://localhost:8000/docs>

## Quality checks

```bash
ruff check .
mypy app tests
pytest -q
```

## Rules

- Bearer JWT only — no cookies.
- Money is integer **sen** in every payload.
- Contact fields are only returned by `POST /units/{id}/contact-request`.
- Quota violations return `402`.
- `MATCH_AGENT_ENABLED=false` must still complete a match run.
