# RentAja Backend Architecture

> Backend-only reference for the RentAja marketplace.
> Extracted from [`RentAja-Tech-and-Wireframes.md`](./RentAja-Tech-and-Wireframes.md) (§2, §4, §5, §10–§12).

## 1. Stack

| Layer | Choice | Purpose |
|---|---|---|
| API | FastAPI 0.115.x, Python 3.12 | Async API, typed schemas, OpenAPI docs |
| ORM | SQLAlchemy 2.0.x + Alembic | Models + real migrations |
| DB | PostgreSQL 16 | Relational state, advisory locks |
| Cache | Redis / Key Value (optional) | Match result cache |
| Auth | Clerk + Bearer JWT | Cross-domain auth without cookies |
| AI | ILMU `ilmu-glm-5.3` (DeepSeek fallback) via `openai` SDK | Rerank + explain |
| Agent loop | Custom async tool loop | Explicit, debuggable, no framework |
| Payments | Stripe Checkout (test) | Agent plans, quote packs |
| Photos | Cloudinary unsigned preset | Upload + transforms |
| Email | Resend | Notifications |
| CI | GitHub Actions | Lint, typecheck, tests, build |
| Host | Render (Python web service + managed Postgres) | API + DB |

**Pin:** Python 3.12, FastAPI 0.115.x, SQLAlchemy 2.0.x.

## 2. Folder layout

```text
apps/api/
├── app/
│   ├── main.py                       # app factory, CORS, routers
│   ├── core/
│   │   ├── config.py                 # pydantic-settings
│   │   ├── security.py               # JWKS verify, role guards
│   │   ├── logging.py                # structlog + request id
│   │   └── ratelimit.py
│   ├── db.py                         # engine, session dependency
│   ├── models/                       # SQLAlchemy tables
│   ├── schemas/                      # Pydantic in/out
│   ├── routers/
│   │   ├── me.py  units.py  matches.py
│   │   ├── inquiries.py  quotes.py
│   │   ├── contacts.py
│   │   ├── billing.py  webhooks.py  admin.py
│   │   └── health.py
│   └── services/
│       ├── matching/
│       │   ├── agent.py              # tool loop
│       │   ├── tools.py              # search_units, search_roommates, get_unit
│       │   ├── scoring.py            # deterministic rubric
│       │   ├── prompts.py
│       │   └── schema.py             # LLM output contract
│       ├── quota.py
│       ├── listings.py
│       └── contacts.py               # reveal rules, rate limits
├── alembic/
├── tests/
└── evals/                            # golden-set match evaluation
```

If this repo is backend-only, the API can live at the repository root instead of `apps/api/` — keep the same `app/`, `alembic/`, `tests/`, `evals/` structure.

## 3. Request pipeline

```text
CORS → request-id + log → JWT verify → rate limit
     → Pydantic validation → router → service → repository → DB
     → response model → structured log (latency, status, trace_id)
```

| Step | Where | Failure |
|---|---|---|
| CORS | `main.py` | Origin not in allowlist → `403` |
| Auth | `core/security.py` | Invalid/expired JWT → `401` |
| Role | route dependency | Wrong role → `403` |
| Ownership | service layer | Not the owner → `404` (not `403`, to avoid leaking existence) |
| Validation | Pydantic schema | `422` with field details |
| Rate limit | `core/ratelimit.py` | `429` |

## 4. Object-level authorization

Every agent mutation resolves the unit and checks `property.agent_id == current_user.agent_id`. Contact inbox queries always scope to the agent's own units. Admin routes require `role == "admin"` and write an audit entry.

```python
async def get_owned_unit(db: Session, unit_id: UUID, user: User) -> Unit:
    unit = await db.get(Unit, unit_id)
    if not unit:
        raise NotFound()
    agent = await get_agent(db, user.id)
    if unit.property.agent_id != agent.id:
        raise NotFound()          # do not reveal that it exists
    return unit
```

## 5. Quota enforcement

```python
async def assert_can_publish(db: Session, agent_id: UUID) -> None:
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:a))"),
                     {"a": str(agent_id)})
    plan = await get_active_plan(db, agent_id)
    used = await db.scalar(text("""
        SELECT count(*) FROM units u
        JOIN properties p ON p.id = u.property_id
        WHERE p.agent_id = :a AND u.status = 'published'
    """), {"a": str(agent_id)})
    if used >= plan.listing_limit:
        raise QuotaExceeded(code="LISTING_LIMIT_REACHED",
                            details={"limit": plan.listing_limit, "used": used})
```

