# AETHERFLOW — Database Design

**Document status:** Draft v1.0 (planning phase)
**Engine:** PostgreSQL 16 with the `pgvector` extension

---

## 1. Design Principles

1. **Each module owns its tables.** No module reads or writes another module's tables directly; cross-module data access goes through that module's service layer. Foreign keys across module boundaries are allowed (they reference ids, not logic).
2. **Append-only where history matters.** Request events, AI run steps, tool executions, approval decisions, and audit logs are never updated or deleted — they are the system's memory and its compliance story.
3. **JSONB for genuinely open shapes only.** Workflow field schemas and AI metadata are open-ended; everything with a known shape gets real columns.
4. **Migrations are code.** Alembic migrations are checked in, reviewed, and the only way schema changes happen.
5. **Constrained `text` over native enums for evolving value sets.** Roles and request statuses are stored as `text` columns with `CHECK` constraints. A native PostgreSQL enum requires a special `ALTER TYPE` migration to add a value; a `CHECK` constraint is an ordinary, reversible migration. Immutable-by-nature values (audit action names are free text anyway) do not need this trade, so it applies only where the value set may grow.

---

## 2. Entity-Relationship Overview

```mermaid
erDiagram
    users ||--o{ sessions : "has"
    users ||--o{ requests : "submits"
    users ||--o{ approval_tasks : "acts on"
    users ||--o{ approval_decisions : "records"
    users ||--o{ audit_logs : "causes"

    workflow_definitions ||--o{ workflow_versions : "versions"
    workflow_versions ||--o{ workflow_stages : "contains"
    workflow_versions ||--o{ routing_rules : "governs"
    workflow_definitions ||--o{ requests : "typed by"

    requests ||--o{ request_events : "history"
    requests ||--o{ ai_runs : "analyzed by"
    requests ||--o{ approval_tasks : "routed to"
    requests ||--o{ notifications : "notifies about"

    ai_runs ||--o{ ai_run_steps : "step log"
    ai_runs ||--o{ tool_executions : "tool calls"

    approval_tasks ||--o| approval_decisions : "resolved by"

    documents ||--o{ document_chunks : "chunked into"

    users {
        uuid id PK
        citext email UK
        text password_hash
        text full_name
        enum role
        bool is_active
        timestamptz created_at
        timestamptz updated_at
    }
    workflow_definitions {
        uuid id PK
        text slug UK
        text name
        text description
        bool is_active
    }
    workflow_versions {
        uuid id PK
        uuid definition_id FK
        int version_number
        jsonb field_schema
        jsonb required_fields
        uuid created_by FK
        timestamptz created_at
    }
    workflow_stages {
        uuid id PK
        uuid version_id FK
        int order_index
        text stage_key
        enum stage_type
    }
    routing_rules {
        uuid id PK
        uuid version_id FK
        text attribute
        text operator
        text value
        text route_to_role
        int priority
    }
    requests {
        uuid id PK
        uuid requester_id FK
        uuid workflow_definition_id FK
        uuid workflow_version_id FK
        text title
        text description
        jsonb structured_data
        enum status
        decimal amount
        text currency
        uuid current_stage_id FK
        timestamptz submitted_at
        timestamptz decided_at
        timestamptz created_at
        timestamptz updated_at
    }
    request_events {
        uuid id PK
        uuid request_id FK
        enum event_type
        uuid actor_user_id FK
        uuid actor_ai_run_id
        jsonb payload
        timestamptz occurred_at
    }
    documents {
        uuid id PK
        text title
        text source_filename
        text content_type
        enum ingestion_status
        uuid uploaded_by FK
        timestamptz created_at
        timestamptz ingested_at
    }
    document_chunks {
        uuid id PK
        uuid document_id FK
        int chunk_index
        text heading_path
        text content
        vector embedding
        jsonb metadata
        timestamptz created_at
    }
    ai_runs {
        uuid id PK
        uuid request_id FK
        enum run_status
        text model_id
        text prompt_version
        text recommendation
        decimal confidence
        text rationale
        jsonb extracted_fields
        jsonb cited_chunk_ids
        jsonb citations
        jsonb checkpoint
        timestamptz started_at
        timestamptz finished_at
    }
    ai_run_steps {
        uuid id PK
        uuid run_id FK
        text node_name
        text step_type
        jsonb input_summary
        jsonb output_summary
        timestamptz occurred_at
    }
    tool_executions {
        uuid id PK
        uuid run_id FK
        text tool_name
        jsonb arguments
        jsonb result_summary
        enum outcome
        timestamptz executed_at
    }
    approval_tasks {
        uuid id PK
        uuid request_id FK
        uuid ai_run_id FK
        text assigned_role
        uuid assigned_user_id FK
        enum task_status
        timestamptz created_at
        timestamptz resolved_at
    }
    approval_decisions {
        uuid id PK
        uuid task_id FK
        uuid manager_user_id FK
        enum decision
        text comment
        timestamptz decided_at
    }
    audit_logs {
        uuid id PK
        uuid actor_user_id FK
        text actor_type
        text action
        text entity_type
        uuid entity_id
        jsonb detail
        timestamptz occurred_at
    }
    sessions {
        uuid id PK
        uuid user_id FK
        text refresh_token_hash
        timestamptz expires_at
        timestamptz created_at
    }
    notifications {
        uuid id PK
        uuid user_id FK
        uuid request_id FK
        text message
        bool read_at
        timestamptz created_at
    }
```

