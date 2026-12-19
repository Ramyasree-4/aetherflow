# AETHERFLOW — System Architecture

**Document status:** Draft v1.0 (planning phase)

---

## 1. Architecture at a Glance

AETHERFLOW is a **modular monolith**: one FastAPI backend process, one Next.js frontend, one PostgreSQL database (with the pgvector extension). Docker Compose runs all of them plus nothing else.

### Why a modular monolith (beginner-friendly version)

A microservices system splits an application into many independently deployed programs. That buys team autonomy and independent scaling, but costs you network calls, distributed transactions, and operational overhead on day one. A modular monolith keeps **one deployable unit** but organizes the code **as if it were services**: each module owns its tables, its domain logic, and its public interface. Other modules talk to that interface only — never directly to its tables.

For a solo-built portfolio project on a 15-day budget, this is the correct trade: enterprise-style rigor (clear boundaries, dependency rules, per-module tests) without the operational tax. And because the boundaries are real, any module could be extracted into a service later without a rewrite.

```mermaid
flowchart LR
    subgraph Client["Browser"]
        UI["Next.js + React + TypeScript UI"]
    end

    subgraph Server["FastAPI Modular Monolith (single process)"]
        GW["API layer: routers, auth middleware, RBAC"]
        subgraph Modules
            IAM["identity<br/>(users, roles, sessions)"]
            WF["workflows<br/>(templates, stages, thresholds)"]
            REQ["requests<br/>(lifecycle, state machine)"]
            DOC["documents<br/>(ingestion, chunking, pgvector search)"]
            AG["ai-orchestration<br/>(LangGraph agent, tools)"]
            APP["approvals<br/>(manager decisions)"]
            AUD["audit<br/>(append-only event log)"]
        end
    end

    DB[("PostgreSQL + pgvector")]
    GEM["Gemini API<br/>(chat + embeddings)"]

    UI -->|"HTTPS / JSON (REST)"| GW
    GW --> IAM & WF & REQ & DOC & APP & AG & AUD
    REQ -->|"request submitted event"| AG
    AG -->|"tool: search_policy"| DOC
    AG -->|"LLM calls"| GEM
    DOC -->|"embedding writes / vector search"| DB
    IAM & WF & REQ & APP & AUD --> DB
```

---

## 2. Module Map and Ownership

Each module is a Python package under `backend/app/modules/<name>/` with the same internal layout: `router.py`, `service.py`, `models.py` (SQLAlchemy), `schemas.py` (Pydantic), and `repository.py` where useful.

| Module | Owns (tables) | Public interface for other modules | Must NOT do |
|---|---|---|---|
| `identity` | `users`, `sessions` (refresh tokens) | `get_current_user`, role checks | Know anything about workflows |
| `workflows` | `workflow_definitions`, `workflow_versions`, `workflow_stages`, `routing_rules` | `resolve_route(request_type, amount, …)` | Execute AI logic |
| `requests` | `requests`, `request_events` | `submit()`, `transition()`, `get_history()` | Call the LLM directly |
| `documents` | `documents`, `document_chunks` | `ingest_document()`, `semantic_search(query, k)` | Depend on any other module's tables |
| `ai-orchestration` | `ai_runs`, `ai_run_steps`, `tool_executions` | `run_agent(request_id)` | Mutate request state directly (it proposes transitions; `requests` applies them) |
| `approvals` | `approval_tasks`, `approval_decisions` | `create_task()`, `record_decision()` | Bypass the requests state machine |
| `audit` | `audit_logs` | `record(actor, action, entity, detail)` | Be called by frontend (internal-only) |
| `notifications` | `notifications` | `push(user_id, message)` | Send email in MVP |

**Dependency rule:** dependencies may point from any module to `identity` and `audit` (cross-cutting), and otherwise only along the flow `requests → ai-orchestration → approvals`. A CI check will forbid imports that violate this rule (enforced with `import-linter` in the backend package config).

### Request lifecycle ownership

The `requests` module owns the **state machine** and is the only module allowed to change a request's status. The AI module produces a *recommendation* row; the approval module produces a *decision* row; both call `requests.transition()` with an explicit event so every change is validated and logged.

---

## 3. Request Lifecycle State Machine

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> SUBMITTED: employee submits
    SUBMITTED --> AI_REVIEW: agent run starts
    AI_REVIEW --> AWAITING_APPROVAL: agent recommends routing to manager
    AI_REVIEW --> NEEDS_INFORMATION: agent finds missing fields / low confidence
    NEEDS_INFORMATION --> SUBMITTED: employee updates request
    AWAITING_APPROVAL --> APPROVED: manager approves
    AWAITING_APPROVAL --> REJECTED: manager rejects
    APPROVED --> COMPLETED: terminal bookkeeping done
    REJECTED --> [*]
    COMPLETED --> [*]
    DRAFT --> CANCELLED: employee cancels
    NEEDS_INFORMATION --> CANCELLED: employee cancels
