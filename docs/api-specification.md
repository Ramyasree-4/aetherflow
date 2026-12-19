# AETHERFLOW — API Specification

**Document status:** Draft v1.0 (planning phase)
**Base URL:** `/api/v1`
**Transport:** HTTPS JSON (REST). FastAPI publishes the authoritative, machine-readable OpenAPI schema at `/api/v1/openapi.json` and docs at `/docs` — this document is the human-designed contract the implementation must satisfy.

---

## 1. Conventions

- **IDs:** UUIDs (string form).
- **Timestamps:** ISO-8601 UTC (`2026-12-19T14:03:11Z`).
- **Auth:** `Authorization: Bearer <access_jwt>` for all routes except the auth endpoints in §3.
- **Errors:** uniform envelope for every non-2xx:

```json
{
  "error": {
    "code": "invalid_transition",
    "message": "Request cannot move from 'rejected' to 'approved'.",
    "details": { "from": "rejected", "event": "manager_approved" }
  }
}
```

Canonical error codes (the implementation maps typed exceptions to these, and tests assert the mapping):

| HTTP | `code` | Raised where |
|---|---|---|
| 400 | `invalid_request` | malformed envelope, unparsable body |
| 401 | `invalid_credentials`, `session_expired`, `token_invalid` | login failure, refresh failure, bad/expired JWT |
| 403 | `forbidden`, `self_approval_forbidden` | role denial, object-level ownership denial, requester==decider |
| 404 | `not_found` | unknown id — uniform, so existence is not disclosed |
| 409 | `invalid_transition`, `task_already_resolved`, `last_admin`, `active_run_exists` | state conflicts, replays, lockout guards |
| 422 | `validation_failed`, `comment_required` | schema violations (per-field details), reject without comment |
| 429 | `rate_limited` | throttling, with `Retry-After` |

- **Pagination:** cursor-free page params for MVP — `?page=1&page_size=20` (`page_size` max 100). Lists return `{ "items": [...], "total": n, "page": p, "page_size": s }`.
- **Roles:** `employee ⊂ manager ⊂ admin` permission-wise; each endpoint lists its minimum role.
- **Audit:** every mutating endpoint writes an `audit_logs` row via the audit module (not shown per endpoint below).

---

## 2. Endpoint Index

| Area | Endpoints | Min role |
|---|---|---|
| Auth | login, refresh, logout, register | public |
| Users | list/get, role assignment, activation | admin |
| Workflows | list definitions, get version detail, create/update (new version), activate | admin (read: manager) |
| Requests | create draft, submit, list mine, list queue, get detail, update draft, add info, cancel | employee (queue: manager) |
| Approvals | list my tasks, get task, decide | manager |
| Documents | upload, list, get, ingestion status | admin |
| Search | semantic policy search | manager |
| AI Runs | list, get detail (steps + tool calls) | admin (own-request runs visible to requester/manager via request detail) |
| Audit | list with filters | admin |
| Notifications | list mine, mark read | employee |
| Meta | health, OpenAPI, version | public |

---

## 3. Auth Endpoints

### POST /api/v1/auth/register
Public. Creates an employee-role account (role escalation is admin-only by design).
Request: `{ "email": "...", "password": "...", "full_name": "..." }` — password policy enforced server-side (min length, breached-pattern checks we define in security-design).
Response `201`: `{ "user": {User}, "tokens": {Tokens} }`.

### POST /api/v1/auth/login
Request: `{ "email": "...", "password": "..." }`.
Response `200`: `{ "tokens": { "access_token": "...", "token_type": "bearer", "expires_in": 900, "refresh_token": "..." } }`.
Response `401` `invalid_credentials` on failure. Login attempts are rate-limited per email + IP (see security doc).

### POST /api/v1/auth/refresh
Request: `{ "refresh_token": "..." }` — validated against hashed `sessions` row; rotates the session.
Response `200`: new `Tokens`. `401` `session_expired` otherwise.

### POST /api/v1/auth/logout
Auth required. Deletes the caller's session row.
Response `204`.

**Shared schemas:**

```json
User     = { "id": uuid, "email": str, "full_name": str, "role": "employee|manager|admin", "is_active": bool }
Tokens   = { "access_token": str, "token_type": "bearer", "expires_in": int, "refresh_token": str }
```

---

## 4. Users (admin)

