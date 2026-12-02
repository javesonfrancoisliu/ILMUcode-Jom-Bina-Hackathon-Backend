# P1 & P2 Backend Tasks — RentAja 3-Day Build

> Work allocation for the two backend roles, extracted from `3-Day-Build-Plan.md`.
> Companion docs: [`api.md`](./api.md) and [`backend-architecture.md`](./backend-architecture.md).
>
> **Team:** 4 people (P1 + P2 backend, P3 + P4 frontend).
> **Hours:** Day 1–2 09:00–21:00 · Day 3 09:00–16:00, then demo.
> **Working agreement:** API contract frozen by 10:00 Day 1 · PRs under ~400 lines · merge before 18:00 · integration window 18:00–19:30.

## 1. Ownership

| Person | Role | Owns | Primary files |
|---|---|---|---|
| **P1** | Backend Lead | Repo skeleton, CI, envs, DB schema + migrations + seed, auth/JWKS, units & properties CRUD, publish + quota | `apps/api/app/{main.py,core,models,schemas,db.py}`, `apps/api/alembic`, `apps/api/routers/{units,me}.py`, `services/quota.py`, `.github/workflows` |
| **P2** | Backend / AI | Student profile, match service (rules → AI), inquiries/quotes, contact request + reveal gating, notifications, deploy scripts | `apps/api/routers/{matches,inquiries,quotes,contacts}.py`, `services/matching/*`, `services/contacts.py`, `services/notifications.py` |

If the backend repo is standalone, drop the `apps/api/` prefix and keep the same paths under the repo root.

**Non-negotiable rules**

- Bearer JWT, no cookies.
- Money is integer sen in every payload.
- Contact fields never appear in list/bundle payloads.
- `402` on quota.
- Rules-only fallback if AI fails.

## 2. Day 1 — Foundations and the first visible slice

**Day 1 gate (21:00):** seeded unit visible on Discover, student can save preferences, agent can sign in and see a dashboard shell, CI green, both hosts deployed.

| Time | P1 — Backend Lead | P2 — Backend / AI |
|---|---|---|
| 09:00–10:00 | Repo layout `apps/web`, `apps/api`; `.env.example`; docker-compose Postgres; CI (lint/typecheck/test/build) | Read contract end-to-end; write Pydantic schemas for profile + match run; agree error envelope `{code,message,details,trace_id}` |
| 10:00–12:00 | **API contract freeze**; Alembic init; migrations for `users`, `student_profiles`, `agent_profiles`, `properties`, `units`, `unit_photos` | SQLAlchemy models for `plans`, `subscriptions`, `credit_entries`, `audit_logs`; seed script skeleton |
| 12:00–13:00 | Lunch — P1 and P3 spend 15 min pairing on token → API call | Lunch |
| 13:00–15:30 | `routers/units.py` public reads (`GET /units`, `GET /units/{id}`) + `routers/me.py`; ownership helper `get_owned_unit` | Seed 30 units / 6 agents / 24 student profiles with realistic Malaysian data (Sunway, UM, Bangi) |
| 15:30–17:00 | `POST /properties`, `POST /units`, `POST /units/{id}/publish` with no quota yet | `GET /agent/dashboard`, `GET /agent/units`; auth dependency + role guard so both FE streams unblock |
| 17:00–18:00 | Deploy API to Render, run `alembic upgrade head` + seed | CORS allowlist, structured logging, `/healthz` |
| 18:00–19:30 | **Integration window** — fix contract mismatches only | Same |
| 19:30–21:00 | Freeze Day 1; write Day 2 migration + quota test skeleton | Draft rules-only matching scorer (no AI) |

### Day 1 backend checks

- [ ] `alembic upgrade head` + `python -m app.seed` works on a clean DB
- [ ] Signed-in user resolves to a `users` row on the API
- [ ] A seeded unit renders on deployed Discover with a photo
- [ ] CI blocks a deliberately broken PR (test it once)
- [ ] Render URL returns 200; cold start documented

## 3. Day 2 — Core value: match, contact, quote

**Day 2 gate (21:00):** the full demo path runs on staging with real data. AI can be switched off and the demo still finishes.

