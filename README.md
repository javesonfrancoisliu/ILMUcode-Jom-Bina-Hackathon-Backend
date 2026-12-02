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
python -m app.seed
uvicorn app.main:app --reload --port 8000
```

API docs: <http://localhost:8000/docs>

## Rules

- Bearer JWT only — no cookies.
- Money is integer **sen** in every payload.
- Contact fields are only returned by `POST /units/{id}/contact-request`.
- Quota violations return `402`.
- `MATCH_AGENT_ENABLED=false` must still complete a match run.