- `GET /users?page=&q=` → paginated `User` list.
- `GET /users/{id}` → `User`.
- `PATCH /users/{id}/role` — body `{ "role": "manager" }`; forbidden to demote the final active admin (guarded server-side, `409 last_admin`).
- `PATCH /users/{id}/status` — body `{ "is_active": false }`; same last-admin guard.

---

## 5. Workflows (admin; managers may read)

- `GET /workflows` → definitions with their latest version summary.
- `GET /workflows/{definition_id}/versions/{version}` → `WorkflowVersionDetail`:
  `{ "definition": {...}, "version": n, "field_schema": {...}, "required_fields": [...], "stages": [{ "order": 1, "key": "ai_review", "type": "agent" }, { "order": 2, "key": "manager_approval", "type": "human" }], "routing_rules": [...] }`
- `POST /workflows` — create a definition plus its first immutable version:

```json
{
  "name": "Expense Reimbursement",
  "slug": "expense-reimbursement",
  "version": {
    "field_schema": {
      "type": "object",
      "properties": {
        "amount":      { "type": "string", "format": "decimal" },
        "currency":    { "type": "string", "enum": ["EUR", "USD"] },
        "category":    { "type": "string" },
        "expense_date_start": { "type": "string", "format": "date" },
        "expense_date_end":   { "type": "string", "format": "date" }
      }
    },
    "required_fields": ["amount", "currency"],
    "stages": [
      { "order": 1, "key": "ai_review", "type": "agent" },
      { "order": 2, "key": "manager_approval", "type": "human" }
    ],
    "routing_rules": [
      { "attribute": "amount", "operator": "gt",  "value": "5000", "route_to_role": "admin",   "priority": 10 },
      { "attribute": "amount", "operator": "lte", "value": "5000", "route_to_role": "manager", "priority": 1 }
    ]
  }
}
```

  Responds `201` with the created `WorkflowVersionDetail`. Routing-rule operators are allowlisted server-side: `eq`, `neq`, `gt`, `gte`, `lt`, `lte`, `in`; anything else is `422`.
- `POST /workflows/{definition_id}/versions` — same `version` payload shape; creates a **new immutable version** row (editing never mutates an existing version). Responds `201`.
- `POST /workflows/{definition_id}/activate` — body `{ "version": n }`; requests submitted afterward bind to the activated version. Responds `204`.

---

## 6. Requests (employee baseline)

### POST /requests
Body:
```json
{
  "workflow_slug": "expense-reimbursement",
  "title": "Client visit — Munich, travel and meals",
  "description": "Visited the Acme account on Dec 2–3. Train tickets, two hotel nights, client dinner.",
  "structured_data": {
    "amount": "845.20",
    "currency": "EUR",
    "category": "travel",
    "expense_date_start": "2026-12-02",
    "expense_date_end": "2026-12-03"
  }
}
```
Server validates `structured_data` against the active version's `field_schema` (`422 validation_failed` with per-field details). Creates a `draft` request.
Response `201`: `RequestDetail`.

### POST /requests/{id}/submit
Validates completeness of required fields; fires `submitted`, which enqueues the AI run (synchronously in MVP). Response `200` includes the resulting status — expected `ai_review` or `needs_information`.

### GET /requests/mine — paginated list of caller's requests (any status).
### GET /requests/queue — manager only; pending approval tasks joined with request summaries; filters `?type=&status=`.
### GET /requests/{id} — visible to requester, assigned manager, admin. Returns:

```json
{
  "request": { "id": "...", "status": "needs_information", "structured_data": {...}, ... },
  "events": [ { "event_type": "submitted", "actor_user_id": "...", "occurred_at": "..." } ],
  "ai_recommendation": {
    "run_id": "...",
    "recommendation": "needs_information",
    "confidence": 0.62,
    "rationale": "Policy §4.2 requires itemized receipts above €50; receipt list missing.",
    "citations": [
      { "chunk_id": "...", "heading_path": "Expense Policy → 4.2 Receipts", "excerpt": "..." }
    ],
    "gaps": ["itemized_receipts"]
  }
}
```
`ai_recommendation` is `null` until a run has produced one; the field's presence, not client guessing, drives the UI.

### PATCH /requests/{id} — employee, `draft`/`needs_information` only; re-validates schema.
### POST /requests/{id}/information — employee resubmits updated fields from `needs_information`; transitions back to `submitted`.
### POST /requests/{id}/cancel` — employee own request, non-terminal statuses only.