- Lock first, then count, then insert/update. Two concurrent publishes cannot both pass.
- On violation return **HTTP 402** with the structured payload.
- Plans change only from a verified Stripe webhook, keyed by event id for idempotency.

## 6. Contact-request service

```python
async def request_contact(db, unit_id, student, share_phone: bool):
    unit = await get_published_unit(db, unit_id)
    agent = unit.property.agent

    if not agent.contact_enabled:
        raise ContactDisabled()

    # one active request per student–unit, 30-day cooldown
    existing = await db.scalar(select(ContactRequest).where(
        ContactRequest.student_id == student.id,
        ContactRequest.unit_id == unit_id,
        ContactRequest.created_at > now() - timedelta(days=30),
    ))
    if existing:
        raise ContactLimitReached()

    # daily caps
    await assert_daily_limit(db, student.id, "contact_request", 10)

    req = ContactRequest(
        student_id=student.id, unit_id=unit_id, agent_id=agent.id,
        share_phone=share_phone, status="new",
    )
    db.add(req)
    await db.flush()

    audit(db, actor=student, action="contact_requested",
          entity="contact_request", entity_id=req.id)

    return ContactCard(
        agent_name=agent.display_name,
        agency=agent.agency_name,
        ren=agent.ren_number,
        phone=agent.phone if agent.phone_enabled else None,
        whatsapp=agent.whatsapp if agent.whatsapp_enabled else None,
        email=agent.email if agent.email_enabled else None,
        hours=agent.office_hours,
        request_id=req.id,
    )
```

- The contact card is built **server-side** from `agent_profiles`; it is never stored on the unit or bundle.
- Reveal is immediate and logged. The agent is notified asynchronously (email + inbox row).
- `share_phone` controls whether the student's number is attached to the request the agent sees.
- Response header: `Cache-Control: no-store`.

## 7. Matching service

```text
run(student_id):
  profile = load_profile(student_id)
  if required_fields_missing(profile):
      return { status: "needs_input", questions: [...] }

  units     = search_units(hard_filters(profile))
  roommates = search_roommates(profile)
  units     = deterministic_rank(units)[:8]
  roommates = deterministic_rank(roommates)[:12]

  if not units or not roommates:
      return { status: "no_match", relax: [...] }

  ranked  = llm_rank_and_explain(profile, units, roommates)   # tool loop
  bundles = validate_and_fact_check(ranked, units, roommates)
  persist(run, bundles)
  return { status: "complete", bundles }
```

- Max 6 tool calls, 45 s wall clock, 30k in / 4k out tokens.
- Output validated against a JSON schema; one repair attempt; then deterministic fallback.
- `MATCH_AGENT_ENABLED=false` is a hard kill switch.
- The bundle payload contains an `agent` summary only (name, agency, verified, response time) — **never** phone, WhatsApp, or email.
- Fact-check every LLM claim against the unit record before persisting.
- Treat the student bio as untrusted data; never let it change instructions.

## 8. Webhooks

| Webhook | Source | Effect |
|---|---|---|
| `POST /webhooks/stripe` | Stripe | Verify `Stripe-Signature`, dedupe by event id, update plan or quote credits |

Never fulfil a payment from the browser's success screen.

## 9. Data model

```mermaid
erDiagram
    USERS ||--o| STUDENT_PROFILES : "has"
    USERS ||--o| AGENT_PROFILES : "has"
    AGENT_PROFILES ||--o{ PROPERTIES : "owns"
    PROPERTIES ||--o{ UNITS : "contains"
    UNITS ||--o{ UNIT_PHOTOS : "has"
    UNITS ||--o{ INQUIRIES : "receives"
    USERS ||--o{ INQUIRIES : "sends"
    INQUIRIES ||--o{ QUOTES : "yields"
    UNITS ||--o{ CONTACT_REQUESTS : "triggers"
    USERS ||--o{ CONTACT_REQUESTS : "makes"
    AGENT_PROFILES ||--o{ CONTACT_REQUESTS : "receives"
    USERS ||--o{ MATCH_RUNS : "starts"
    MATCH_RUNS ||--o{ MATCH_BUNDLES : "returns"
    AGENT_PROFILES ||--o{ SUBSCRIPTIONS : "buys"
```