```

Every arrow is one named event. `requests.transition(request, event)` validates the event against the allowed map and appends a `request_events` row — invalid transitions raise and roll back.

---

## 4. AI Orchestration Flow (LangGraph)

The agent is an explicit graph, not a free-form chat loop. Each node is a small function with typed state; edges are conditional. This makes the agent debuggable and its behavior explainable — the same properties we want from the rest of the codebase.

```mermaid
flowchart TD
    START((request submitted)) --> CLASSIFY["node: classify_request<br/>→ request_type or FLAG_FOR_TRIAGE"]
    CLASSIFY -->|known type| EXTRACT["node: extract_fields<br/>structured output schema"]
    CLASSIFY -->|unknown| TRIAGE["node: flag_for_triage<br/>(ends run, routes to admin)"]
    EXTRACT --> MISSING{"node: check_completeness<br/>required fields present?"}
    MISSING -->|gaps| NEEDINFO["route: needs_information<br/>request returns to employee"]
    MISSING -->|complete| TOOLCTX["node: run_context_tools<br/>budget check, history lookup<br/>(allowlisted, server-executed)"]
    TOOLCTX --> RETRIEVE["node: retrieve_policy<br/>tool: documents.semantic_search"]
    RETRIEVE --> REASON["node: reason_and_recommend<br/>Gemini call with tool outputs<br/>+ citation-required schema"]
    REASON --> ROUTE["node: resolve_route<br/>rule engine picks approver<br/>(requester excluded)"]
    ROUTE --> PAUSE{{"INTERRUPT: persist graph state,<br/>create approval_task, stop"}}
    PAUSE -->|manager decides| RESUME["node: apply_decision<br/>record outcome, close run"]
    RESUME --> END((request terminal state))
```

Key points, in plain language:

- **Nodes are testable functions.** Classification, extraction, and completeness checks are unit-testable without any model call (the model-backed nodes are injected through an interface so tests can mock them).
- **Tools are ours, not the model's.** The graph decides which tools to call and with what arguments; the model proposes, our code validates arguments against a Pydantic schema and then executes. The tool allowlist lives in server code.
- **Human-in-the-loop is a first-class pause.** When routing completes, the graph persists its state (serialized into `ai_runs.checkpoint`) and creates an `approval_tasks` row. When the manager decides, we resume the graph from that checkpoint — this is exactly the interrupt/resume pattern LangGraph is built around.
- **No autonomous terminal action.** The `apply_decision` node only *records* the manager's decision through the requests state machine.

---

## 5. RAG Pipeline

```mermaid
flowchart LR
    subgraph Ingestion["Admin upload (offline path)"]
        U["PDF / Markdown / TXT"] --> P["parse to text"]
        P --> C["chunk: overlap windows,<br/>carry title + section metadata"]
        C --> E["embed chunks<br/>(Gemini embeddings)"]
        E --> S[("document_chunks<br/>pgvector")]
    end

    subgraph Retrieval["Per request (online path)"]
        Q["request text + extracted fields"] --> EMB["embed query"]
        EMB --> V["vector similarity search<br/>top-k chunks"]
        V --> RER["light relevance filter<br/>(score threshold)"]
        RER --> CTX["cited context bundle<br/>chunk ids + texts"]
    end

    CTX --> AGENT["reason_and_recommend node"]
```

Beginner-friendly notes:

- **Chunking strategy:** fixed-size windows with overlap (target roughly a few hundred tokens per chunk), each chunk carrying `document_id`, title, and heading path so citations read like "Expense Policy → Section 4.2".
- **Hybrid search** (keyword + vector) is a documented future improvement; MVP uses vector search with metadata filters plus a similarity threshold.
- **Anti-hallucination guardrail:** the recommendation prompt requires the model to cite chunk IDs it was given, and the response schema forbids policy claims without a citation. Retrieved document text is treated as untrusted data (see `security-design.md`). Persisted recommendations carry a citation snapshot (chunk id, heading path, excerpt) on the run row, so history survives document re-ingestion.

---

## 6. Frontend Architecture (Next.js + React + TypeScript)

- **App Router** with server components for data-fetch-heavy pages (queues, dashboards) and client components for interactive forms.
- **API client layer:** a single typed client module generated against the FastAPI OpenAPI schema (e.g., `openapi-typescript`), so request/response types match the backend contract at build time.
- **Route groups:** `/(auth)`, `/(employee)`, `/(manager)`, `/(admin)` with layout-level guards. Guards are UX only — the backend enforces authorization regardless.
- **State:** server components + minimal client state; no global store needed for MVP.
- **Pages (MVP):** login/register; employee request list + submission wizard + detail timeline; manager approval queue + decision screen (request, recommendation, citations side by side); admin pages for workflows, documents (upload + ingestion status), users, AI runs, audit log.

---

## 7. Deployment View

```mermaid
flowchart TB
    DEV["Developer machine (Windows)"] -->|"docker compose up"| COMPOSE

    subgraph COMPOSE["docker-compose.yml (local & demo)"]
        WEB["container: web<br/>(Next.js)"]
        API["container: api<br/>(FastAPI + uvicorn)"]
        PG["container: db<br/>(postgres + pgvector image)"]
    end

    API -->|"SQLAlchemy, connection pool"| PG
    WEB -->|"browser calls API directly<br/>(or Next rewrites proxy)"| API
    API -->|"HTTPS, outbound only"| GEMINI["Gemini API"]

    subgraph CI["GitHub Actions"]
        L["ruff lint"] --> T["pytest (unit + integration)"]
        T --> B["build images"]
        B --> F["frontend type-check + build"]
    end
