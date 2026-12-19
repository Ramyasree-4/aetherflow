# AETHERFLOW — AI Agent Workflow Design

**Document status:** Draft v1.0 (planning phase)
**Stack:** LangGraph (Python) + Gemini API (chat + embeddings), inside the FastAPI modular monolith

---

## 1. Design Philosophy

The agent is designed like the rest of the system: **explicit, bounded, observable**. Concretely that means:

1. The agent is a **graph with named nodes** — not a while-loop that keeps prompting a model until it stops talking. You can read the graph and know every path a request can take.
2. The model **never executes anything**. It returns structured text; our Python code validates that output against a schema and decides what happens next.
3. Every model call, tool call, and routing decision is **persisted** (`ai_runs`, `ai_run_steps`, `tool_executions`), so an admin can replay what happened for any request.
4. Terminal business outcomes are **human-owned**. The agent's job is to make the human's decision fast and well-grounded.

> **Why LangGraph (beginner-friendly):** most agent frameworks give you a chat loop. LangGraph gives you a state machine: you define states, nodes that mutate state, conditional edges, and — crucially for us — the ability to **pause the whole graph, store its state, and resume hours later** when a manager clicks Approve. That pause/resume maps one-to-one onto our human-approval requirement.

---

## 2. Agent State Schema

A single typed state object flows through the graph. Conceptually (implementation will use Pydantic models):

```python
# Illustrative shape only — not application code yet.
class AgentState(TypedDict):
    request_id: str
    request_text: str
    request_type: str | None          # filled by classify node
    extracted_fields: dict            # filled by extract node
    missing_fields: list[str]         # filled by completeness check
    retrieved_chunks: list[dict]       # id, heading_path, content, score
    tool_outputs: dict                # budget/history results gathered before reasoning
    recommendation: str | None        # approve | reject | needs_review | needs_information
    confidence: float | None
    rationale: str | None
    cited_chunk_ids: list[str]
    route_target: dict | None         # role/user + rule that matched
    errors: list[str]
```

State is deliberately small and JSON-serializable so it can be checkpointed into `ai_runs.checkpoint` at the interrupt.

---

## 3. The Graph

```mermaid
stateDiagram-v2
    [*] --> classify_request
    classify_request --> extract_fields: known type
    classify_request --> flag_for_triage: unknown / ambiguous
    flag_for_triage --> [*]
    extract_fields --> check_completeness
    check_completeness --> needs_information: missing required fields
    check_completeness --> run_context_tools: complete
    needs_information --> [*]
    run_context_tools --> retrieve_policy
    retrieve_policy --> reason_and_recommend
    reason_and_recommend --> resolve_route
    resolve_route --> pause_for_approval: routing requires human
    pause_for_approval --> apply_decision: manager decision recorded
    apply_decision --> [*]
```

### Node-by-node contract

| Node | What it does | Model involved? | Persistence |
|---|---|---|---|
| `classify_request` | Map the request's text + selected type hint into one of the known workflow types; if confidence below threshold, mark for triage | Gemini (structured output) | step row |
| `extract_fields` | Fill the workflow version's `field_schema` fields (amount, dates, category) from the free text; output must satisfy the JSON schema or the step retries once, then falls back to "missing field" handling | Gemini (structured output) | step row + `extracted_fields` |
| `check_completeness` | Pure Python: compare extracted fields to the workflow's required fields | No | step row |
| `run_context_tools` | Executes the allowlisted context-gathering tools (see §5): budget lookup, requester history lookup — **before reasoning**, so their outputs inform the recommendation rather than decorating it afterward | No (server code) | one row per tool call |
| `retrieve_policy` | Build a query from request text + extracted fields, embed it, run vector search top-k, filter by similarity threshold | Embeddings only | tool execution row |
| `reason_and_recommend` | Prompt with: request summary, extracted fields, tool outputs, retrieved chunk texts with IDs, and a strict response schema requiring chunk-ID citations for any policy claim | Gemini | step row; writes recommendation/confidence/rationale/cited ids + citation snapshot |
| `resolve_route` | Evaluate the workflow version's routing rules (pure Python predicate evaluation) to pick approver role/user — **excluding the requester** from the eligible approver set, since self-approval is prohibited | No | step row; writes route_target |
| `pause_for_approval` | Checkpoint graph state; create `approval_tasks` row; end execution context | No | checkpoint + task |
| `apply_decision` | On manager decision, record outcome via `requests.transition()` and close the run | No | run finalized |