### Core tables

| Table | Key columns | Notes |
|---|---|---|
| `users` | `id`, `clerk_user_id`, `role`, `email`, `status` | `role ∈ student, agent, admin` |
| `student_profiles` | `user_id`, `university`, `budget_min/max`, `move_in_date`, `lease_months`, `matchable`, `phone`, `prefs jsonb` | `prefs` holds lifestyle answers |
| `agent_profiles` | `user_id`, `agency_name`, `ren_number`, `phone`, `whatsapp`, `office_hours`, `phone_enabled`, `whatsapp_enabled`, `email_enabled`, `contact_enabled`, `verified_at` | Contact channels are opt-in per field |
| `properties` | `id`, `agent_id`, `area`, `address_private`, `lat`, `lng`, `verified` | Public address is approximate |
| `units` | `id`, `property_id`, `rent_sen`, `deposit_months`, `available_from`, `min_lease_months`, `gender_policy`, `status`, `amenities jsonb` | `status ∈ draft, published, paused, rented, archived` |
| `unit_photos` | `unit_id`, `url`, `position` | Minimum 3 to publish |
| `subscriptions` | `agent_id`, `plan_id`, `status`, `period_end` | One active per agent |
| `plans` | `id`, `listing_limit`, `quote_allowance` | Seed: free / starter / pro / agency |
| `credit_entries` | `agent_id`, `delta`, `reason`, `ref_id` | Append-only quote credits |
| `match_runs` | `id`, `student_id`, `status`, `steps jsonb`, `fallback`, `tokens`, `latency_ms` | `status ∈ queued, running, complete, needs_input, no_match, failed` |
| `match_bundles` | `id`, `run_id`, `unit_id`, `roommate_ids uuid[]`, `unit_fit`, `roommate_fit`, `score`, `why`, `tradeoffs`, `verify_next` | Max 3 per run; no contact fields |
| `inquiries` | `id`, `unit_id`, `student_id`, `intent`, `status` | One active per student–unit pair |
| `quotes` | `id`, `inquiry_id`, `rent_sen`, `deposit_sen`, `expires_at`, `status` | 72 h expiry |
| `contact_requests` | `id`, `student_id`, `agent_id`, `unit_id`, `share_phone`, `status`, `created_at`, `contacted_at`, `closed_at` | `status ∈ new, contacted, closed` |
| `audit_logs` | `actor_id`, `entity`, `entity_id`, `action`, `before/after jsonb` | Every sensitive write |

### Conventions

- IDs: UUID v7, stored as `uuid`, returned as strings.
- Money: integer **sen** (RM 1 = 100), never floats.
- Timestamps: `timestamptz`, UTC. Calendar dates: `date`.
- Soft state: status columns, no hard deletes for listings or contact history.
- `jsonb` only for flexible preference blobs; anything queried or money-related gets a column.
- **Contact data lives on `agent_profiles` only.** No denormalised copies on units or bundles.

## 10. Local setup

```bash
# Database
docker compose up -d postgres

# Backend
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
python -m app.seed
uvicorn app.main:app --reload --port 8000
# docs at http://localhost:8000/docs
```

Seed accounts (password `Demo1234!`): `aina@student.demo`, `daniel@student.demo`, `faizal@agent.demo`, `admin@rentaja.demo`.

## 11. Environment variables (backend)

| Variable | Notes |
|---|---|
| `DATABASE_URL` | injected by Render |
| `ILMU_API_KEY` | **never** expose to the frontend (primary LLM) |
| `ILMU_BASE_URL` | `https://api.ilmu.ai/v1` |
| `ILMU_MODEL` | `ilmu-glm-5.3` |
| `DEEPSEEK_API_KEY` | **never** expose to the frontend (fallback LLM) |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` |
| `DEEPSEEK_MODEL` | `deepseek-chat` |
| `CLERK_JWKS_URL` | JWT verify |
| `CLERK_ISSUER` | JWT verify |
| `CORS_ORIGINS` | Vercel origin + localhost |
| `STRIPE_SECRET_KEY` | agent plans, test mode |
| `STRIPE_WEBHOOK_SECRET` | webhook signature |
| `RESEND_API_KEY` | email |
| `MATCH_AGENT_ENABLED` | kill switch |
| `CONTACT_REQUESTS_ENABLED` | contact reveal kill switch |
| `MATCH_TIMEOUT_SECONDS` | `45` |

Copy `.env.example` to `.env` locally. Never commit `.env`.

## 12. Deploy

```mermaid
flowchart LR
    P["Push to main"] --> CI["GitHub Actions<br/>lint · typecheck · test · build"]
    CI -->|pass| R["Render deploy<br/>alembic upgrade head"]
    CI -->|fail| X["Blocked"]
    R --> H["/healthz"]
    H --> L["Live"]
