# RentAja — 3-Day Build Plan (4 People)

> Hackathon delivery plan for the RentAja marketplace described in `RentAja-Product-Documentation.md` and `RentAja-Tech-and-Wireframes.md`.
> Goal: a working, demo-safe end-to-end path — **student finds a match → sees a bundle → requests agent contact → agent responds with a quote**.

---

## 1. Assumptions

| Item | Value |
|---|---|
| Team | 4 people (2 backend, 2 frontend) |
| Days | Day 1 and Day 2: 09:00–21:00 · Day 3: 09:00–16:00 then demo |
| Stack | Next.js 15 + TypeScript (Vercel) · FastAPI + PostgreSQL 16 (Render) · DeepSeek · Clerk · Cloudinary · Resend |
| Source of truth | `RentAja-Tech-and-Wireframes.md` (stack, schema, API contract, build order) |
| Non-negotiable rules | Bearer JWT (no cookies) · money in integer sen · contact fields never in list/bundle payloads · 402 on quota · rules-only fallback if AI fails |
| Working agreement | API contract frozen by 10:00 Day 1 · PRs under ~400 lines · merge before 18:00 · integration window 18:00–19:30 |

---

## 2. Roles and ownership

| Person | Role | Owns | Primary files |
|---|---|---|---|
| **P1** | Backend Lead | Repo skeleton, CI, envs, DB schema + migrations + seed, auth/JWKS, units & properties CRUD, publish + quota | `apps/api/app/{main.py,core,models,schemas,db.py}`, `apps/api/alembic`, `apps/api/routers/{units,me}.py`, `services/quota.py`, `.github/workflows` |
| **P2** | Backend / AI | Student profile, match service (rules → AI), inquiries/quotes, contact request + reveal gating, notifications, deploy scripts | `apps/api/routers/{matches,inquiries,quotes,contacts}.py`, `services/matching/*`, `services/contacts.py`, `services/notifications.py` |
| **P3** | Frontend — Student | App shell, landing, auth screens, student onboarding, discover, match studio + polling, bundle detail | `apps/web/app/(public)/*`, `app/(student)/*`, `components/match/*`, `components/listing/UnitCard.tsx`, `lib/{api,auth,queries,schemas}.ts` |
| **P4** | Frontend — Agent/Admin + Design | Design tokens, agent dashboard, listing wizard, inquiries/quotes UI, contact inbox, admin console, mobile polish, demo assets | `apps/web/app/(agent)/*`, `app/(admin)/*`, `components/listing/{ListingForm,QuotaMeter,AgentCard}.tsx`, `components/contact/*`, `tailwind.config`, `components/ui/*` |

**Shared (agree in first 30 min):** P3 owns `lib/api.ts` and `lib/queries.ts`; P4 owns `tailwind.config` and `components/layout/AppShell.tsx`. Nobody else edits those without a heads-up.

---

## 3. Target path for the demo

```text
Landing → Sign in (student) → Onboarding prefs → Match Studio (polling)
  → 3 bundles → Bundle detail → Request agent contact (phone/WA/email revealed)
  → Sign in (agent) → Contact inbox → Mark contacted → Send quote
  → (optional) Admin: approve verification, hide flagged listing
```

Everything not on this path is **stretch**. Build the path first; decorate only after it is green.

---

## 4. Day 1 — Foundations and the first visible slice

**Day 1 gate (must be true at 21:00):** Seeded unit visible on Discover, student can save preferences, agent can sign in and see a dashboard shell, CI is green, both hosts deploy.

