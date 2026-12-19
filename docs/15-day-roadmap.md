# AETHERFLOW — 15-Day MVP Roadmap

**Assumption:** one developer, full-time focus, Windows 10/11 + PowerShell, Kiro/VS Code. Days are ordered so each day ends with something verifiable. Where a day overruns, the rule is: **cut scope inside the day, never move integration points** — the integration days (7, 9, 12) are the load-bearing ones.

> Note: this file was re-created during the architecture review after an environment revert; content includes the review's adjustments (typed-client generation pulled into Day 5, simplified Day-12 admin screens, expanded Day-13 test matrix).

---

## Phase Overview

| Phase | Days | Outcome |
|---|---|---|
| 1 — Foundations | 1–3 | Repo, tooling, database, auth |
| 2 — Core product | 4–7 | Workflows, requests, RAG documents |
| 3 — AI agent | 8–9 | LangGraph agent with tools + checkpoint |
| 4 — Approvals & UI depth | 10–12 | Human-in-the-loop end to end; manager/admin screens |
| 5 — Hardening & shipping | 13–15 | Tests, Docker, CI, demo script, docs |

---

## Day 1 — Repository and environment scaffolding

**Goal:** a clean monorepo skeleton both stacks can grow in.

- Initialize git repo; add `AGENTS.md` (agent working conventions), `docs/` (already exists), `.gitignore` (Python, Node, `.env`, uploads).
- Scaffold folders per `system-architecture.md` §9 — empty packages with `README` stubs, backend module skeletons (`identity`, `workflows`, `requests`, `documents`, `ai_orchestration`, `approvals`, `notifications`, `audit`).
- Backend toolchain: `pyproject.toml` with pinned deps (fastapi, uvicorn, sqlalchemy, alembic, pydantic-settings, argon2/bcrypt, langgraph, google-genai, pgvector client support, ruff, mypy, pytest).
- Frontend scaffold: `create-next-app` (TypeScript, App Router), strict mode on.
- Verify from workspace root:

```powershell
git init
python -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -e backend[dev]
Set-Location frontend; npm install; npm run build; Set-Location ..
```

**Exit check:** backend imports cleanly (`uvicorn app.main` starts), frontend builds, both with zero warnings about missing config.

## Day 2 — Database and migrations

**Goal:** schema v1 in migrations, DB running in Docker.

- `docker-compose.yml` with the pgvector-enabled Postgres image; healthcheck; named volume.
- Alembic init; write migration set per `database-design.md`: extensions (`uuid-ossp`/`citext`/`vector`), users/sessions, workflow tables (with the `UNIQUE (definition_id, version_number)` constraint), requests/events (with the single-active-run partial unique index on `ai_runs`), documents/chunks (ivfflat index built in a post-seed migration step), AI run tables (including the `citations` snapshot column), approval tables (unique decision per task), notifications, audit logs with grants.
- Core DB session/engine module; seeded dev data script (three users — one per role) marked idempotent.

```powershell
docker compose up -d db
Set-Location backend; .\.venv\Scripts\Activate.ps1; alembic upgrade head; alembic downgrade -1; alembic upgrade head; Set-Location ..
```

**Exit check:** upgrade/downgrade/upgrade cycle succeeds; `\dt` shows expected tables; seed rerun is a no-op.

## Day 3 — Identity and RBAC

**Goal:** register/login/refresh/logout working with real tokens.

- Argon2 password hashing; user/session models wired; JWT issuance with `jti`; hashed refresh sessions with rotation and reuse detection (reuse revokes the session); logout revocation.
- RBAC dependency (`require_role(...)`); role re-derived from DB per request; last-active-admin guard stubs.
- Tests: auth matrix — valid login, wrong password 401, expired token 401, employee hitting admin route 403.
- FastAPI error envelope + health endpoint.

**Exit check:** `pytest tests/test_auth*` green; curl login → call `/users` with employee token → 403.

## Day 4 — Workflows module

**Goal:** admins can define and version workflows.

- CRUD per API spec §5 (payload contract including the routing-rule operator allowlist); immutable versions; activation endpoint; stage + routing-rule rows.
- Routing-rule evaluator (allowlisted operators `eq/neq/gt/gte/lt/lte/in`) as pure functions with exhaustive unit tests; the evaluator excludes the requester from eligible approver resolution (self-approval prohibition begins here, not at the UI).
- Seed: expense-reimbursement, leave-request, equipment-purchase definitions with v1 blueprints (schemas, stages, one threshold rule each).