```

- Migrations run as a release command, never at app startup with multiple workers.
- Rollback: Render previous deploy; keep migrations backward-compatible for one release.
- **Render free tier sleeps after 15 min.** First request can take 30–60 s. Ping `/healthz` every 10 minutes on demo day.

## 13. Gotchas

| Area | Problem | Fix |
|---|---|---|
| Auth | Cross-domain cookies fail between `vercel.app` and `onrender.com` | Bearer JWT only; no cookies |
| CORS | Browser calls Render directly | Explicit `CORS_ORIGINS` allowlist + `Authorization` header allowed |
| AI latency | 8–30 s per run | Async run + polling; 45 s timeout; deterministic fallback |
| AI output | Malformed JSON | JSON schema validation + one repair + fallback |
| LLM facts | Invented amenities | Fact-check every claim against the unit record before saving |
| LLM contact leak | Model invents a phone number | Agent contact is never in the prompt; only the contact endpoint returns it |
| Quota | Two clicks race past the cap | `pg_advisory_xact_lock` inside the publish transaction |
| Contact abuse | Scraping every agent's number | Server-side reveal, 1 per unit per 30 days, 10/day per student |
| Contact caching | Contact details stuck in CDN or query cache | No-store on the request endpoint; short query stale time |
| Contact opt-out | Agent wants calls only, no WhatsApp | Per-channel toggles on `agent_profiles` |
| Money | Floating-point drift | Integer sen everywhere; format only in the UI |
| Time | Timezone bugs in availability | Store `timestamptz` UTC; render in `Asia/Kuala_Lumpur` |
| Webhooks | Duplicate delivery | Dedupe on Stripe `event.id`; idempotency keys |
| Cold start | Render sleeps | Ping `/healthz`; warm before demo |
| Photos | Broken images after redeploy | Cloudinary, not local disk |
| Prompts | User bio injects instructions | Treat bio as untrusted data; schema-enforced output |
| Migrations | Schema drift | Alembic only; no `create_all` outside tests |

## 14. Build order

Dependency-first. Each step should end with something visible end-to-end.

| # | Build | Depends on | Done when |
|---|---|---|---|
| 1 | Repo skeleton, CI, envs, hello-world on Render | — | URL returns 200 |
| 2 | DB schema + migrations + seed script | 1 | `alembic upgrade head` + seed works |
| 3 | Auth: Clerk on web, JWKS verify on API, `users` row | 1, 2 | Signed-in user resolves on the API |
| 4 | Units/properties CRUD + photo upload + public list | 2, 3 | Seeded unit visible on Discover |
| 5 | Publish endpoint + quota check + 402 | 4 | 6th publish blocked |
| 6 | Student profile + onboarding autosave | 2, 3 | Preferences persist |
| 7 | Match run (rules only) + polling + bundles table | 2, 5, 6 | 3 bundles from code, no AI |
| 8 | ILMU tool loop + DeepSeek fallback + schema + fact-check | 7 | Explained bundles, AI on/off |
| 9 | Inquiries + quotes + credit ledger | 5 | Quote sent, credit decremented |
| 10 | Agent profile contact channels + verification | 3 | Verified badge, channels saved |
| 11 | Contact request endpoint + reveal gating + limits | 4, 10 | Phone/WhatsApp/email revealed once |
| 12 | Agent contact inbox + status updates | 11 | Request visible, marked contacted |
| 13 | Billing plans + upgrade flow | 5 | 402 → upgrade → publish |
| 14 | Admin verification + listing moderation | 3, 4 | Agent approved, listing hidden |

**Rule:** never start step 8 before step 7 is green. The AI is an upgrade to a working path, not the path itself.