| Time | P1 — Backend Lead | P2 — Backend/AI | P3 — Student FE | P4 — Agent FE/Design |
|---|---|---|---|---|
| 09:00–10:00 | Repo layout `apps/web`, `apps/api`; `.env.example`; docker-compose Postgres; CI (lint/typecheck/test/build) | Read contract end-to-end; write Pydantic schemas for profile + match run; agree error envelope `{code,message,details,trace_id}` | Next.js scaffold, Tailwind + shadcn, `AppShell`, design tokens with P4 | Wireframe → component map for agent screens; design tokens, logo, empty states |
| 10:00–12:00 | **API contract freeze**; Alembic init; migrations for `users`, `student_profiles`, `agent_profiles`, `properties`, `units`, `unit_photos` | SQLAlchemy models for `plans`, `subscriptions`, `credit_entries`, `audit_logs`; seed script skeleton | `lib/api.ts`, `lib/auth.ts`, `lib/queries.ts`; Clerk sign-in page; route guards in `middleware.ts` | Agent dashboard shell + `StatCards` with mocked `GET /agent/dashboard`; listings table shell |
| 12:00–13:00 | Lunch — P1 and P3 spend 15 min pairing on token → API call | Lunch | Lunch | Lunch |
| 13:00–15:30 | `routers/units.py` public reads (`GET /units`, `GET /units/{id}`) + `routers/me.py`; ownership helper `get_owned_unit` | Seed 30 units / 6 agents / 24 student profiles with realistic Malaysian data (Sunway, UM, Bangi) | Landing page (`/`), `StatsStrip`, Discover grid + filters wired to `GET /units` | `ListingForm` (3-step wizard) + `PhotoUploader` (Cloudinary direct upload) |
| 15:30–17:00 | `POST /properties`, `POST /units`, `POST /units/{id}/publish` with no quota yet | `GET /agent/dashboard`, `GET /agent/units`; auth dependency + role guard so both FE streams unblock | `/onboarding/student` step form (React Hook Form + Zod) posting `PUT /me/profile` | `QuotaMeter`, `AgentCard`, save/draft states |
| 17:00–18:00 | Deploy API to Render, run `alembic upgrade head` + seed | CORS allowlist, structured logging, `/healthz` | Deploy web to Vercel; verify sign-in + Discover against deployed API | `/agent/listings` + `/agent/listings/new` wired to real endpoints |
| 18:00–19:30 | **Integration window** — fix contract mismatches only | Same | Same | Same |
| 19:30–21:00 | Freeze Day 1; write Day 2 migration + quota test skeleton | Draft rules-only matching scorer (no AI) | Polish responsive layout; loading/empty/error states | Polish dashboard; screenshot assets for README |

**End-of-day checks**

- [ ] `alembic upgrade head` + `python -m app.seed` works on a clean DB
- [ ] Signed-in user resolves to a `users` row on the API
- [ ] A seeded unit renders on deployed Discover with a photo
- [ ] CI blocks a deliberately broken PR (test it once)
- [ ] Both URLs return 200; Render cold start documented

---

## 5. Day 2 — Core value: match, contact, quote

**Day 2 gate (must be true at 21:00):** Full demo path runs on staging with real data. AI can be switched off and the demo still finishes.

| Time | P1 — Backend Lead | P2 — Backend/AI | P3 — Student FE | P4 — Agent FE/Design |
|---|---|---|---|---|
| 09:00–09:30 | Standup: contract changes only by exception | Standup | Standup | Standup |
| 09:30–12:00 | Publish quota: advisory lock → count → 402 `LISTING_LIMIT_REACHED`; photo link endpoint; `PATCH /units/{id}` | Rules-only match run: filters → deterministic `scoring.py` → top 8 units / 12 roommates → persist `match_runs` + `match_bundles` | Match Studio: `POST /matches/run`, `useMatchRun` 1.5 s polling, `AgentTrace` steps, `BundleCard`, `ScoreBar` | Agent inquiries list + `QuoteSheet` posting `POST /inquiries/{id}/quotes`; credit meter |
| 12:00–13:00 | Lunch | Lunch | Lunch | Lunch |
| 13:00–15:00 | Admin routes: `GET/PATCH /admin/verifications`, `GET/PATCH /admin/listings` with audit entry | **Step 8 only after rules-only is green:** DeepSeek tool loop (`agent.py`, `tools.py`), JSON schema, one repair, deterministic fallback, `MATCH_AGENT_ENABLED` kill switch | Bundle detail `/match/[bundleId]`: score breakdown, roommate cards, Why/Tradeoffs/Verify sections | Contact inbox `/agent/contact-requests` + status mutation; badge in `AppShell` |
| 15:00–17:00 | Contact request endpoint: 30-day cooldown, daily cap 10, opt-in channels, no-store headers | Fact-check LLM claims against DB; persist tokens + latency; `needs_input` / `no_match` states | `ContactRevealSheet`: pre-reveal → reveal → tel/WhatsApp/email deep links; privacy test (no contact fields in bundle payload) | Admin console: verification queue + flagged listings; approve/reject/hide |
| 17:00–18:00 | Deploy migrations + API; smoke-test 402 and contact reveal on staging | Deploy AI path; keep fallback verified | Deploy web; run demo path on staging | Deploy; run agent demo path on staging |
| 18:00–19:30 | **Integration window** — P1 + P3 pair on student path, P2 + P4 on agent path | Same | Same | Same |
| 19:30–21:00 | Billing stub: `GET /billing/plan`, upgrade modal reads plan limits (no Stripe checkout if time-boxed) | Golden-set eval on 5 hand-written profiles; tune facts/formatting | Optimistic save/skip feedback; mobile pass on match screens | Email notification (Resend) for contact request; polish + demo data |