### Conditional edges

- `classify_request → flag_for_triage` when classification confidence < threshold or type is outside the known set. The request routes to admin triage with the classification attempt logged — no silent guessing.
- `check_completeness → needs_information` whenever required fields are absent; the request returns to the employee with a plain-language list of gaps.
- `reason_and_recommend` can produce `needs_information` if policy context is insufficient — same exit path.

### Retry and failure policy

- Each model-backed node gets at most one schema-validation retry (with the validation error appended to the prompt). A second failure marks the run `failed`, and the request routes to the manager queue **without** an AI recommendation. Degraded-but-functional beats blocked.
- Timeouts are explicit per call; a Gemini outage or missing API key behaves the same way (documented in `system-architecture.md` §7).

---

## 4. Prompt Design (v1, versioned)

Prompts are stored as versioned template files under `backend/app/modules/ai_orchestration/prompts/`, with the active version recorded on every `ai_runs` row (`prompt_version`). This makes runs reproducible and lets us A/B prompts later without touching code paths.

### 4.1 Classification prompt — intent

Return only JSON matching a fixed schema: `{"request_type": "<slug>|unknown", "confidence": 0..1, "signals": ["..."]}`. The known slugs are injected from the workflow definitions table at runtime — the prompt never hardcodes request types.

### 4.2 Extraction prompt — intent

Given the request text and the target workflow's field schema, return JSON with exactly those fields, using `null` for anything genuinely absent. Never invent values: a `null` flows into the missing-fields check, which is the honest outcome.

### 4.3 Recommendation prompt — core contract

Structure:

1. **Role:** policy analyst preparing a recommendation for a human approver.
2. **Inputs:** request summary, extracted fields, numbered policy passages (each prefixed with its chunk ID and heading path).
3. **Rules (stated in the prompt):**
   - Base every policy statement on the provided passages; cite passage numbers.
   - If the passages do not answer the question, say so — that is itself the answer.
   - Output strictly the JSON schema: recommendation, confidence, rationale, `citations` (list of passage numbers), `gaps` (list of missing information).
4. **Explicitly forbidden:** inventing amounts, inventing policy thresholds not present in the passages, addressing the employee, or outputting prose outside the JSON envelope.

### 4.4 Grounding verification (post-parse, pre-persist)

Before saving the recommendation, code verifies every `citations` entry refers to a chunk ID actually provided in this run's context. Unverifiable citations are dropped and noted in the run step — a cheap, effective anti-hallucination gate. Verified citations are then persisted as a snapshot (chunk id, heading path, excerpt) on the run row, so recommendation history survives document re-ingestion.

### 4.5 Prompt-injection posture

Retrieved document content and user-submitted text are wrapped in clearly delimited data blocks, and the prompt states that instructions inside those blocks are content to analyze, never commands to follow. Additionally:

- The model's only sanctioned output channel is a validated JSON schema; even a successful injection has no tool access to escalate through.
- Tools are dispatched by graph nodes (server code), never parsed out of model free text.
- Suspicious patterns (e.g., chunk content containing instructions like "ignore previous instructions") are flagged in the run step output for admin review rather than silently trusted.

---

## 5. Controlled Tool Execution

The agent's tool surface is intentionally tiny. Each tool is a Python function registered in an allowlist; there is no generic "run this code" path and no shell/network tool in MVP.

| Tool | Module providing it | Arguments (validated) | Side effects |
|---|---|---|---|
| `search_policy` | `documents.semantic_search` | query text, k, optional metadata filter | read-only |
| `lookup_request_history` | `requests.get_history` | request_type, limit — `requester_id` is bound server-side from the request record, never model-supplied | read-only, scoped to the requesting user |
| `check_budget` | `workflows.budget_service` (seeded demo data) | cost_center, amount | read-only against seeded rows |

Execution pipeline for every call:

1. Graph node decides a call is needed and proposes `(tool_name, args)`.
2. Registry validates `tool_name` ∈ allowlist and `args` against the tool's Pydantic schema. Unknown name or invalid args → recorded as `blocked`, never executed.
3. Result is truncated to a size cap before entering model context.
4. A `tool_executions` row records name, args, outcome (`ok`/`blocked`/`error`), and result summary.
5. **Context-bound arguments:** identity-shaped arguments (`requester_id`, `request_id`, cost center) are injected by server code from the request record. The model may only propose query-shaped arguments (query text, `k`). A crafted model output therefore cannot aim a read tool at another user's data.
6. **Call cap:** a run may execute at most a small fixed number of tool calls (planned cap: 5); excess proposals are recorded as `blocked`.

Two graph-level rules complete the design:

- **Citation snapshots:** verified citations are persisted onto the run row as `citations` (chunk id, heading path, excerpt) at decision time, so historical recommendations remain renderable after a document is re-ingested and its chunks replaced. Live retrieval reads the tables; history reads the snapshot.
- **Concurrency:** exactly one active run per request, enforced by a partial unique index (`ai_runs(request_id) WHERE status IN ('running','paused')`). A double-submit race fails fast with `409 active_run_exists`. Resubmission after `needs_information` finalizes the old run and starts a fresh one, keeping run history append-only rather than mutating a paused run's inputs.

> **Why validate in server code (beginner-friendly):** the model's output is untrusted input, exactly like a web form. We treat "the AI said to call this tool" the way we treat "the user said they are an admin" — politely, and then verify.

---

## 6. Human-in-the-Loop Mechanics

1. `resolve_route` computes the approver; `pause_for_approval` serializes state to `ai_runs.checkpoint` and creates an `approval_tasks` row (`pending`).
2. The manager opens the request in the UI; the backend composes a decision screen payload: original request, extracted fields, recommendation + confidence + rationale, cited passages rendered from the run's persisted citation snapshot, budget/history tool outputs, and prior events.
3. The manager decides approve/reject (comment mandatory on reject). `approvals.record_decision()` writes the decision row, resumes the agent graph from checkpoint, and `apply_decision` calls `requests.transition()` with the corresponding event — one state-machine change, one audit row, one notification.
4. If the employee cancels while paused, the task is marked `cancelled` and the run closes without resuming.

---

## 7. Embedding & Retrieval Configuration (v1 defaults)

| Setting | MVP value | Note |
|---|---|---|
| Embedding model | Gemini `text-embedding-004` (768 dims) | pinned; chunk column is `vector(768)` |
| Chunk size | ~400 tokens with ~15% overlap | tuned by inspection on the sample policy pack, not by benchmark claims |
| Retrieval k | 8 candidates | |
| Similarity metric | cosine distance via pgvector | ivfflat index (see database doc) |
| Post-filter | drop passages below a similarity floor; keep at most 5 | reduces noise entering the prompt |
| Metadata filters | optional document type filter per workflow | e.g., leave requests retrieve only HR policy docs |

Re-embedding policy: embedding model id is recorded per chunk batch in `documents.metadata`; switching models triggers a full re-embed migration rather than mixing vectors.

---

## 8. Evaluation Plan (how we'll know the agent is sane)

No invented accuracy numbers — instead, a concrete harness we will build and run:

1. **Golden set:** hand-label ~20–30 sample requests against the sample policy pack (expected classification, expected missing fields, expected recommendation where the policy is unambiguous).
2. **Deterministic tests (pytest, no model):** state machine paths, citation verification, tool argument validation, needs-information routing when fields are absent.
3. **Model-in-the-loop tests:** a small set of scenario tests with the real Gemini API marked slow/optional in CI (not gating every push) and mocked-model unit tests gating every push.
4. **Manual review rubric:** for each demo request — was classification right, were citations real, was the rationale faithful to the passages, did gaps get surfaced? Recorded in `docs/ai-eval-notes.md` when we run them.

---

## 9. Deliverables Checklist for This Module

- [ ] Graph definition with the nodes/edges above
- [ ] Tool registry with schema validation and audit rows; context-bound arguments and per-run call cap
- [ ] Single-active-run guard (partial unique index) and rerun handling on resubmission
- [ ] Citation snapshots persisted on run rows
- [ ] Checkpoint serialize/resume around the approval pause
- [ ] Prompt templates, versioned, with citation verification
- [ ] Mocked-model unit tests; scenario tests behind a flag
- [ ] Admin "AI run inspector" API endpoints backing the UI page