**Exit check:** seeded rules resolve expected routes, and no rule resolves to the requester (unit tests + one API round-trip).

## Day 5 — Requests module and state machine

**Goal:** the product's backbone — request lifecycle.

- Request CRUD + `structured_data` validation against workflow `field_schema`.
- Transition engine: event → allowed-status map; `request_events` rows; audit rows on every transition; optimistic concurrency via `updated_at`.
- Employee endpoints: create draft, submit, mine list, detail with events, update, cancel; submit enforces the single-active-run guard (`409 active_run_exists`).
- Generate the initial typed API client from the backend's OpenAPI schema and keep it regenerated as endpoints land — this spreads Day 11's frontend plumbing across the week instead of concentrating it.
- Tests: full allowed/forbidden transition matrix; schema validation failure shapes; concurrent-submit race resolves to one run.

**Exit check:** an API-level test walks draft → submitted → cancelled and asserts every forbidden jump raises.

## Day 6 — Documents ingestion pipeline

**Goal:** policy upload → chunk rows with embeddings.

- Upload endpoint (allowlist, size cap, sanitized storage); parsers for TXT/MD/PDF (PDF via a bounded parsing lib; failure → `ingestion_status=failed`, surfaced not swallowed).
- Chunker with overlap windows carrying heading path; Gemini embedding client (key from env; missing key → ingestion stops at `pending`, UI shows why).
- Write chunks + vectors; status transitions `pending → parsing → chunking → embedding → indexed`; build the ivfflat index after this first successful seed load (per `database-design.md`).
- Sample policy pack authored in `sample-data/policies/` (expense, leave, procurement policies — 3–5 short Markdown files with clear numbered sections).

**Exit check:** seed script ingests the pack end-to-end in Docker; chunk counts and statuses correct in DB.

## Day 7 — Semantic search + integration checkpoint

**Goal:** RAG retrieval usable by both API and (soon) agent.

- `semantic_search(query, k, filters)`: embed query, vector search (exact scan while the chunk table is small, per the database doc), similarity floor, metadata filters; citation payload shape (chunk id, heading path, excerpt, score).
- `POST /search/policy` endpoint + admin document/chunk read endpoints.
- Integration milestone demo script: login as admin → upload policy → search "meals limit client dinner" → expect the expense-policy chunk in top results.

**Exit check:** scripted search returns the right section for at least three curated queries (record them as the retrieval smoke set).

## Day 8 — Agent graph, part 1

**Goal:** classify → extract → completeness → context tools → retrieval nodes running.

- LangGraph state schema; node functions as injectable callables (model client behind an interface for mocking).
- Tool registry + allowlist + Pydantic argument validation with context-bound argument injection (requester/request ids come from the request record, never from model output) and a per-run call cap.
- Structured-output calls with one retry, then failure → run marked failed and request routed onward without recommendation (graceful degradation path tested).
- Prompts v1 as versioned templates; `ai_runs`/`ai_run_steps` persistence from node entry/exit.
- Mocked-model unit tests for node logic and retry paths.

**Exit check:** submitting a seeded request (with mocked model) produces a persisted run with steps.

## Day 9 — Agent graph, part 2: tools, routing, pause

**Goal:** the full bounded agent including human-in-the-loop.

- Wire `search_policy`, `lookup_request_history`, `check_budget` through the registry; `tool_executions` rows with the `blocked` path tested.
- `reason_and_recommend` node with citation-required schema; post-parse citation verification against retrieved chunk ids; verified citations persisted as snapshots on the run row.
- `resolve_route` using Day-4 evaluator (requester excluded); `pause_for_approval`: checkpoint serialization to `ai_runs.checkpoint`, approval task creation, run marked paused.
- Scenario tests (mocked model): complete request → run pauses with task row and checkpoint blob.

**Exit check:** request in `awaiting_approval` has a resumable checkpoint; blocked-tool unit test writes `blocked` row.

## Day 10 — Approvals + resume

**Goal:** the human loop closes.