**End-of-day checks**

- [ ] 3 bundles produced by code alone, then by AI, with identical schema
- [ ] 6th publish returns 402 and the UI opens the upgrade sheet
- [ ] Contact reveal returns phone/WhatsApp/email exactly once per student–unit per 30 days
- [ ] No contact field appears in any list, search, or bundle response (grep the fixtures)
- [ ] Agent can mark a request contacted and send a quote that decrements a credit
- [ ] `MATCH_AGENT_ENABLED=false` still completes a match run

---

## 6. Day 3 — Harden, integrate, rehearse

**Day 3 gate (must be true at 15:00):** Demo runs twice in a row without a manual fix, on the deployed URLs, with the cold-start warm-up script.

| Time | P1 | P2 | P3 | P4 |
|---|---|---|---|---|
| 09:00–10:30 | Bug triage board; fix only demo-path bugs; migration rollback rehearsal | Harden AI timeout (45 s) + repair path; log `trace_id` on every failure | Fix student-path bugs; final copy pass; accessibility labels | Fix agent-path bugs; final visual QA across 3 breakpoints |
| 10:30–12:00 | Seed reset script (one command restores demo data) | Quote expiry + accept flow if time allows, else hide behind flag | Demo script support: match walkthrough, screenshots, fallback screens | Demo script support: agent inbox + quote walkthrough |
| 12:00–13:00 | Lunch + **feature freeze at 13:00** | Lunch | Lunch | Lunch |
| 13:00–14:30 | Warm `/healthz`; verify CI on `main`; confirm rollback path | Run 3 match runs; check latency + token counts; verify fallback | Rehearse student half ×2 on staging | Rehearse agent + admin half ×2 on staging |
| 14:30–15:30 | **Full dress rehearsal** — whole team, timed, no ad-libbing | Same | Same | Same |
| 15:30–16:00 | Fix only blockers found in rehearsal; freeze deploy; README + architecture diagram | Same | Same | Same |
| 16:00 | **Demo** | | | |

**Day 3 rules**

- Feature freeze means *no new endpoints, no new screens*. Only fixes to the demo path.
- Keep a **pre-recorded screen capture** of the happy path as insurance against Render/Vercel/DeepSeek outages.
- Pre-warm the API every 10 minutes from 13:00 onward (Render free tier sleeps after 15 min).

---

## 7. Work allocation by feature area

| Area | Build order steps | DRI | Support | Done when |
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

---

## 8. Interfaces to agree in the first hour

| Interface | Owner | Agreed shape | Consumers |
|---|---|---|---|
| Error envelope | P1 | `{ code, message, details?, trace_id }` | P3, P4 |
| Auth header | P1 | `Authorization: Bearer <jwt>`, no cookies | P3, P4 |
| Money | P1 | integer sen in all payloads; UI formats `RM` | P3, P4 |
| Match run | P2 | `202 {run_id}` → poll `GET /matches/runs/{id}` every 1.5 s | P3 |
| Bundle payload | P2 | `agent` summary only — **never** phone/WhatsApp/email | P3 |
| Contact reveal | P2 | `POST /units/{id}/contact-request` returns contact card; no-store | P3, P4 |
| Quota error | P1 | `402 LISTING_LIMIT_REACHED` / `QUOTE_LIMIT_REACHED` → upgrade sheet | P4 |
| Query keys | P3 | `qk.*` in `lib/queries.ts`; invalidate after mutations | P4 |

