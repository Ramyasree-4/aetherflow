# AETHERFLOW — Product Requirements Document (PRD)

**Project:** AETHERFLOW — Intelligent Enterprise Workflow Orchestration Platform
**Document status:** Draft v1.0 (planning phase, no code written yet)
**Audience:** Portfolio reviewers, hiring managers, and the implementing engineer

---

## 1. Executive Summary

AETHERFLOW is an enterprise web application that combines **structured approval workflows** with an **AI agent that reads company policy, understands employee requests, and prepares decisions for humans**.

In a typical enterprise, an employee submits a request — a purchase requisition, a travel reimbursement, a leave application. That request must be classified, checked against policy, and routed to the right manager for approval. Today this is done with email threads, spreadsheets, and tribal knowledge.

AETHERFLOW digitizes this end to end:

1. **Administrators** define workflow templates (request types, stages, thresholds).
2. **Employees** submit requests through a web UI.
3. An **AI agent** (LangGraph + Gemini) classifies the request, extracts structured fields, retrieves the relevant sections of the company's own policy documents (RAG), and produces a recommendation with citations and a confidence score.
4. **Managers** review the AI recommendation alongside the request and approve or reject it. The AI never silently finalizes a business decision in the MVP — every terminal decision has a human name on it.
5. Every step is audit-logged, including every tool the agent executed.

> **Beginner-friendly framing:** think "expense approval portal" meets "AI assistant that has actually read the employee handbook and shows you the paragraph it used."

---

## 2. Goals and Non-Goals

### Goals (MVP, 15 days)

- G1: Full request lifecycle — submit → AI review → human approval → outcome — for at least three request types: **expense reimbursement**, **leave request**, and **equipment purchase**.
- G2: Admin-managed workflow templates with configurable stages and approval roles.
- G3: Document library where admins upload policy documents (PDF/Markdown/TXT) that are chunked, embedded, and searchable with semantic (vector) search using pgvector.
- G4: A LangGraph agent that runs a bounded, observable state machine: classify → extract → retrieve → reason → recommend → route. It can call a small allowlist of controlled tools, and it pauses for human approval instead of guessing.
- G5: Three-role permission model: **employee**, **manager**, **administrator**, enforced server-side.
- G6: Complete audit trail of user actions, AI decisions, and tool executions.
- G7: Running locally in Docker with one command, with CI (GitHub Actions) executing lint, tests, and builds on every push.

### Non-Goals (explicitly out of scope for MVP)

- Multi-tenant hosting / billing / SaaS onboarding.
- Real payment processing or integration with external finance systems (budget checks are simulated against seeded data).
- Autonomous auto-approval without human sign-off. The agent recommends; humans decide.
- Mobile apps, SSO with corporate identity providers (local JWT auth only).
- Fine-tuning custom models. We use Gemini via API plus prompt engineering and RAG.
- Voice, chatOps, or email ingestion channels (documented as future work).

Stating non-goals keeps the MVP honest and the 15-day plan achievable.

---

## 3. Personas and Roles

| Persona | Role in system | Primary needs |
|---|---|---|
| Priya — Employee | `employee` | Submit requests quickly, see status, get told what policy says about her request |
| Marcus — Manager | `manager` (also holds `employee`) | See a queue of pending approvals with the AI recommendation, policy citations, and request details on one screen; approve/reject with a comment |
| Dana — Administrator | `admin` | Manage users and roles, author workflow templates, upload policy documents, inspect AI decisions and audit logs |

Role rules:

- Every user has exactly one primary role in MVP; managers can also submit their own requests (a manager is a superset of employee permissions).
- Roles are stored server-side and derived from the database — never from client-supplied data.
- `admin` can do everything managers and employees can do.

---

## 4. User Stories

### Employee
- E1: As an employee, I can register and log in so my requests are tied to my identity.
- E2: As an employee, I can submit an expense, leave, or purchase request with both free-text description and structured fields (amount, dates, category).
- E3: As an employee, I can see my request's status and the timeline of events (submitted, AI reviewed, awaiting manager, approved/rejected).
- E4: As an employee, I can read the policy citations the AI used, so I understand an outcome.

### Manager
- M1: As a manager, I can view a queue of requests awaiting my approval.
- M2: As a manager, when I open a request I see the original submission, the AI recommendation, its confidence, and the exact policy passages retrieved — on one page.
- M3: As a manager, I can approve or reject with a mandatory comment on rejection.
- M4: As a manager, I can filter and search my queue by request type and status.

### Administrator
- A1: As an admin, I can create and edit workflow templates: which stages a request type passes through and monetary thresholds that change routing.
- A2: As an admin, I can upload policy documents and see ingestion status (parsed → chunked → embedded → indexed).
- A3: As an admin, I can manage users and assign roles.
- A4: As an admin, I can inspect every AI run: the inputs, the retrieved context, the recommendation, and every tool call the agent made.
- A5: As an admin, I can read the global audit log with filters by actor, entity, and time.

### AI behaviors (system stories)
- AI1: The system classifies each submitted request into a known workflow type, or flags it for manual triage if it cannot.
- AI2: The system extracts structured fields from free text (amount, currency, dates, category) and shows them to the employee before final submission, in "draft review" form.
- AI3: The system retrieves the top-k relevant policy passages for the request and attaches them to the AI recommendation.
- AI4: The system produces a recommendation of `approve`, `reject`, or `needs_information`, with a confidence score and a short rationale grounded in the citations.
- AI5: When required fields are missing or confidence is low, the system routes the request to a human with the gaps clearly listed instead of approving anything.
- AI6: Every AI run records the model version, prompt version, retrieved chunk IDs, and latency so runs are reproducible and inspectable.

