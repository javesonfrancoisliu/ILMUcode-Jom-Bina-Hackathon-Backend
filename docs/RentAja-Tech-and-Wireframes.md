# RentAja — Tech & Wireframe Build Guide

> The developer-facing half of the documentation: stack, architecture, data model, API contracts, and wireframes mapped to frontend components and backend endpoints.

| Field | Value |
|---|---|
| Document | Tech & Wireframe Build Guide (v1.1) |
| Companion | `RentAja-Product-Documentation.md` (product, flows, delivery plan) |
| Frontend | Next.js 15 (App Router) + TypeScript on Vercel |
| Backend | FastAPI (Python 3.12) on Render |
| AI | DeepSeek `deepseek-chat` |
| Database | PostgreSQL 16 on Render |

---

## Contents

1. [System at a glance](#1-system-at-a-glance)
2. [Stack](#2-stack)
3. [Frontend architecture](#3-frontend-architecture)
4. [Backend architecture](#4-backend-architecture)
5. [Data model](#5-data-model)
6. [API contract](#6-api-contract)
7. [Wireframes → components → endpoints](#7-wireframes--components--endpoints)
8. [Three end-to-end traces](#8-three-end-to-end-traces)
9. [Screen / API matrix](#9-screen--api-matrix)
10. [Local setup and deploy](#10-local-setup-and-deploy)
11. [Build order](#11-build-order)
12. [Gotchas](#12-gotchas)

---

## 1. System at a glance

```mermaid
flowchart LR
    subgraph B["Browser"]
        UI["Next.js client<br/>forms · polling"]
    end

    subgraph V["VERCEL"]
        N["Next.js 15<br/>SSR + route protection"]
    end

    subgraph R["RENDER"]
        F["FastAPI /api/v1<br/>rules · quotas · contact gating"]
        DB[("PostgreSQL 16")]
        KV[("Key Value<br/>optional")]
    end

    subgraph D["DEEPSEEK"]
        M["deepseek-chat<br/>tools + JSON"]
    end

    subgraph X["External"]
        CL["Clerk"]
        ST["Stripe — agent plans"]
        CD["Cloudinary"]
        RS["Resend"]
    end

    UI -->|"1 HTTPS page"| N
    UI -->|"2 JSON + Bearer JWT"| F
    N -->|"3 public data"| F
    F -->|"4 SQL"| DB
    F -->|"5 cache"| KV
    F -->|"6 chat completions<br/>key server-side only"| M
    M -->|"7 ranked JSON"| F
    N --> CL
    F -->|"verify JWT"| CL
    F -->|"checkout"| ST
    ST -->|"signed webhook"| F
    UI -->|"direct upload"| CD
    F --> RS
```

| Piece | Service | Responsibility |
|---|---|---|
| Shopfront | Vercel + Next.js | Pages, forms, auth screens, polling UI |
| API | Render + FastAPI | Validation, rules, quotas, matching, contact gating |
| Database | Render Postgres | All durable state |
| AI | DeepSeek | Ranking + written explanations only |
| Auth | Clerk | Identity, JWT issuance |
| Payments | Stripe (test) | Agent plans and quote packs |
| Photos | Cloudinary | Upload + delivery |
| Email | Resend | Contact-request and match notifications |

**Hard rules**

- The DeepSeek key, database URL, and Stripe secret exist **only on Render**.
- The browser calls Render directly with a Bearer JWT. No Next.js proxy for data.
- The LLM never decides money, permissions, quotas, or contact reveals — code does.
- Every LLM claim is fact-checked against the database before display.
- **Contact fields never appear in list, search, or bundle payloads.** They are returned only by the contact-request endpoint.

### Request lifecycle (match run)

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser
    participant V as Vercel
    participant F as FastAPI
    participant DB as Postgres
    participant DS as DeepSeek

    B->>V: GET /match
    V-->>B: HTML + RSC payload
    B->>F: POST /matches/run (Bearer JWT)
    F->>DB: INSERT match_runs (queued)
    F-->>B: 202 { run_id }
    loop every 1.5s
        B->>F: GET /matches/runs/{id}
        F-->>B: { status, steps[] }
    end
    F->>DB: load profile + units + roommates
    F->>F: hard filters + deterministic score
    F->>DS: shortlist + instructions
    DS-->>F: tool calls
    F->>DB: run tool queries
    F->>DS: tool results
    DS-->>F: scored bundles + reasons
    F->>F: schema validate + fact check
    F->>DB: persist bundles, tokens, latency
    B->>F: GET /matches/runs/{id}
    F-->>B: complete + bundles
```

---

## 2. Stack

| Layer | Choice | Purpose |
|---|---|---|
| Frontend | Next.js 15 App Router, TypeScript | Routes, SSR for public pages, fast iteration |
| Styling | Tailwind CSS + shadcn/ui | Tokens + accessible components |
| Forms | React Hook Form + Zod | Client validation mirroring Pydantic |
| Data | TanStack Query | Cache, polling, invalidation |
| Auth | Clerk + Bearer JWT | Cross-domain auth without cookies |
| Backend | FastAPI 0.11x, Python 3.12 | Async API, typed schemas, OpenAPI docs |
| ORM | SQLAlchemy 2.0 + Alembic | Models + real migrations |
| DB | PostgreSQL 16 | Relational state, advisory locks |
| Cache | Redis / Key Value (optional) | Match result cache |
| AI | DeepSeek `deepseek-chat` | Rerank + explain |
| Agent loop | Custom async tool loop | Explicit, debuggable, no framework |
| Payments | Stripe Checkout (test) | Agent plans, quote packs |
| Photos | Cloudinary unsigned preset | Upload + transforms |
| Email | Resend | Notifications |
| CI | GitHub Actions | Lint, typecheck, tests, build |

**Versions to pin:** Node 20+, Python 3.12, Next 15.x, FastAPI 0.115.x, SQLAlchemy 2.0.x, `openai` SDK (DeepSeek is OpenAI-compatible).

---

## 3. Frontend architecture

### 3.1 Folder layout

```text
apps/web/
├── app/
│   ├── (public)/
│   │   ├── page.tsx                  # landing
│   │   ├── units/[id]/page.tsx       # public unit detail
│   │   └── sign-in/[[...rest]]/      # Clerk
│   ├── (student)/
│   │   ├── onboarding/student/
│   │   ├── discover/page.tsx
│   │   ├── match/page.tsx
│   │   ├── match/[bundleId]/page.tsx
│   │   ├── inbox/[threadId]/page.tsx
│   │   └── contact/[requestId]/page.tsx
│   ├── (agent)/agent/
│   │   ├── page.tsx                  # dashboard
│   │   ├── listings/page.tsx
│   │   ├── listings/new/page.tsx
│   │   ├── inquiries/page.tsx
│   │   ├── contact-requests/page.tsx
│   │   └── billing/page.tsx
│   ├── (admin)/admin/
│   │   ├── verifications/page.tsx
│   │   └── listings/page.tsx
│   ├── layout.tsx
│   └── globals.css
├── components/
│   ├── ui/                           # shadcn primitives
│   ├── match/
│   │   ├── AgentTrace.tsx
│   │   ├── BundleCard.tsx
│   │   └── ScoreBar.tsx
│   ├── listing/
│   │   ├── UnitCard.tsx
│   │   ├── ListingForm.tsx
│   │   ├── QuotaMeter.tsx
│   │   └── AgentCard.tsx
│   ├── contact/
│   │   ├── ContactRevealSheet.tsx
│   │   └── ContactRequestRow.tsx
│   └── layout/AppShell.tsx
├── lib/
│   ├── api.ts                        # fetch wrapper + ApiError
│   ├── auth.ts                       # token helper
│   ├── queries.ts                    # query keys + hooks
│   └── schemas.ts                    # Zod mirrors
└── middleware.ts                     # Clerk route guard
```

### 3.2 Data access in one file

Every network call goes through `lib/api.ts`. No component calls `fetch` directly.

```ts
// lib/api.ts
export class ApiError extends Error {
  constructor(public status: number, public body: {
    code: string; message: string; details?: unknown; trace_id?: string;
  }) { super(body.message); }
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const token = await getToken();                 // Clerk
  const res = await fetch(`${process.env.NEXT_PUBLIC_API_URL}/api/v1${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...init?.headers,
    },
  });
  if (!res.ok) throw new ApiError(res.status, await res.json());
  return res.status === 204 ? (undefined as T) : res.json();
}
```

### 3.3 Query keys and hooks

```ts
// lib/queries.ts
export const qk = {
  unit:      (id: string) => ["unit", id] as const,
  units:     (f: Filters) => ["units", f] as const,
  run:       (id: string) => ["match-run", id] as const,
  bundle:    (id: string) => ["bundle", id] as const,
  dashboard: ()           => ["agent-dashboard"] as const,
  contacts:  ()           => ["agent-contacts"] as const,
  contact:   (id: string) => ["contact", id] as const,
};

export function useMatchRun(runId?: string) {
  return useQuery({
    queryKey: qk.run(runId!),
    queryFn: () => api<MatchRun>(`/matches/runs/${runId}`),
    enabled: !!runId,
    refetchInterval: (q) =>
      q.state.data?.status === "complete" ? false : 1500,
  });
}
```

**Rules**

- Server Components for public pages (`/`, `/units/[id]`) and first paint.
- Client Components + TanStack Query for authenticated, interactive screens.
- Poll every **1500 ms** while a match run is active; stop on completion or unmount.
- Optimistic updates only for low-risk actions: save unit, read receipt.
- Invalidate `qk.contacts()` after a status change; invalidate the unit query after publish.
- **Never** cache contact details longer than the session; they are fetched on demand.

### 3.4 Auth flow

```text
Clerk session (Vercel)
  → getToken() returns a short-lived JWT
  → api() attaches Authorization: Bearer <jwt>
  → FastAPI verifies via Clerk JWKS
  → local users row resolved from clerk_user_id
```

`middleware.ts` protects route groups by role. The backend never trusts the route guard — it re-checks role and ownership on every request.

### 3.5 Error routing

| Backend code | Frontend behaviour |
|---|---|
| `LISTING_LIMIT_REACHED`, `QUOTE_LIMIT_REACHED` | Open the upgrade sheet |
| `CONTACT_LIMIT_REACHED` | "You already requested this agent. Try again in 30 days." |
| `CONTACT_DISABLED` | "This agent has not enabled contact yet." |
| `UNAUTHORIZED` | Redirect to sign-in |
| `FORBIDDEN` | 403 page |
| `VALIDATION_ERROR` | Field-level messages from `details` |
| Anything else | Toast + `trace_id` for support |

---

## 4. Backend architecture

### 4.1 Folder layout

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

### 4.2 Request pipeline

```text
CORS → request-id + log → JWT verify → rate limit
     → Pydantic validation → router → service → repository → DB
     → response model → structured log (latency, status, trace_id)
```

| Step | Where | Failure |
|---|---|---|
| CORS | `main.py` | Origin not in allowlist → 403 |
| Auth | `core/security.py` | Invalid/expired JWT → 401 |
| Role | route dependency | Wrong role → 403 |
| Ownership | service layer | Not the owner → 404 (not 403, to avoid leaking existence) |
| Validation | Pydantic schema | 422 with field details |
| Rate limit | `core/ratelimit.py` | 429 |

### 4.3 Object-level authorization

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

### 4.4 Quota enforcement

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

### 4.5 Contact-request service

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

### 4.6 Matching service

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
- The bundle payload contains `agent` summary only (name, agency, verified, response time) — **never** phone, WhatsApp, or email.

### 4.7 Webhooks

| Webhook | Source | Effect |
|---|---|---|
| `POST /webhooks/stripe` | Stripe | Verify `Stripe-Signature`, dedupe by event id, update plan or quote credits |

Never fulfil a payment from the browser's success screen.

---

## 5. Data model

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

**Conventions**

- IDs: UUID v7, stored as `uuid`, returned as strings.
- Money: integer **sen** (RM 1 = 100), never floats.
- Timestamps: `timestamptz`, UTC. Calendar dates: `date`.
- Soft state: status columns, no hard deletes for listings or contact history.
- `jsonb` only for flexible preference blobs; anything queried or money-related gets a column.
- **Contact data lives on `agent_profiles` only.** No denormalised copies on units or bundles.

---

## 6. API contract

**Base:** `https://<service>.onrender.com/api/v1`
**Auth:** `Authorization: Bearer <jwt>` on everything except public listing reads and health.
**Content:** JSON in, JSON out. `204` for empty success.

### 6.1 Conventions

| Topic | Rule |
|---|---|
| Pagination | `?limit=20&cursor=<opaque>` → `{ "data": [...], "next_cursor": "..." }` |
| Errors | `{ "code", "message", "details", "trace_id" }` |
| Dates | ISO 8601 UTC strings; `YYYY-MM-DD` for calendar dates |
| Money | Integer sen in payloads; the UI formats RM |
| Idempotency | `Idempotency-Key` required on checkout and quote-pack |
| Filtering | Explicit query params, never a free-form query string |
| Versioning | Path prefix `/api/v1` |
| Privacy | Contact fields are only returned by `POST /units/{id}/contact-request` |

### 6.2 Endpoint index

| Group | Method + path | Auth |
|---|---|---|
| Me | `GET /me`, `PUT /me/profile`, `PATCH /me/profile/visibility` | Student |
| Agent profile | `PUT /me/agent-profile`, `POST /verification/agent` | Agent |
| Units public | `GET /units`, `GET /units/{id}` | Public |
| Units agent | `POST /properties`, `POST /units`, `PATCH /units/{id}`, `POST /units/{id}/publish`, `GET /agent/units`, `GET /agent/dashboard` | Agent |
| Match | `POST /matches/run`, `GET /matches/runs/{id}`, `GET /matches/{id}`, `POST /matches/{id}/feedback`, `POST /matches/{id}/intro`, `POST /intros/{id}/respond` | Student |
| Inquiry | `POST /inquiries`, `GET /agent/inquiries` | Student / Agent |
| Quote | `POST /inquiries/{id}/quotes`, `POST /quotes/{id}/accept` | Agent / Student |
| Contact | `POST /units/{id}/contact-request`, `GET /contact-requests/{id}`, `GET /agent/contact-requests`, `POST /agent/contact-requests/{id}/status` | Student / Agent |
| Admin | `GET /admin/verifications`, `PATCH /admin/verifications/{id}`, `GET /admin/listings`, `PATCH /admin/listings/{id}` | Admin |
| Billing | `GET /billing/plan`, `POST /billing/checkout`, `POST /billing/quote-pack` | Agent |
| Webhook | `POST /webhooks/stripe` | Stripe signature |
| System | `GET /healthz`, `GET /stats/public` | Public |

### 6.3 Match run

```http
POST /matches/run
{ "student_id": "me", "force_refresh": false }
→ 202 { "run_id": "mr_01J...", "status": "queued" }
```

```http
GET /matches/runs/mr_01J...
→ 200
{
  "run_id": "mr_01J...",
  "status": "complete",
  "fallback": false,
  "steps": [
    { "label": "Read preferences", "state": "done" },
    { "label": "Searched 30 units", "state": "done" },
    { "label": "Scored 12 roommates", "state": "done" },
    { "label": "Composed 3 bundles", "state": "done" }
  ],
  "bundles": [
    {
      "bundle_id": "mb_01J...",
      "unit_id": "un_204",
      "roommate_ids": ["stu_11ab", "stu_77cd"],
      "unit_fit": 88,
      "roommate_fit": 84,
      "score": 86,
      "band": "strong",
      "why": "RM90 under budget, 12 minutes to Sunway, same quiet hours.",
      "tradeoffs": ["No covered parking"],
      "verify_next": ["Confirm wifi speed"],
      "score_breakdown": { "budget": 92, "commute": 85, "amenities": 78, "lease": 90, "trust": 95 },
      "agent": { "name": "Faizal Properties", "verified": true, "response_time": "~2h" }
    }
  ],
  "missing_info": []
}
```

Note: `agent` carries a summary only. No phone, WhatsApp, or email.

### 6.4 Publish (quota)

```http
POST /units/un_204/publish
→ 200 { "status": "published", "used": 5, "limit": 5 }
```

```http
POST /units/un_205/publish
→ 402
{
  "code": "LISTING_LIMIT_REACHED",
  "message": "Free plan allows 5 active listings.",
  "details": { "limit": 5, "used": 5, "upgrade_url": "/agent/billing" },
  "trace_id": "req_..."
}
```

### 6.5 Send quote

```http
POST /inquiries/inq_123/quotes
{ "rent_sen": 68000, "deposit_sen": 136000, "move_in": "2027-01-10",
  "includes": ["wifi", "water"], "expires_in_hours": 72, "note": "Room 3 is free." }

→ 201
{ "quote_id": "qt_...", "status": "sent", "expires_at": "2026-12-04T14:00:00Z",
  "credits_remaining": 5 }
```

At zero credits: `402 QUOTE_LIMIT_REACHED`.

### 6.6 Request agent contact

```http
POST /units/un_204/contact-request
{ "share_phone": true }

→ 200
{
  "request_id": "cr_01J...",
  "status": "new",
  "agent": {
    "name": "Faizal Properties",
    "agency": "Faizal Properties Sdn Bhd",
    "ren": "REN 12345",
    "phone": "+60123456789",
    "whatsapp": "+60123456789",
    "email": "faizal@faizalprops.my",
    "hours": "Mon-Fri, 9am-6pm",
    "verified": true
  }
}
```

| Failure | Status | Code |
|---|---|---|
| Already requested this unit in 30 days | 409 | `CONTACT_LIMIT_REACHED` |
| Agent disabled contact | 409 | `CONTACT_DISABLED` |
| Unit not published | 404 | `NOT_FOUND` |
| Over 10 requests today | 429 | `RATE_LIMITED` |

### 6.7 Agent contact inbox

```http
GET /agent/contact-requests?status=new
→ 200
{
  "data": [
    { "id": "cr_01J...", "student_name": "Aina", "university": "Sunway",
      "unit": "Sunset Villa · Room 3", "created_at": "2026-12-01T14:02:00Z",
      "status": "new", "phone": "+60111222333" }
  ],
  "next_cursor": null
}
```

```http
POST /agent/contact-requests/cr_01J.../status
{ "status": "contacted" }
→ 200 { "id": "cr_01J...", "status": "contacted" }
```

### 6.8 Stripe webhook

```http
POST /webhooks/stripe
Stripe-Signature: t=...,v1=...
{ "id": "evt_...", "type": "checkout.session.completed", ... }

→ 200 { "received": true }
```

Verify the signature, dedupe on `event.id`, then update the plan or quote credits.

---

## 7. Wireframes → components → endpoints

> Each wireframe is roughly what the user sees. The table below it names the React component that renders each region and the endpoint that feeds it.

### 7.1 Landing — `/`

```text
│  RentAja                              [Sign in] [Get started]│
│  RentAja                              [Sign in] [Get started]│
│  Find the room. Find the roommate. Get the agent.            │
│                                                              │
│  [ I'm a student ]          [ I'm an agent ]                 │
│  ✓ Verified listings  ✓ AI match bundles  ✓ Agent contact    │
│  ✓ Verified listings  ✓ AI match bundles  ✓ Agent contact    │
│  30 rooms · 6 verified agents · 24 student profiles          │
│  30 rooms · 6 verified agents · 24 student profiles          │
└──────────────────────────────────────────────────────────────┘
```

| Region | Component | Data source |
|---|---|---|
| Nav | `layout/AppShell.tsx` | Clerk session |
| Hero CTAs | `app/(public)/page.tsx` | static |
| Trust strip | `components/listing/StatsStrip.tsx` | `GET /stats/public` (server, revalidate 60 s) |

### 7.2 Student onboarding — `/onboarding/student`

```text
│  Step 1 of 3  ●○○                            Save and exit   │
│  Step 1 of 3  ●○○                            Save and exit   │
│  University    [ Sunway University        ▾ ]                │
│  Campus area   [ Bandar Sunway            ▾ ]                │
│  Move-in       [ 10 Jan 2027 ]   Lease [ 12 months ▾ ]       │
│  Budget        RM [500] ──●─────────── RM [750]              │
│  Roommates     ( ) Female  ( ) Male  ( ) No preference       │
│  [x] Only show units that match my preference                │
│                                          [ Continue → ]      │
│                                          [ Continue → ]      │
└──────────────────────────────────────────────────────────────┘
```

| Region | Component | Endpoint |
|---|---|---|
| Step shell | `components/forms/StepShell.tsx` | — |
| Form state | `components/forms/StudentPrefsForm.tsx` | `PUT /me/profile` (debounced 2 s) |
| Consent toggle | `Toggle` in the form | `PATCH /me/profile/visibility` |
| Finish | `useMutation` | `PUT /me/profile` then `POST /matches/run` |

No student ID upload and no admin approval. Preferences are the whole onboarding.

### 7.3 Match Studio — `/match`

```text
│  Your match studio                         [Edit preferences]│
│  Your match studio                          [Edit preferences]│
│  ✓ Read 14 preferences                                       │
│  ✓ Searched 30 rooms within RM750 and 8 km                   │
│  ✓ Scored 12 roommate profiles                               │
│  ● Composing 3 bundles…                                      │
│  ▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓░░░░  78%                                    │
│  ▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓░░░░  78%                                    │
│  Bundle A                                      86  STRONG    │
│  ┌────────────────────────────────────────────────────────┐  │
│  │ [photo]  Sunset Villa | Room 3                         │  │
│  │          RM 680/mo | 12 min to campus                  │  │
│  │          Roommates: Aisyah, Priya                      │  │
│  │          Why: same quiet hours, both non-smokers       │  │
│  │          [ View bundle ]     [ Save ]    [ Skip ]      │  │
│  └────────────────────────────────────────────────────────┘  │
│  Bundle B …                                                  │
│  Bundle C …                                                  │
│  Bundle C …                                                  │
└──────────────────────────────────────────────────────────────┘
```

| Region | Component | Endpoint |
|---|---|---|
| Progress trace | `match/AgentTrace.tsx` | `GET /matches/runs/{id}` poll 1.5 s |
| Bundle card | `match/BundleCard.tsx` | same response |
| Score bar | `match/ScoreBar.tsx` | `score_breakdown` |
| Save / Skip | `BundleCard` actions | `POST /matches/{id}/feedback` |
| Open | route push | `GET /matches/{id}` on the detail page |

**States to build:** loading, success, `needs_input`, `no_match`, `fallback`, error.

### 7.4 Bundle detail — `/match/[bundleId]`

```text
│ ← Back to matches                        Bundle score 86/100 │
│ ← Back to matches                        Bundle score 86/100  │
│ ┌───────────────────────┐  ┌───────────────────────────────┐ │
│ │  [ photo carousel ]   │  │ Sunset Villa · Room 3         │ │
│ │  [1] [2] [3]          │  │ RM 680/mo · deposit 2 months  │ │
│ └───────────────────────┘  └───────────────────────────────┘ │
│  Budget  ▓▓▓▓▓▓▓▓▓░ 92   Roommates                           │
│  Commute ▓▓▓▓▓▓▓▓░░ 85   ┌───────────────────────────────┐   │
│  Amenity ▓▓▓▓▓▓▓░░░ 78   │ Aisyah, 21 · Sunway · 3rd yr  │   │
│  Lease   ▓▓▓▓▓▓▓▓▓░ 90   │ Quiet · non-smoker · clean 4  │   │
│  Trust   ▓▓▓▓▓▓▓▓▓▓ 95   │ [ View profile ]              │   │
│                           └───────────────────────────────┘  │
│  Why this fits            [ Request agent contact ]          │
│  • RM70 under budget      [ Request intro ]                  │
│  • Quiet hours match      [ Inquire ]                        │
│  • Quiet hours match      [ Inquire ]                         │
└──────────────────────────────────────────────────────────────┘
```

| Region | Component | Endpoint |
|---|---|---|
| Summary + scores | `match/BundleDetail.tsx` | `GET /matches/{bundleId}` |
| Roommate card | `match/RoommateCard.tsx` | masked fields in bundle |
| Request agent contact | `contact/ContactRevealSheet.tsx` | `POST /units/{id}/contact-request` |
| Request intro | `useMutation` | `POST /matches/{id}/intro` |
| Inquire | `useMutation` | `POST /inquiries` |

**Privacy:** the bundle carries an agent summary (name, verified, response time) but no contact fields.

### 7.5 Unit detail + inquiry — `/units/[id]`

```text
│  [ photo grid 2×2 ]                                          │
│  [ photo grid 2×2 ]                                          │
│  Sunset Villa · Room 3                    RM 680 / month     │
│  Bandar Sunway · 1.2 km to Sunway University                 │
│  ✓ Verified listing   ✓ Verified agent (REN 12345)           │
│                                                              │
│  Room 9 m² · furnished   Utilities: water, wifi included     │
│  Available 10 Jan 2027 · min 6 months                        │
│  House rules: no smoking · quiet after 11pm                  │
│                                                              │
│  [ Ask a question ]  [ Request agent contact ]  [ ♥ Save ]   │
│  [ Ask a question ]  [ Request agent contact ]  [ ♥ Save ]   │
│  Faizal Properties · REN 12345 · replies in ~2h              │
│  Faizal Properties · REN 12345 · replies in ~2h              │
└──────────────────────────────────────────────────────────────┘
```

| Region | Component | Endpoint |
|---|---|---|
| Gallery + facts | `listing/UnitDetail.tsx` | `GET /units/{id}` |
| Agent summary | `listing/AgentCard.tsx` | included (no contact fields) |
| Ask / quote | `listing/InquirySheet.tsx` | `POST /inquiries` with `intent` |
| Request contact | `contact/ContactRevealSheet.tsx` | `POST /units/{id}/contact-request` |
| Save | `useMutation` optimistic | `POST/DELETE /saved-units/{id}` |

### 7.6 Agent dashboard — `/agent`

```text
│  Faizal Properties        Plan: FREE      Listings 4/5 ▓▓░   │
│  [ Contact inbox ·3 ]     [ Upgrade ]     Quotes 6/10        │
│  [ Contact inbox ·3 ]     [ Upgrade ]     Quotes 6/10        │
│  Views 1,284   Inquiries 37   Quotes 12   Contacts 8         │
│  Views 1,284   Inquiries 37   Quotes 12   Contacts 8          │
│  One slot left on Free. Starter unlocks 15 listings →        │
│  One slot left on Free. Starter unlocks 15 listings →        │
│  Your listings                              [ + New listing ]│
│  Sunset Villa · Room 3   RM680  Published  4 inq   ⋯         │
│  Vista Heights · Room 2  RM720  Published  2 inq   ⋯         │
│  Vista Heights · Room 2  RM720  Published  2 inq   ⋯         │
└──────────────────────────────────────────────────────────────┘
```

| Region | Component | Endpoint |
|---|---|---|
| Quota chips | `listing/QuotaMeter.tsx` | `GET /agent/dashboard` |
| Stat cards | `agent/StatCards.tsx` | same |
| Contact badge | `layout/AppShell.tsx` | `GET /agent/contact-requests?status=new` |
| Listings table | `listing/ListingsTable.tsx` | `GET /agent/units` |
| Upgrade | `billing/UpgradeModal.tsx` | `POST /billing/checkout` |

### 7.7 New listing — `/agent/listings/new`

```text
│  New listing                    Step 2 of 3  Property ▸ Unit │
│  New listing                    Step 2 of 3  Property ▸ Unit │
│  Unit name   [ Room 3                  ]                     │
│  Monthly rent RM [ 680 ]    Deposit [ 2 ] months             │
│  Available    [ 10 Jan 2027 ]   Min lease [ 6 ] months       │
│  Policy       ( ) Any   (•) Female only   ( ) Male only      │
│  Amenities    [x] wifi  [x] aircon  [ ] parking  [x] desk    │
│  Photos       [ + Upload ]   3 / 10   (min 3)                │
│  House rules  [ no smoking, quiet after 11pm            ]    │
│                                                              │
│  This unit is inside your Free limit (4/5)                   │
│                                [ Save draft ] [ Publish ]    │
│                                [ Save draft ] [ Publish ]    │
└──────────────────────────────────────────────────────────────┘
```

| Region | Component | Endpoint |
|---|---|---|
| Form | `listing/ListingForm.tsx` | — |
| Upload | `listing/PhotoUploader.tsx` | Cloudinary direct, then `POST /units/{id}/photos` |
| Draft | `useMutation` | `POST /units` |
| Publish | `useMutation` | `POST /units/{id}/publish` → 200 or 402 |
| 402 handler | `UpgradeModal` | `POST /billing/checkout` |

### 7.8 Inquiries & quotes — `/agent/inquiries`

```text
│  Inquiries                 Credits 6/10    [ Buy 10 for RM20]│
│  Inquiries                 Credits 6/10    [ Buy 10 for RM20]│
│  Aina · Sunset Villa Room 3 · 2h ago            86% match    │
│  "Hi, is the room still available for January?"              │
│  ┌────────────────────────────────────────────────────────┐  │
│  │ Rent RM [680]  Deposit [2] months  Move-in [10 Jan]    │  │
│  │ Includes [wifi, water]   Expires in [72] hours         │  │
│  │ Note [ … ]                  [ Send quote · 1 credit ]  │  │
│  └────────────────────────────────────────────────────────┘  │
│  └────────────────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────┘
```

| Region | Component | Endpoint |
|---|---|---|
| Credit meter | `listing/QuotaMeter.tsx` | `GET /agent/quota` |
| Inquiry list | `agent/InquiryList.tsx` | `GET /agent/inquiries` |
| Quote sheet | `agent/QuoteSheet.tsx` | `POST /inquiries/{id}/quotes` |
| Buy credits | `UpgradeModal` | `POST /billing/quote-pack` |

### 7.9 Contact reveal sheet — `/units/[id]` → sheet

```text
│  Contact Faizal Properties                            [ × ]  │
│  Contact Faizal Properties                            [ × ]  │
│  ✓ Verified agent · REN 12345 · SSM 0021                     │
│  Sunset Villa · Room 3                    RM 680 / month     │
│                                                              │
│  Phone     +60 12-345 6789                    [ Call ]       │
│  WhatsApp  +60 12-345 6789                  [ Message ]      │
│  Email     faizal@faizalprops.my              [ Email ]      │
│  Hours     Mon–Fri, 9am–6pm                                  │
│                                                              │
│  [x] Share my name and phone with this agent                 │
│                                    [ Reveal contact ]        │
│                                    [ Reveal contact ]        │
└──────────────────────────────────────────────────────────────┘
```

| Region | Component | Endpoint |
|---|---|---|
| Sheet shell | `contact/ContactRevealSheet.tsx` | — |
| Pre-reveal state | same | agent summary from `GET /units/{id}` |
| Reveal | `useMutation` | `POST /units/{id}/contact-request` |
| Result | same sheet | contact fields from the response |
| Call / WhatsApp | `tel:` and `wa.me` links | — |

**Behaviour:** nothing is revealed until the button is pressed. One request per student–unit per 30 days. The response is not cached across users.

### 7.10 Agent contact inbox — `/agent/contact-requests`

```text
│  Contact requests                            [ All ] [ New ] │
│  Contact requests                            [ All ] [ New ] │
│  ● Aina · Sunway · Sunset Villa Room 3 · 12 min ago          │
│    [ Call ]  [ WhatsApp ]  [ Mark contacted ]                │
│    [ Call ]  [ WhatsApp ]  [ Mark contacted ]                │
│  ✓ Daniel · UM · Vista Heights Room 2 · 2h ago               │
│    Contacted 2h ago                                          │
│    Contacted 2h ago                                          │
│  ✓ Priya · Sunway · Sunset Villa Room 1 · yesterday          │
│    Closed — viewing booked                                   │
│    Closed — viewing booked                                   │
└──────────────────────────────────────────────────────────────┘
```

| Region | Component | Endpoint |
|---|---|---|
| Filter tabs | `contact/ContactInbox.tsx` | `GET /agent/contact-requests?status=` |
| Row | `contact/ContactRequestRow.tsx` | same |
| Call / WhatsApp | deep links | student number if `share_phone` |
| Mark contacted | `useMutation` | `POST /agent/contact-requests/{id}/status` |

### 7.11 Admin — `/admin`

```text
│  Admin · Trust & Safety      [Verifications] [Listings]      │
│  Admin · Trust & Safety      [Verifications] [Listings]      │
│  Faizal Properties · REN 12345 · SSM 0021  [Approve][Reject] │
│  Urban Nest · REN 55221 · SSM 0087        [Approve][Reject]  │
│  Urban Nest · REN 55221 · SSM 0087        [Approve][Reject] │
│  Flagged listings (2)                                        │
│  Room @ Bangi · duplicate photos · 2 reports  [Hide] [Keep]  │
│  Room @ Setapak · rent outlier · 1 report     [Hide] [Keep]  │
│  Room @ Setapak · rent outlier · 1 report     [Hide] [Keep]  │
└──────────────────────────────────────────────────────────────┘
```

| Region | Component | Endpoint |
|---|---|---|
| Verification queue | `admin/VerificationTable.tsx` | `GET /admin/verifications?status=pending` |
| Approve / reject | `useMutation` | `PATCH /admin/verifications/{id}` |
| Flagged listings | `admin/ListingModeration.tsx` | `GET /admin/listings?flagged=true` |
| Hide / keep | `useMutation` | `PATCH /admin/listings/{id}` |

---

## 8. Three end-to-end traces

### 8.1 Student runs a match

| # | Layer | What happens | File / endpoint |
|---|---|---|---|
| 1 | UI | Student taps "Find my match" | `app/(student)/match/page.tsx` |
| 2 | Hook | `useMutation` posts, stores `run_id` | `lib/queries.ts` |
| 3 | Network | `POST /matches/run` with Bearer JWT | `lib/api.ts` |
| 4 | API | Verify JWT, load profile, insert `match_runs` | `routers/matches.py` |
| 5 | API | Respond `202 { run_id }` immediately | — |
| 6 | UI | Poll `GET /matches/runs/{id}` every 1.5 s | `AgentTrace.tsx` |
| 7 | Service | Hard filters → pre-score → keep 8 units, 12 roommates | `services/matching/scoring.py` |
| 8 | AI | Tool loop with DeepSeek, JSON schema output | `services/matching/agent.py` |
| 9 | Service | Fact-check claims, compose bundles, persist | `services/matching/agent.py` |
| 10 | DB | Write `match_bundles`, `match_candidates`, audit | models |
| 11 | UI | Next poll returns `complete` + bundles, polling stops | `BundleCard.tsx` |

### 8.2 Agent tries a 6th listing

| # | Layer | What happens | File / endpoint |
|---|---|---|---|
| 1 | UI | Taps Publish in the wizard | `ListingForm.tsx` |
| 2 | Network | `POST /units/{id}/publish` | `lib/api.ts` |
| 3 | API | Auth + ownership check | `core/security.py` |
| 4 | Service | Advisory lock on `agent_id` | `services/quota.py` |
| 5 | DB | Count published units for the agent | SQL |
| 6 | Service | `used >= limit` → raise `QuotaExceeded` | `services/quota.py` |
| 7 | API | Return `402` with `LISTING_LIMIT_REACHED` | `routers/units.py` |
| 8 | UI | `ApiError` code opens the upgrade modal | `UpgradeModal.tsx` |
| 9 | UI | Checkout → Stripe → webhook → plan updated → retry publish | `routers/billing.py`, `webhooks.py` |

### 8.3 Student requests the agent's contact

| # | Layer | What happens | File / endpoint |
|---|---|---|---|
| 1 | UI | Taps "Request agent contact" on the unit | `AgentCard.tsx` |
| 2 | UI | Sheet opens in a **pre-reveal** state (no contact fields) | `ContactRevealSheet.tsx` |
| 3 | Network | `POST /units/{id}/contact-request` | `lib/api.ts` |
| 4 | API | Auth, unit published, agent contact enabled | `routers/contacts.py` |
| 5 | Service | 30-day cooldown + daily cap check | `services/contacts.py` |
| 6 | DB | Insert `contact_requests`, write audit entry | models |
| 7 | API | Build contact card from `agent_profiles` and return it | `routers/contacts.py` |
| 8 | UI | Render phone, WhatsApp, email, hours, deep links | `ContactRevealSheet.tsx` |
| 9 | Async | Email the agent + badge the inbox | `services/notifications.py` |
| 10 | Agent | Opens `/agent/contact-requests`, calls the student | `ContactInbox.tsx` |
| 11 | Agent | Marks `contacted` → response-time metric updates | `routers/contacts.py` |

---

## 9. Screen / API matrix

| Screen | Route | Reads | Writes |
|---|---|---|---|
| Landing | `/` | `GET /stats/public` | — |
| Sign up / in | `/sign-in` | Clerk | Clerk |
| Student prefs | `/onboarding/student` | — | `PUT /me/profile`, `PATCH /me/profile/visibility` |
| Agent profile | `/onboarding/agent` | — | `PUT /me/agent-profile`, `POST /verification/agent` |
| Discover | `/discover` | `GET /units` | `POST/DELETE /saved-units/{id}` |
| Match Studio | `/match` | `POST /matches/run`, `GET /matches/runs/{id}` | `POST /matches/{id}/feedback` |
| Bundle detail | `/match/[bundleId]` | `GET /matches/{id}` | `POST /matches/{id}/intro`, `POST /inquiries` |
| Unit detail | `/units/[id]` | `GET /units/{id}` | `POST /inquiries`, `POST /units/{id}/contact-request` |
| Inbox | `/inbox/[threadId]` | `GET /threads/{id}/messages` | `POST /threads/{id}/messages` |
| Agent dashboard | `/agent` | `GET /agent/dashboard` | — |
| Listings | `/agent/listings` | `GET /agent/units` | `PATCH /units/{id}` |
| New listing | `/agent/listings/new` | — | `POST /properties`, `POST /units`, `POST /units/{id}/publish` |
| Inquiries | `/agent/inquiries` | `GET /agent/inquiries`, `GET /agent/quota` | `POST /inquiries/{id}/quotes` |
| Contact inbox | `/agent/contact-requests` | `GET /agent/contact-requests` | `POST /agent/contact-requests/{id}/status` |
| Billing | `/agent/billing` | `GET /billing/plan` | `POST /billing/checkout`, `POST /billing/quote-pack` |
| Admin | `/admin/*` | `GET /admin/verifications`, `GET /admin/listings` | `PATCH /admin/verifications/{id}`, `PATCH /admin/listings/{id}` |

---

## 10. Local setup and deploy

### 10.1 Local

```bash
# Database
docker compose up -d postgres

# Backend
cd apps/api
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
python -m app.seed
uvicorn app.main:app --reload --port 8000
# docs at http://localhost:8000/docs

# Frontend
cd apps/web
npm install
npm run dev        # http://localhost:3000
```

**Seed accounts** (password `Demo1234!`): `aina@student.demo`, `daniel@student.demo`, `faizal@agent.demo`, `admin@rentaja.demo`.

### 10.2 Environment variables

| Where | Variable | Notes |
|---|---|---|
| Vercel | `NEXT_PUBLIC_API_URL` | `https://<api>.onrender.com` |
| Vercel | `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` | public |
| Vercel | `CLERK_SECRET_KEY` | server only |
| Vercel | `NEXT_PUBLIC_CLOUDINARY_CLOUD_NAME` | public |
| Vercel | `NEXT_PUBLIC_CLOUDINARY_UPLOAD_PRESET` | unsigned preset |
| Render | `DATABASE_URL` | injected |
| Render | `DEEPSEEK_API_KEY` | **never** on Vercel |
| Render | `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` |
| Render | `DEEPSEEK_MODEL` | `deepseek-chat` |
| Render | `CLERK_JWKS_URL`, `CLERK_ISSUER` | JWT verify |
| Render | `CORS_ORIGINS` | Vercel origin + localhost |
| Render | `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` | Agent plans, test mode |
| Render | `RESEND_API_KEY` | email |
| Render | `MATCH_AGENT_ENABLED` | kill switch |
| Render | `CONTACT_REQUESTS_ENABLED` | contact reveal kill switch |
| Render | `MATCH_TIMEOUT_SECONDS` | `45` |

### 10.3 Deploy pipeline

```mermaid
flowchart LR
    P["Push to main"] --> CI["GitHub Actions<br/>lint · typecheck · test · build"]
    CI -->|pass| V["Vercel deploy"]
    CI -->|pass| R["Render deploy<br/>alembic upgrade head"]
    CI -->|fail| X["Blocked"]
    V --> H1["/api/health"]
    R --> H2["/healthz"]
    H1 --> L["Live"]
    H2 --> L
```

- Migrations run as a release command, never at app startup with multiple workers.
- Rollback: Vercel instant rollback; Render previous deploy; keep migrations backward-compatible for one release.
- **Render free tier sleeps after 15 min.** First request can take 30–60 s. Ping `/healthz` every 10 minutes on demo day.

---

## 11. Build order

Dependency-first. Each step should end with something visible end-to-end.

| # | Build | Depends on | Done when |
|---|---|---|---|
| 1 | Repo skeleton, CI, envs, hello-world on both hosts | — | Both URLs return 200 |
| 2 | DB schema + migrations + seed script | 1 | `alembic upgrade head` + seed works |
| 3 | Auth: Clerk on web, JWKS verify on API, `users` row | 1, 2 | Signed-in user resolves on the API |
| 4 | Units/properties CRUD + photo upload + public list | 2, 3 | Seeded unit visible on Discover |
| 5 | Publish endpoint + quota check + 402 | 4 | 6th publish blocked |
| 6 | Student profile + onboarding autosave | 2, 3 | Preferences persist |
| 7 | Match run (rules only) + polling + bundles table | 2, 5, 6 | 3 bundles from code, no AI |
| 8 | DeepSeek tool loop + schema + fact-check + fallback | 7 | Explained bundles, AI on/off |
| 9 | Inquiries + quotes + credit ledger | 5 | Quote sent, credit decremented |
| 10 | Agent profile contact channels + verification UI | 3 | Verified badge, channels saved |
| 11 | Contact request endpoint + reveal gating + limits | 4, 10 | Phone/WhatsApp/email revealed once |
| 12 | Agent contact inbox + status updates | 11 | Request visible, marked contacted |
| 13 | Billing plans + upgrade flow | 5 | 402 → upgrade → publish |
| 14 | Admin verification + listing moderation | 3, 4 | Agent approved, listing hidden |

**Rule:** never start 8 before 7 is green. The AI is an upgrade to a working path, not the path itself.

---

## 12. Gotchas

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
| Polling | Leaks after navigation | Stop on unmount; `refetchInterval: false` when complete |
| Photos | Broken images after redeploy | Cloudinary, not local disk |
| Prompts | User bio injects instructions | Treat bio as untrusted data; schema-enforced output |
| Migrations | Schema drift | Alembic only; no `create_all` outside tests |

---

## Quick reference card

```text
Frontend   Next.js 15  →  Vercel      env: NEXT_PUBLIC_API_URL
Backend    FastAPI     →  Render      env: DATABASE_URL, DEEPSEEK_API_KEY
Database   PostgreSQL  →  Render
AI         deepseek-chat              server-side only, 45 s cap
Auth       Clerk JWT   →  Authorization: Bearer <token>
Money      integer sen                RM 680.00 = 68000
Dates      ISO 8601 UTC               calendar dates = YYYY-MM-DD
Errors     { code, message, details, trace_id }
Quota      402 LISTING_LIMIT_REACHED  → upgrade modal
Match      202 run_id → poll 1.5 s → 3 bundles
Contact    POST /units/{id}/contact-request → phone/WA/email
Privacy    contact fields never in list or bundle payloads
Fallback   rules-only bundles if AI fails
```
