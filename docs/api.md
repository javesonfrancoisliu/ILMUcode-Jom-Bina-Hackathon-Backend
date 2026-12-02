# RentAja API Contract

> Backend source of truth for the RentAja marketplace.
> Extracted from `RentAja-Tech-and-Wireframes.md` §6.
> **Status:** frozen by P1 at 10:00 on Day 1. Changes after freeze are by exception only.

## Base

| Item | Value |
|---|---|
| Base URL | `https://<service>.onrender.com/api/v1` |
| Local base URL | `http://localhost:8000/api/v1` |
| Auth | `Authorization: Bearer <jwt>` on everything except public listing reads and health |
| Content | JSON in, JSON out. `204` for empty success |
| OpenAPI | FastAPI serves Swagger at `/docs` and the schema at `/openapi.json` |

## 1. Conventions

| Topic | Rule |
|---|---|
| Pagination | `?limit=20&cursor=<opaque>` → `{ "data": [...], "next_cursor": "..." }` |
| Errors | `{ "code", "message", "details", "trace_id" }` |
| Dates | ISO 8601 UTC strings; `YYYY-MM-DD` for calendar dates |
| Money | Integer sen in payloads (RM 1 = 100); the UI formats `RM` |
| Idempotency | `Idempotency-Key` required on checkout and quote-pack |
| Filtering | Explicit query params, never a free-form query string |
| Versioning | Path prefix `/api/v1` |
| Privacy | Contact fields are only returned by `POST /units/{id}/contact-request` |

### Error envelope

Every error uses the same shape:

```json
{
  "code": "LISTING_LIMIT_REACHED",
  "message": "Free plan allows 5 active listings.",
  "details": { "limit": 5, "used": 5, "upgrade_url": "/agent/billing" },
  "trace_id": "req_..."
}
```

`details` and `trace_id` are always present in production responses; `trace_id` must also be logged server-side.

### HTTP status rules

| Situation | Status |
|---|---|
| Validation failure | `422` with field details |
| Missing/invalid JWT | `401` |
| Wrong role | `403` |
| Not the owner | `404` (never `403`, to avoid leaking existence) |
| Quota exceeded | `402` |
| Duplicate/cooldown conflict | `409` |
| Rate limited | `429` |
| Origin not in allowlist | `403` |

## 2. Endpoint index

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

## 3. Match run

Async: create the run, then poll.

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

**Privacy rule:** `agent` carries a summary only. No phone, WhatsApp, or email — ever.

**Run statuses:** `queued`, `running`, `complete`, `needs_input`, `no_match`, `failed`.

**Limits:** max 6 tool calls, 45 s wall clock, 30k in / 4k out tokens. `MATCH_AGENT_ENABLED=false` must still complete a run using the deterministic path.

## 4. Publish (quota)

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

Quota check runs inside the publish transaction: `pg_advisory_xact_lock` → count → insert/update. Two concurrent publishes cannot both pass.

## 5. Send quote

```http
POST /inquiries/inq_123/quotes
{
  "rent_sen": 68000,
  "deposit_sen": 136000,
  "move_in": "2027-01-10",
  "includes": ["wifi", "water"],
  "expires_in_hours": 72,
  "note": "Room 3 is free."
}

→ 201
{
  "quote_id": "qt_...",
  "status": "sent",
  "expires_at": "2026-12-04T14:00:00Z",
  "credits_remaining": 5
}
```

At zero credits: `402 QUOTE_LIMIT_REACHED`.

## 6. Request agent contact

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
| Already requested this unit in 30 days | `409` | `CONTACT_LIMIT_REACHED` |
| Agent disabled contact | `409` | `CONTACT_DISABLED` |
| Unit not published | `404` | `NOT_FOUND` |
| Over 10 requests today | `429` | `RATE_LIMITED` |

**Rules**

- One active request per student–unit, 30-day cooldown.
- Daily cap: 10 contact requests per student.
- Contact card is built server-side from `agent_profiles`; it is never stored on the unit or bundle.
- Response must be sent with `Cache-Control: no-store`.
- Reveal is immediate and logged; notify the agent asynchronously (email + inbox row).
- `share_phone` controls whether the student's number is attached to the request the agent sees.

## 7. Agent contact inbox

```http
GET /agent/contact-requests?status=new
→ 200
{
  "data": [
    {
      "id": "cr_01J...",
      "student_name": "Aina",
      "university": "Sunway",
      "unit": "Sunset Villa · Room 3",
      "created_at": "2026-12-01T14:02:00Z",
      "status": "new",
      "phone": "+60111222333"
    }
  ],
  "next_cursor": null
}
```

```http
POST /agent/contact-requests/cr_01J.../status
{ "status": "contacted" }
→ 200 { "id": "cr_01J...", "status": "contacted" }
```

Inbox queries are always scoped to the authenticated agent's own units.

## 8. Stripe webhook

```http
POST /webhooks/stripe
Stripe-Signature: t=...,v1=...
{ "id": "evt_...", "type": "checkout.session.completed", ... }

→ 200 { "received": true }
```

Verify the signature, dedupe on `event.id`, then update the plan or quote credits. Never fulfil a payment from the browser's success screen.

## 9. Contract checklist

- [ ] Every demo-path endpoint appears in `/openapi.json`
- [ ] Every payload is Pydantic-validated
- [ ] Role and ownership checks applied (ownership returns `404`)
- [ ] All errors use the shared envelope, including `trace_id`
- [ ] Money fields are integer sen
- [ ] No contact fields in list, search, bundle, or match-run payloads
- [ ] `POST /units/{id}/contact-request` sends `Cache-Control: no-store`
- [ ] At least one happy-path and one failure test per demo-path endpoint