---

## 9. Integration checkpoints

| When | Checkpoint | Owner | Pass condition |
|---|---|---|---|
| Day 1, 10:00 | Contract freeze | P1 | Endpoint list + payloads posted in the repo (`docs/RentAja-Tech-and-Wireframes.md` §6 or the generated OpenAPI) |
| Day 1, 18:00 | First deploy smoke test | P1 | Web → API call succeeds cross-origin |
| Day 2, 13:00 | Rules-only match demo | P2 | 3 bundles render in Match Studio without AI |
| Day 2, 17:00 | Full path on staging | All | Student → contact → agent → quote, no console errors |
| Day 2, 20:00 | Privacy audit | P2 + P3 | grep proves no contact fields outside the contact endpoint |
| Day 3, 14:30 | Dress rehearsal | All | Timed run, no manual DB edits, no dev-tools fixes |

---

## 10. Risks and cut list

| Risk | Likelihood | Mitigation | If it bites, cut… |
|---|---|---|---|
| DeepSeek latency or malformed JSON | Medium | Schema validate → one repair → deterministic fallback; 45 s cap | Demo on `MATCH_AGENT_ENABLED=false`, show AI as a bonus run |
| Clerk cross-domain auth issues | Medium | Bearer JWT only, no cookies; verify JWKS early Day 1 | Seed-email login shim behind a flag for demo only |
| Payment/billing scope creep | High | Stub the upgrade screen; no live Stripe checkout | Whole Stripe flow — show 402 + upgrade modal only |
| Photo upload breaks on deploy | Medium | Cloudinary unsigned preset; keep seeded URLs as fallback | Upload UI — seed photos instead |
| Render cold start during demo | High | Warm `/healthz` every 10 min; pre-recorded backup | Live second half — play the recording |
| Two FE streams collide in `lib/` | Medium | Single owner per shared file; contract freeze | Shared-file refactors deferred to Day 3 |
| Admin console unfinished | Medium | Build after demo path; lowest DRI priority | Admin section — narrate it over a screenshot |

**Explicit cut order (last to first):** billing → admin → roommate intros → quote accept → saved units → photo upload → AI (fallback path remains).

---

## 11. Demo script (8 minutes)

| # | Time | Who | Beat | What must be on screen |
|---|---|---|---|---|
| 1 | 0:00–1:00 | P3 | Problem + one-liner | Landing: "Find the room. Find the roommate. Get the agent." |
| 2 | 1:00–2:00 | P3 | Student onboarding | Preferences saved, consent toggle |
| 3 | 2:00–3:30 | P3 | Match Studio | Trace steps animate → 3 bundles with scores and reasons |
| 4 | 3:30–4:30 | P3 | Bundle detail | Score breakdown, roommates, trade-offs, verify-next |
| 5 | 4:30–5:30 | P3 | Request contact | Reveal sheet → phone/WhatsApp/email appear, deep links |
| 6 | 5:30–7:00 | P4 | Agent side | Inbox badge → mark contacted → send quote (credit decrements) |
| 7 | 7:00–7:30 | P1 | Trust | Quota 402 → upgrade; admin approval + flagged listing |
| 8 | 7:30–8:00 | P2 | Why it holds up | Privacy rule (no contact in payloads), AI fallback, 402 race lock |

---

## 12. Definition of done

- **Backend:** every demo-path endpoint in OpenAPI, Pydantic-validated, role- and ownership-checked, returns the shared error envelope, covered by at least one happy-path and one failure test.
- **Frontend:** no direct `fetch` outside `lib/api.ts`; loading, empty, and error states on every demo screen; no contact fields in any cached list payload.
- **Data:** one command restores demo state (`python -m app.seed --reset`).
- **Ops:** CI green on `main`, both deploys live, migrations run as a release step, rollback path written down.
- **Demo:** two clean rehearsals, backup recording, warm-up job running.