---

## 5. Functional Requirements

| ID | Requirement | MVP |
|---|---|---|
| FR-1 | Email/password auth with JWT sessions; password hashing (bcrypt/argon2) | Yes |
| FR-2 | RBAC with `employee`, `manager`, `admin` enforced in API middleware | Yes |
| FR-3 | CRUD for workflow definitions (admin only), versioned templates | Yes (versioning = immutable rows) |
| FR-4 | Request submission with validation per workflow type | Yes |
| FR-5 | Request state machine with allowed transitions only | Yes |
| FR-6 | Document upload (PDF/MD/TXT), parsing, chunking, embedding, vector index | Yes |
| FR-7 | Semantic search over policy documents with citation metadata | Yes |
| FR-8 | LangGraph agent execution per request with persisted state and resume-on-approval | Yes |
| FR-9 | Controlled tool execution: allowlisted tools, schema-validated arguments, per-run audit rows | Yes |
| FR-10 | Manager approval queue and decision recording | Yes |
| FR-11 | Notification list (in-app only; email is future work) | Yes (simple) |
| FR-12 | Audit log for all state-changing actions and all AI/tool activity | Yes |
| FR-13 | Admin dashboards: request volume by status, AI recommendation outcomes | Basic counts only |
| FR-14 | OpenAPI schema auto-published from FastAPI | Yes |
| FR-15 | Self-approval prohibited: an approval task can never be assigned to, or decided by, the request's requester | Yes |
| FR-16 | One active agent run per request; resubmission after `needs_information` closes the prior run and starts a new one | Yes |
| FR-17 | Email/Slack notifications | No — future |
| FR-18 | External integrations (HRIS, ERP) | No — future |

---

## 6. Non-Functional Requirements

These are **targets we design for and verify qualitatively during MVP**, not measured benchmarks. We will not claim performance numbers we have not measured.

- **NFR-1 Security:** OWASP Top 10 awareness in design; parameterized queries only; secrets only via environment variables; all authorization checks server-side; audit records immutable (append-only).
- **NFR-2 Correctness:** the request state machine rejects invalid transitions; the AI layer cannot approve requests — it can only write recommendations.
- **NFR-3 Observability:** structured logs, AI run records with inputs/outputs, and an audit trail sufficient to answer "who/what decided this and why."
- **NFR-4 Reproducibility:** one-command local start with Docker; pinned dependency versions; migrations checked into the repo.
- **NFR-5 Testability:** unit tests for pure logic (state machine, RBAC, chunking), integration tests for API + database, and at least one scripted agent scenario test with a mocked model.
- **NFR-6 Usability:** a manager can review and decide on a request without leaving one screen.
- **NFR-7 Accessibility baseline:** semantic HTML, keyboard navigation, readable contrast in the Next.js UI — applied as conventions rather than a formal audit in MVP.

---

## 7. Key Product Decisions

1. **AI recommends, humans approve.** This is both a safety decision (bounded blast radius for model errors) and a portfolio story (demonstrates human-in-the-loop design, which is what enterprises actually buy).
2. **Modular monolith, not microservices.** One deployable backend with strictly separated internal modules. See `system-architecture.md` for the reasoning — in short: one developer, 15 days, and the module boundaries are drawn so services could be split later.
3. **RAG over the company's own documents** rather than fine-tuning. Grounding answers in retrievable, citable passages is auditable; fine-tuned weights are not.
4. **Three concrete request types, not a generic form builder.** Depth over breadth: the workflow engine still reads templates from configuration, but the MVP ships expense, leave, and purchase.

---

## 8. Success Criteria for the MVP

The MVP is complete when an evaluator can, in a fresh Docker environment:

1. Register three demo users (one per role) via seed script.
2. As admin: create an expense workflow with a threshold rule, upload the sample policy pack (bundled Markdown documents), and watch ingestion complete.
3. As employee: submit an expense request with a free-text description; see extracted fields and status move to AI-reviewed.
4. As manager: open the approval queue, see the AI recommendation with citations and confidence, and approve; observe the request reach `approved` and appear in the audit log.
5. As admin: inspect the AI run page showing the tool calls the agent made for that request.
6. Run the backend test suite green in CI on GitHub Actions.

---

## 9. Future Roadmap (post-MVP, not promised)

- Notification email/Slack delivery; scheduled digest for managers.
- Delegation of approvals and vacation routing.
- Advanced analytics over historical approvals (with real measured data only).
- Multi-tenancy and external SSO (OIDC).
- Optional auto-approval for requests within strict policy bounds, behind an admin feature flag and a full evaluation harness.

---

## 10. Glossary

- **RAG (Retrieval-Augmented Generation):** fetching relevant document passages and giving them to the language model so it answers from your documents instead of its memory.
- **Embedding:** a list of numbers representing the meaning of a text passage; passages with similar meaning have nearby vectors.
- **pgvector:** a PostgreSQL extension that stores and searches these vectors inside the database.
- **LangGraph:** a library for building AI agents as explicit state machine graphs, with support for pausing execution until a human responds.
- **Tool:** a function an AI agent is permitted to call (e.g., "search policy documents"), executed by our server, never by the model directly.