| Time | P1 — Backend Lead | P2 — Backend / AI |
|---|---|---|
| 09:00–09:30 | Standup: contract changes only by exception | Standup |
| 09:30–12:00 | Publish quota: advisory lock → count → `402 LISTING_LIMIT_REACHED`; photo link endpoint; `PATCH /units/{id}` | Rules-only match run: filters → deterministic `scoring.py` → top 8 units / 12 roommates → persist `match_runs` + `match_bundles` |
| 12:00–13:00 | Lunch | Lunch |
| 13:00–15:00 | Admin routes: `GET/PATCH /admin/verifications`, `GET/PATCH /admin/listings` with audit entry | **Step 8 only after rules-only is green:** DeepSeek tool loop (`agent.py`, `tools.py`), JSON schema, one repair, deterministic fallback, `MATCH_AGENT_ENABLED` kill switch |
| 15:00–17:00 | Contact request endpoint: 30-day cooldown, daily cap 10, opt-in channels, no-store headers | Fact-check LLM claims against DB; persist tokens + latency; `needs_input` / `no_match` states |
| 17:00–18:00 | Deploy migrations + API; smoke-test 402 and contact reveal on staging | Deploy AI path; keep fallback verified |
| 18:00–19:30 | **Integration window** — P1 + P3 pair on student path | **Integration window** — P2 + P4 pair on agent path |
| 19:30–21:00 | Billing stub: `GET /billing/plan`, upgrade modal reads plan limits (no Stripe checkout if time-boxed) | Golden-set eval on 5 hand-written profiles; tune facts/formatting |

### Day 2 backend checks

- [ ] 3 bundles produced by code alone, then by AI, with identical schema
- [ ] 6th publish returns `402` and the UI opens the upgrade sheet
- [ ] Contact reveal returns phone/WhatsApp/email exactly once per student–unit per 30 days
- [ ] No contact field appears in any list, search, or bundle response (grep the fixtures)
- [ ] Agent can mark a request contacted and send a quote that decrements a credit
- [ ] `MATCH_AGENT_ENABLED=false` still completes a match run

## 4. Day 3 — Harden, integrate, rehearse

**Day 3 gate (15:00):** demo runs twice in a row without a manual fix, on the deployed URLs, with the cold-start warm-up script.

| Time | P1 | P2 |
|---|---|---|
| 09:00–10:30 | Bug triage board; fix only demo-path bugs; migration rollback rehearsal | Harden AI timeout (45 s) + repair path; log `trace_id` on every failure |
| 10:30–12:00 | Seed reset script (one command restores demo data) | Quote expiry + accept flow if time allows, else hide behind flag |
| 12:00–13:00 | Lunch + **feature freeze at 13:00** | Lunch |
| 13:00–14:30 | Warm `/healthz`; verify CI on `main`; confirm rollback path | Run 3 match runs; check latency + token counts; verify fallback |
| 14:30–15:30 | **Full dress rehearsal** — whole team, timed, no ad-libbing | Same |
| 15:30–16:00 | Fix only blockers found in rehearsal; freeze deploy; README + architecture diagram | Same |
| 16:00 | **Demo** | |

**Day 3 rules**

- Feature freeze means *no new endpoints, no new screens*. Only fixes to the demo path.
- Keep a pre-recorded screen capture of the happy path as insurance.
- Pre-warm the API every 10 minutes from 13:00 onward (Render free tier sleeps after 15 min).

## 5. Work allocation by feature area

| Area | Build step | DRI | Support | Done when |
|---|---|---|---|---|
| Skeleton, CI, envs | 1 | P1 | P3 | Both URLs 200, CI green |
| DB schema, migrations, seed | 2 | P1 | P2 | Clean DB → seed → data visible |
| Auth (Clerk + JWKS + `users`) | 3 | P1 | P3 | Signed-in user resolves on API, role guard works |
| Units/properties CRUD + photos + public list | 4 | P1 | P4 | Seeded unit on Discover with 3 photos |
| Publish + quota + 402 | 5 | P1 | P4 | 6th publish blocked; upgrade sheet opens |
| Student profile + onboarding | 6 | P2 | P3 | Preferences persist across reload |
| Match run (rules) + polling + bundles | 7 | P2 | P3 | 3 bundles, no AI, schema-valid |
| DeepSeek tool loop + fact-check + fallback | 8 | P2 | P3 | Explained bundles; kill switch works |
| Inquiries + quotes + credits | 9 | P2 | P4 | Quote sent, credit decremented |
| Agent contact channels + verification UI | 10 | P2 | P4 | Channel toggles + verified badge |
| Contact request + reveal + limits | 11 | P2 | P3 | Phone/WA/email revealed once, then 409 |
| Contact inbox + status | 12 | P2 | P4 | Row visible, marked contacted |
| Billing (stub acceptable) | 13 | P1 | P4 | 402 → upgrade screen → (fake) plan change |
| Admin verification + moderation | 14 | P1 | P4 | Agent approved, listing hidden, audit row |