---

## 7. Approvals (manager)

### GET /approvals/tasks/mine
Paginated `ApprovalTaskSummary`: `{ "task_id", "request": {summary}, "recommendation": {...}|null, "created_at", "task_status" }`.

### POST /approvals/tasks/{task_id}/decide
Body: `{ "decision": "approve|reject", "comment": "..." }` — comment **required** for `reject` (`422 comment_required`).
Effects: decision row persisted; agent graph resumed from checkpoint; request transitioned (`approved`/`rejected`); notification to requester; audit rows written. Tasks are never assigned to the requester at routing time, and this endpoint re-checks that the caller is the assignee and not the requester (`403 self_approval_forbidden`).
Response `200` with the updated request status. `409 task_already_resolved` on double decision.

---

## 8. Documents & Search (admin; search also manager)

- `POST /documents` — multipart upload: `file` (PDF/MD/TXT, size-capped) + `title`, optional `metadata` (e.g., `{ "policy_area": "expenses" }`). Returns `202` with `{ "document_id", "ingestion_status": "pending" }`.
- `GET /documents` — list with ingestion statuses.
- `GET /documents/{id}` — metadata + chunk count (not raw content).
- `POST /documents/{id}/reingest` — re-run the pipeline (e.g., after embedding model change).
- `GET /documents/{id}/chunks?chunk_id=` — admin chunk viewer for verifying **live retrieval**. Historical citations on AI runs render from the `ai_runs.citations` snapshot (chunk id + heading path + excerpt captured at decision time), so document re-ingestion never breaks old recommendations.
- There is deliberately **no document delete endpoint** in the MVP; documents are deactivated instead. This keeps citation history and audit rows resolvable.
- `POST /search/policy` — body `{ "query": "...", "k": 5, "filter": { "policy_area": "expenses" } }` → `{ "results": [ { "chunk_id", "document_title", "heading_path", "excerpt", "score" } ] }`. Used by the manager's policy search box and the agent's `search_policy` tool (same underlying service).

---

## 9. AI Runs (admin; scoped visibility otherwise)

- `GET /ai/runs?request_id=&status=` — paginated run summaries.
- `GET /ai/runs/{id}` — full inspector payload: state snapshots per step (`ai_run_steps`), every `tool_execution` (name, args, outcome), model id, prompt version, recommendation, citations, timings, and `checkpoint_status` (`paused_awaiting_approval` / `finalized` / `failed`).

---

## 10. Audit (admin)

- `GET /audit/logs?actor=&entity_type=&entity_id=&from=&to=&page=` — append-only log, newest first; items shaped `{ "id": uuid, "actor_user_id": uuid|null, "actor_type": "user"|"ai_run"|"system", "action": str, "entity_type": str, "entity_id": uuid|null, "detail": jsonb, "occurred_at": timestamptz }`. Responses never include password hashes or tokens; detail JSON is curated per action type.

---

## 11. Notifications

- `GET /notifications/mine` — newest first; items shaped `{ "id": uuid, "request_id": uuid|null, "message": str, "read_at": timestamptz|null, "created_at": timestamptz }`.
- `POST /notifications/{id}/read` → `204`; only the owning user's notification rows are addressable (`404` otherwise).

---

## 12. Meta

- `GET /health` → `{ "status": "ok", "db": "ok" }` (checks DB round-trip).
- `GET /api/v1/openapi.json` — authoritative schema; the frontend's typed client is generated from this file.

---

## 13. Cross-Cutting Behaviors

- **Rate limits:** auth endpoints strictest (per-IP + per-account); AI-triggering endpoints (submit) moderate; read endpoints generous. Limits return `429` with `Retry-After`.
- **Idempotency:** decision and submit endpoints accept an optional `Idempotency-Key` header; replays return the original result rather than duplicating state changes (simple keyed store in MVP).
- **Contract safety:** CI regenerates the typed client from the live OpenAPI schema and fails the build on breaking diffs, so backend changes surface at build time rather than as runtime UI breakage.
- **Versioning:** breaking changes go to `/api/v2`; additive fields within `/api/v1` are allowed and the typed client regenerates from OpenAPI.
- **Client contract:** the Next.js app imports a generated typed client from the OpenAPI schema; hand-written request types are lint-forbidden.