---

## 3. Table Details and Rationale

### 3.1 `users` / `sessions` — owned by `identity`

- `email` uses the `citext` extension for case-insensitive uniqueness.
- `role` is `text` with a `CHECK` constraint over (`employee`, `manager`, `admin`) — see design principle 5 for why not a native enum.
- `password_hash` stores argon2 (or bcrypt) output — never passwords, never reversible.
- `sessions` stores only the **hash** of the refresh token; a leaked database row cannot be replayed as a valid token.

### 3.2 `workflow_definitions`, `workflow_versions`, `workflow_stages`, `routing_rules` — owned by `workflows`

- Definitions are logical ("expense reimbursement"); **versions** are the editable blueprint. Editing a workflow creates a new immutable version row. In-flight requests keep pointing at the version they were submitted under — this gives us painless versioning without a temporal-database setup.
- `field_schema` (JSONB) holds a JSON-Schema-like description of the structured fields for that request type; the API validates submissions against it.
- `routing_rules` are simple attribute predicates (`amount > 5000 → manager_role=department_head`). Deliberately not a Turing-complete rules engine; predicates are evaluated by code against an allowlist of operators (`eq`, `gt`, `lt`, `in`).

### 3.3 `requests`, `request_events` — owned by `requests`

- `status` mirrors the state machine in `system-architecture.md`: `draft`, `submitted`, `ai_review`, `needs_information`, `awaiting_approval`, `approved`, `rejected`, `completed`, `cancelled` — stored as `text` + `CHECK` per design principle 5.
- `structured_data` (JSONB) holds type-specific fields validated against the workflow version's schema.
- `amount`/`currency` are promoted to real columns because routing rules and queues filter on them.
- `request_events` is the timeline: one row per transition, with either a user actor or an AI-run actor, never both.
- `actor_ai_run_id` is a plain UUID **without** a foreign key to `ai_runs`. Reason: `ai_runs.request_id` already references `requests`; adding the reverse FK would create a circular FK dependency across two modules and complicate deletes for no integrity gain the service layer cannot provide. Referential validity is enforced where runs and events are written, and the column is indexed for run-history lookups.

### 3.4 `documents`, `document_chunks` — owned by `documents`

- `ingestion_status`: `pending → parsing → chunking → embedding → indexed` / `failed`.
- `document_chunks.embedding` is `vector(768)` — the output dimension of the Gemini embedding model we plan to use (`text-embedding-004`). Pinning the dimension in the column type is a pgvector best practice; if we switch embedding models later, we re-embed chunks and store the model id in metadata rather than mixing dimensions in one column.
- `heading_path` enables citations like `Expense Policy → 4.2 → Receipts`.

```sql
-- Enabling pgvector (run in a migration, idempotent)
CREATE EXTENSION IF NOT EXISTS vector;

-- Chunk table (illustrative; Alembic owns the real DDL)
CREATE TABLE document_chunks (
    id            uuid PRIMARY KEY,
    document_id   uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    chunk_index   int  NOT NULL,
    heading_path  text NOT NULL DEFAULT '',
    content       text NOT NULL,
    embedding     vector(768) NOT NULL,
    metadata      jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_id, chunk_index)
);

-- Approximate-nearest-neighbor index (IVFflat; exact scan during MVP scale)
CREATE INDEX document_chunks_embedding_idx
    ON document_chunks
    USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100);
```

> **Beginner note:** an ANN index trades a little accuracy for a lot of speed on large tables. At MVP scale (hundreds of chunks) the database would be fast even without it; we create it because it is the realistic production setup and costs little to include. One correction from review: ivfflat index quality depends on having enough rows per list, so the index is built **after** the seed ingestion, not in the initial empty-table migration, and the search service prefers an **exact** vector scan until chunk count crosses a documented threshold — the choice is made at runtime, not hardcoded.

### 3.5 `ai_runs`, `ai_run_steps`, `tool_executions` — owned by `ai-orchestration`