- Approval endpoints (queue, task get, decide) with assignee-only enforcement, requester-exclusion re-check (`403 self_approval_forbidden`), comment-required-on-reject, idempotent replay protection.
- Resume path: decision → graph resumes from checkpoint → `apply_decision` → `requests.transition()` → notification + audit rows.
- Tests: approve/reject flows, double-decision 409, wrong-assignee 403, self-approval attempt 403.

**Exit check:** backend end-to-end test (mocked model): register → submit → AI run → approve → status `approved` → audit and event history complete.

## Day 11 — Frontend: auth, employee journeys

**Goal:** usable employee experience.

- Typed API client regenerated from the FastAPI OpenAPI schema (initial generation already exists from Day 5).
- Login/register pages; protected layout with role-aware navigation.
- Employee pages: request list, submission wizard (per-workflow dynamic fields from `field_schema`), request detail with event timeline and AI recommendation panel (rendered as text, citations linked to the persisted snapshot excerpts).

**Exit check:** manual walk-through of submission → `needs_information` resubmit flow in the browser against the running backend.

## Day 12 — Frontend: manager and admin screens

**Goal:** the one-screen decision experience (the product's money shot).

- Manager: queue with filters; decision screen combining request, extracted fields, recommendation + confidence + rationale, cited passages (from the run's citation snapshot), and the decide action with comment validation.
- Admin: workflows list/version editor; documents upload + ingestion status; users + role management; AI run inspector rendered as a read-only table view (steps, tool calls, checkpoint status); audit log browser with minimal filters.
- Integration milestone: full demo path exercised in-browser (same scenario as Day 10's test).

**Exit check:** happy-path demo (employee submit → manager approve) works entirely through the UI.

## Day 13 — Testing and security hardening

**Goal:** depth where it counts.

- Fill test matrix gaps: RBAC role×endpoint×object cases; upload allowlist rejections; citation-verification edge cases; state-machine concurrency (optimistic-lock collision test); self-approval prohibition at routing and at decide time; single-active-run guard under a concurrent-submit race.
- Add `pip-audit` + `npm audit` steps; gitleaks pre-commit hook; verify `.env` ignore and `.env.example` completeness.
- CSP/security headers on the web layer; CORS allowlist only.
- Manual security checklist from `security-design.md` §10 executed and recorded.

## Day 14 — Docker, CI, and release polish

**Goal:** one command for anyone; green pipelines.

- Dockerfiles (non-root, pinned bases) for backend/frontend; compose profiles for full stack; migrations + seed on first start.
- GitHub Actions: jobs for lint (ruff), typecheck (mypy, tsc), pytest with Postgres service, audits, frontend build, backend image build, and the OpenAPI client-regeneration diff check (breaking contract changes fail the build). Optional manual job: real-Gemini scenario tests.
- README: quickstart (PowerShell), architecture summary linking these docs, demo script.

```powershell
docker compose up --build
# then, in another terminal:
docker compose exec api alembic upgrade head
docker compose exec api python scripts/seed.py
```

**Exit check:** fresh clone → `docker compose up --build` → seed → demo path succeeds with no manual fixes.

## Day 15 — Evaluation, docs, and demo

**Goal:** evidence, not vibes.

- Run the agent evaluation harness (golden set from `ai-agent-workflow.md` §8); record results honestly in `docs/ai-eval-notes.md` — including failures; a portfolio shows judgment, not perfection.
- Final pass: doc consistency sweep, seed demo data narrative (three named users, realistic requests), screen-record script and talking points for interviews.
- Tag `v0.1.0`; write release notes listing what works and what is future work.

---

## Scope Relief Valves (use in this order)

1. Drop the admin analytics counts (FR-13) — queues already convey the story.
2. Reduce manager queue filters to status-only.
3. Simplify admin screens: AI run inspector and audit browser become plain read-only tables with no drill-down detail pages.
4. Ship leave + expense workflows polished, mark equipment-purchase as seeded-but-secondary.
5. Never cut: state machine + audit trail, human-in-the-loop resume, citation-grounded recommendations, CI. These four are the project's identity.

## Standing Conventions

- PowerShell syntax for every documented command; no bash-isms.
- Every day ends with tests or a scripted manual check committed alongside.
- No invented metrics: anything numeric in README/docs must come from Day 15's recorded evaluation notes.
