# AGENTS.md — Working Conventions for AETHERFLOW

This file tells any AI coding agent (or human contributor) how to work in this repository. Read `docs/` before changing code: the documents there are the source of truth for scope and design. If code and docs disagree, fix one of them deliberately in the same change — never let them drift silently.

## Project Identity

AETHERFLOW is an intelligent enterprise workflow orchestration platform: employees submit requests (expense, leave, equipment), an AI agent grounded in company policy (RAG) prepares a recommendation, and managers make the final call. Python/FastAPI backend, Next.js frontend, PostgreSQL + pgvector, LangGraph + Gemini. **Modular monolith** — see `docs/system-architecture.md`.

Non-negotiable product rule: **the AI never finalizes a business decision**. It recommends; a human approves. Do not add autonomous approval paths, even behind flags, unless the docs are updated first.

## Repository Layout

```
backend/            FastAPI app (app/modules/<module>/: router, service, models, schemas)
frontend/           Next.js App Router (src/app route groups per role)
docs/               Design documents (authoritative)
sample-data/        Sample policy pack + seed data
docker-compose.yml  Local stack (api, web, db with pgvector)
.github/workflows/  CI
```

## Environment Commands (Windows PowerShell)

Use PowerShell syntax only. Use `;` rather than `&&`.

```powershell
# Backend
python -m venv backend\.venv
backend\.venv\Scripts\Activate.ps1
pip install -e backend[dev]
alembic upgrade head                    # from backend/

# Frontend
Set-Location frontend; npm install; npm run dev; Set-Location ..

# Full stack
docker compose up --build
docker compose exec api alembic upgrade head
docker compose exec api python scripts/seed.py

# Quality gates (run before claiming any task done)
backend\.venv\Scripts\python.exe -m ruff check backend
backend\.venv\Scripts\python.exe -m mypy backend
backend\.venv\Scripts\python.exe -m pytest backend\tests
Set-Location frontend; npm run build; Set-Location ..
```

Never run dev servers or watch-mode commands as blocking steps; start them in the background or ask the user to run them.

## Architecture Rules

1. **Module boundaries:** each `app/modules/<name>/` package owns its tables and logic. Other modules may import a module's service interface; **never** its models or tables directly. Dependencies may point to `identity`/`audit` freely; otherwise follow `requests → ai_orchestration → approvals`. No cycles.
2. **State machine:** only `requests.transition(request, event)` changes request status. AI runs and approvals produce rows; they do not mutate status directly.
3. **Validation at boundaries:** every request body, query, model output, and tool-argument payload passes a Pydantic schema. Unknown fields reject.
4. **Audit:** any state-changing action writes an audit row through the `audit` module in the same transaction.
5. **AI containment:** tools live in the server-side allowlist registry; model text is never parsed for executable instructions; recommendations carry verified chunk-ID citations before persistence.
6. **No secrets in code/logs/images.** Configuration comes from environment variables validated by Pydantic Settings. `.env` is never committed.

## Coding Standards

- **Backend:** Python 3.12, typed signatures everywhere, mypy strict for new modules. Ruff formatting and lint rules as pinned in `pyproject.toml`. Services thin, routers thinner: routers parse/auth, services decide.
- **Frontend:** TypeScript strict mode; API types come from the generated client built off the backend's OpenAPI schema — do not hand-write request/response types. Never use `dangerouslySetInnerHTML`; model output renders as plain text.
- **Migrations:** Alembic autogenerate then hand-review; every migration must downgrade cleanly (verify before committing).
- **Tests:** unit tests for pure logic (state machine, RBAC, routing rules, chunking, citation checks, tool registry); integration tests for API flows against real Postgres; agent tests run against a mocked model client by default.
- **Commits:** small, descriptive, imperative subject lines. Never commit commented-out code or TODOs without an issue reference.

## Definition of Done (per task)

1. Behavior matches the relevant doc section (`docs/api-specification.md` for endpoints, `docs/database-design.md` for schema, etc.).
2. The quality gates above pass locally.
3. New/changed behavior has tests at the layer that matters (unit for logic, integration for flows).
4. Docs updated when the change alters a documented contract.
5. No invented metrics in code comments, docs, or README — numbers must be measured or omitted.

## When Unsure

If a request seems to contradict these documents, or requires a decision the docs don't cover (new module, new external dependency, schema change beyond additive), stop and ask the user rather than improvising. Prefer reversible, small changes; avoid broad refactors that no task asked for.