- One `ai_runs` row per agent execution against a request.
- `recommendation` enum: `approve`, `reject`, `needs_review`, `needs_information`; `confidence` is the model-reported score stored for transparency — we treat it as a weak signal that only ever routes toward humans, never away from them.
- `cited_chunk_ids` records what the model cited; `citations` (JSONB) is the **citation snapshot** — chunk id, heading path, and excerpt text captured at decision time. The snapshot matters because re-ingesting a document replaces its chunks; without a snapshot, historical recommendations would render broken citations. History reads use the snapshot; live search uses the tables.
- `checkpoint` (JSONB) holds serialized LangGraph state at the interrupt, enabling resume when the manager decides.
- `ai_run_steps` logs each node execution; `tool_executions` logs every tool call with arguments and outcome — the "what did the AI actually do" table.

### 3.6 `approval_tasks`, `approval_decisions` — owned by `approvals`

- A task is created when the agent run pauses at routing. `task_status`: `pending`, `resolved`, `cancelled` (e.g., requester cancelled).
- A decision row is created exactly once per task; it references the manager and carries the comment (mandatory on rejection).

### 3.7 `audit_logs` — owned by `audit`

- Append-only. No UPDATE/DELETE grants for the application role; a migration note documents this.
- `actor_type` distinguishes `user`, `ai_run`, and `system`, so AI-caused changes are never confused with human ones.

### 3.8 `notifications`

Minimal in-app notification rows; delivery channels are future work.

---

## 4. Indexing Plan

| Table | Index | Purpose |
|---|---|---|
| `requests` | `(requester_id, created_at DESC)` | employee's own list |
| `requests` | `(status, created_at DESC)` where status in active states | manager queue |
| `requests` | `(workflow_definition_id, status)` | per-type counts for dashboards |
| `approval_tasks` | `(assigned_user_id, task_status)` | manager's pending queue |
| `document_chunks` | ivfflat on `embedding` | semantic search |
| `document_chunks` | GIN on `metadata` | filtered retrieval (e.g., document type) |
| `audit_logs` | `(occurred_at DESC)`, `(entity_type, entity_id)` | browsing and entity lookup |
| `ai_runs` | `(request_id, started_at DESC)` | run history per request |
| `ai_runs` | partial unique `(request_id) WHERE status IN ('running','paused')` | single-active-run guard |
| `ai_runs` | `(status)` | run-status dashboards |
| `tool_executions` | `(run_id)` | inspector lookups |
| `approval_decisions` | unique `(task_id)` | one decision per task, belt-and-braces with service checks |
| `sessions` | `(user_id)`, partial on unexpired refresh hash lookup | token refresh path |

---

## 5. Data Integrity Rules

- All FKs use explicit `ON DELETE` behavior: `RESTRICT` for anything audit-relevant (users, requests, runs); `CASCADE` only where the child is meaningless alone (chunks under a deleted document).
- Status/enum transitions validated in the service layer against the allowed-transition map; the database additionally uses `CHECK` constraints where cheap (e.g., amounts non-negative, confidence between 0 and 1).
- Optimistic concurrency: `requests.updated_at` is compared on update (`WHERE updated_at = :seen_at`) to prevent a manager decision and an employee edit from interleaving.
- Single active agent run per request: a partial unique index on `ai_runs(request_id) WHERE status IN ('running','paused')` makes double-submit races fail at the database instead of producing two competing recommendations. Resubmission after `needs_information` finalizes the old run before a new one starts.
- Approver exclusion: routing must never assign an approval task to the request's requester, and the decision endpoint re-checks assignee identity (see `security-design.md`, RBAC layer 5).
- `workflow_versions` carries `UNIQUE (definition_id, version_number)`; `sessions.refresh_token_hash` is indexed for refresh lookups.
- Timestamps are `timestamptz` everywhere; the API always speaks UTC.

---

## 6. Migration Strategy (Alembic)

1. Every schema change is one or more revision files, generated locally then hand-reviewed before commit.
2. Local loop (PowerShell):

```powershell
# from backend/
.\.venv\Scripts\Activate.ps1
alembic revision --autogenerate -m "add approval tables"
alembic upgrade head
alembic downgrade -1   # verify the downgrade path works before committing
```

3. CI runs `alembic upgrade head` against a disposable Postgres service container, then the integration tests, so a broken migration fails the build.
4. Seed data (demo users per role, three workflow definitions, sample policy pack) lives in an idempotent seed script — safe to run twice.

---

## 7. Backup and Retention Notes (design posture, not yet implemented)

- Local/demo: Docker volume persistence is sufficient; document a `pg_dump` command in the README when we reach deployment hardening.
- Audit rows are never purged in MVP; retention policies (e.g., anonymization of requester identity after N years) are documented as a future compliance task and intentionally not invented now.