## 6. Interfaces owned by P1/P2

| Interface | Owner | Agreed shape | Consumers |
|---|---|---|---|
| Error envelope | P1 | `{ code, message, details?, trace_id }` | P3, P4 |
| Auth header | P1 | `Authorization: Bearer <jwt>`, no cookies | P3, P4 |
| Money | P1 | Integer sen in all payloads; UI formats `RM` | P3, P4 |
| Match run | P2 | `202 {run_id}` → poll `GET /matches/runs/{id}` every 1.5 s | P3 |
| Bundle payload | P2 | `agent` summary only — **never** phone/WhatsApp/email | P3 |
| Contact reveal | P2 | `POST /units/{id}/contact-request` returns contact card; no-store | P3, P4 |
| Quota error | P1 | `402 LISTING_LIMIT_REACHED` / `QUOTE_LIMIT_REACHED` → upgrade sheet | P4 |

**Freeze these by 10:00 Day 1** and post the endpoint list + payloads in this repo (`docs/api.md` or OpenAPI).

## 7. Integration checkpoints

| When | Checkpoint | Owner | Pass condition |
|---|---|---|---|
| Day 1, 10:00 | Contract freeze | P1 | Endpoint list + payloads posted in the repo (`docs/api.md` or OpenAPI) |
| Day 1, 18:00 | First deploy smoke test | P1 | Web → API call succeeds cross-origin |
| Day 2, 13:00 | Rules-only match demo | P2 | 3 bundles render in Match Studio without AI |
| Day 2, 17:00 | Full path on staging | All | Student → contact → agent → quote, no console errors |
| Day 2, 20:00 | Privacy audit | P2 + P3 | Grep proves no contact fields outside the contact endpoint |
| Day 3, 14:30 | Dress rehearsal | All | Timed run, no manual DB edits, no dev-tools fixes |

## 8. Backend definition of done

- Every demo-path endpoint is in OpenAPI, Pydantic-validated, role- and ownership-checked, returns the shared error envelope, and is covered by at least one happy-path and one failure test.
- One command restores demo state: `python -m app.seed --reset`.
- CI green on `main`; migrations run as a release step; rollback path written down.
- Deployed `/healthz` returns 200 and the cold-start warm-up is documented.
- No contact fields in any list, search, or bundle payload.
- `MATCH_AGENT_ENABLED=false` still completes a match run.

## 9. P1 checklist

- [ ] Backend repo skeleton, `.env.example`, docker-compose Postgres
- [ ] CI: lint, typecheck, tests, build
- [ ] Alembic init + migrations for core tables
- [ ] Seed script (30 units / 6 agents / 24 student profiles)
- [ ] Clerk JWKS verify + `users` row resolution + role guard
- [ ] `GET /units`, `GET /units/{id}`, `GET /agent/units`, `GET /agent/dashboard`
- [ ] `POST /properties`, `POST /units`, `PATCH /units/{id}`, photo link endpoint
- [ ] Publish + advisory-lock quota + `402 LISTING_LIMIT_REACHED`
- [ ] Admin verification + listing moderation with audit entries
- [ ] Billing stub `GET /billing/plan`
- [ ] Contract freeze posted in `docs/api.md`
- [ ] Deploy to Render, migrations as release step, `/healthz`
- [ ] Seed reset script + migration rollback rehearsal

## 10. P2 checklist

- [ ] Pydantic schemas for student profile + match run
- [ ] SQLAlchemy models for plans, subscriptions, credit_entries, audit_logs
- [ ] `PUT /me/profile` + student profile persistence
- [ ] Rules-only matching: filters → deterministic scoring → top 8 units / 12 roommates → persist run + bundles
- [ ] `POST /matches/run` + `GET /matches/runs/{id}` polling contract
- [ ] DeepSeek tool loop behind `MATCH_AGENT_ENABLED`, JSON schema, one repair, deterministic fallback
- [ ] Fact-check LLM claims against the DB; persist tokens + latency
- [ ] Inquiries + quotes + credit ledger, `402 QUOTE_LIMIT_REACHED`
- [ ] Agent contact channels + verification state
- [ ] Contact request + reveal gating (30-day cooldown, 10/day cap, opt-in fields, no-store)
- [ ] Agent contact inbox + status updates
- [ ] Resend notification for contact requests
- [ ] Golden-set eval on 5 profiles; privacy grep audit