```

Notes:

- The database container uses the official `pgvector`-enabled PostgreSQL image so the extension is available without custom image building.
- Migrations run as an API-container startup step in local/demo mode (Alembic `upgrade head`), and explicitly as a separate CI/job step elsewhere.
- Gemini is the only external runtime dependency; the app must degrade gracefully (mark AI runs failed, route requests to managers) if the key is absent — a demo environment without a key still works for the non-AI paths.

---

## 8. Cross-Cutting Concerns

| Concern | Approach |
|---|---|
| Configuration | Pydantic `Settings` from environment variables; `.env` git-ignored, `.env.example` committed |
| Auth | JWT access tokens (short-lived) + refresh tokens stored hashed in `sessions`; RBAC dependency on every protected route |
| Errors | Uniform error envelope (`code`, `message`, `details`) mapped from typed exceptions |
| Logging | Structured JSON logs with request IDs; no secrets or PII beyond user IDs |
| Audit | Append-only `audit_logs` written through the `audit` module for every state change, AI run, and tool call |
| Concurrency | Single active agent run per request (partial unique index); optimistic locking on request updates; idempotency keys on submit/decide endpoints |
| Background work | Ingestion and agent runs execute in the request path for MVP simplicity, bounded by small payloads; moving them to a worker queue (e.g., Celery/Redis) is documented future work — the module interfaces are shaped so this is a swap, not a redesign |

---

## 9. Repository Layout (planned)

```
AETHERFLOW/
├── AGENTS.md
├── docs/                     # the documents you are reading
├── backend/
│   ├── app/
│   │   ├── main.py           # FastAPI app factory
│   │   ├── core/             # settings, security, db session, errors
│   │   ├── modules/
│   │   │   ├── identity/
│   │   │   ├── workflows/
│   │   │   ├── requests/
│   │   │   ├── documents/
│   │   │   ├── ai_orchestration/
│   │   │   ├── approvals/
│   │   │   ├── notifications/
│   │   │   └── audit/
│   │   └── api/              # router aggregation, dependencies
│   ├── alembic/              # migrations
│   ├── tests/                # unit + integration
│   ├── pyproject.toml
│   └── Dockerfile
├── frontend/
│   ├── src/app/              # Next.js App Router route groups
│   ├── src/components/
│   ├── src/lib/api/          # typed API client
│   └── Dockerfile
├── sample-data/policies/      # sample policy pack (Markdown) + seed script data
├── docker-compose.yml
└── .github/workflows/ci.yml
```

---

## 10. Architectural Decision Records (summary)

| # | Decision | Rationale | Rejected alternative |
|---|---|---|---|
| ADR-1 | Modular monolith | Solo project, 15-day scope, real boundaries preserved | Microservices (operational tax), single-layer CRUD app (no boundaries) |
| ADR-2 | FastAPI | Async, Pydantic validation, auto OpenAPI — fits an API-first, typed contract | Django (heavier for an API-centric MVP), Flask (more manual wiring) |
| ADR-3 | PostgreSQL + pgvector | One database for relational integrity and vector search; fewer moving parts | Dedicated vector DB (extra service, duplicated source of truth) |
| ADR-4 | LangGraph | Explicit graphs with checkpointing and interrupt/resume — maps directly onto our human-approval pause | Free-form agent loops (harder to audit and resume) |
| ADR-5 | Next.js + TypeScript | Typed end-to-end contract with the backend; strong portfolio signal | Plain React SPA (loses server components + typed contract ergonomics) |
| ADR-6 | AI recommends only | Bounded blast radius; auditable human accountability; matches enterprise buying constraints | Autonomous approval (unsafe without an evaluation harness) |
