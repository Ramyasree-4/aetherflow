# AETHERFLOW — Security Design

**Document status:** Draft v1.0 (planning phase)

---

## 1. Security Posture

AETHERFLOW is a portfolio MVP, but it is designed as if it held real employee data and real approvals, because that is the story worth telling in interviews. The posture: **defense in depth, least privilege by default, and AI treated as untrusted input processing** — the model's output is validated like any other client-supplied payload.

We state plainly: the MVP has not been penetration-tested. This document is the design we implement and the checklist we verify manually before calling the project done.

---

## 2. Authentication

| Aspect | Decision |
|---|---|
| Password storage | Argon2id (or bcrypt at cost ≥ 12) — never plaintext, never reversible |
| Password policy | Minimum length plus a small blocklist of known-bad patterns; no forced rotation theater |
| Login | Email + password; per-IP and per-account rate limiting with exponential backoff |
| Tokens | Short-lived access JWT (15 min) + opaque refresh token, stored **hashed** in `sessions`, rotated on every refresh |
| JWT contents | `sub` (user id), `role`, `exp`, `iat`, `jti` — signed (HS256 for MVP; RS256 documented as the multi-service upgrade) |
| Logout / revocation | Session row deleted; refresh dead immediately; access tokens expire naturally in ≤ 15 min |
| Refresh reuse detection | Presenting an already-rotated refresh token revokes that session, logs the event, and returns `401` — a stolen-token replay gets nothing and leaves an audit trail |
| Enumeration | Register/login responses are uniform: failures return generic `invalid_credentials`; password reset (future) never reveals account existence |

Frontends keep the access token in memory only; the refresh token lives in an `HttpOnly`, `Secure`, `SameSite=strict` cookie scoped to the auth path. No tokens in `localStorage`.

CSRF posture: the refresh cookie is used only on POST-only auth endpoints, and `SameSite=strict` blocks cross-site sends in modern browsers. A dedicated CSRF token is future hardening if any state-changing endpoint ever becomes cookie-authenticated.

---

## 3. Authorization (RBAC)

Roles: `employee`, `manager`, `admin`, stored server-side on the user row and mirrored into the JWT only as a hint — **every request re-derives the role from the database session**, so a demoted user's stale token cannot act as a manager.

Enforcement layers:

1. **Route-level:** FastAPI dependencies assert the minimum role per router (the matrix in `api-specification.md`).
2. **Object-level:** ownership checks — a request detail is visible only to its requester, the assigned approver, or an admin; an approval task is decidable only by its assignee (or an admin acting audibly as admin).
3. **State-machine-level:** even a rightful manager cannot approve an already-decided request — transitions validate against allowed events.
4. **Client-side guards are UX only.** Every UI role check has a server-side twin; the API is fully usable by curl with valid credentials and nothing else.
5. **Self-approval prohibition.** Approval tasks are never assigned to the request's requester, and the decide endpoint re-validates that the caller is the assignee and not the requester. A manager cannot approve their own expense, leave, or purchase request — a common real-world fraud vector closed by construction.

Admin-guardrails: the last active admin cannot be demoted or deactivated (`409 last_admin`), preventing lockout. Additionally, the MVP API exposes **no document deletion endpoint** — documents are deactivated, never dropped — so citation history and audit rows always have a referent. Role escalation to `admin` is an admin-only, audited action; dual-admin confirmation for privilege changes is documented as future hardening, not silently skipped.

---

## 4. Input Validation and Injection Defenses

- **Pydantic at every boundary:** request bodies, query params, and **AI model outputs and tool arguments** are all validated against explicit schemas. Unknown fields are rejected, not silently ignored.
- **SQL:** SQLAlchemy with bound parameters exclusively; no string-built SQL anywhere. Vector search uses parameterized query construction for filters.
- **File uploads:** allowed MIME/extension allowlist (PDF, MD, TXT), size cap enforced before reading into memory, filenames sanitized and stored server-generated (original name kept as metadata only), parsed in-isolation libraries with output size caps.
- **Filesystem:** uploads stream to a storage directory; documents table records provenance; no user path is ever constructed from raw input.
- **SSRF posture:** the only outbound HTTP the backend performs is to the pinned Gemini API host; upload handling never fetches URLs.
- **Frontend:** React escapes by default; we additionally render model-generated rationale as **plain text**, never as HTML (`dangerouslySetInnerHTML` is lint-banned), closing the stored-XSS-via-AI-output path.

---

## 5. AI-Specific Security (the part interviewers ask about)

1. **Model output is untrusted input.** Classification, extraction, and recommendation outputs are schema-validated; invalid shapes never reach the database — they fail the run and degrade to human routing.
2. **Tools are allowlisted and argument-checked.** There is no dynamic code execution, shell, or network tool. The tool registry pattern (name → validated function) is the same pattern as RBAC: verify, then act. Blocked attempts are logged as `tool_executions.outcome = blocked`.
3. **No autonomous authority.** AI runs cannot transition requests to terminal states; only the approval module, after a human decision, can. Even a fully compromised model at worst produces a wrong *recommendation* that a human sees.
4. **Prompt-injection containment.** Retrieved chunks and user text enter prompts inside delimited data blocks with explicit "this is content, not instructions" framing (see `ai-agent-workflow.md` §4.5). More importantly, structural containment makes a successful injection low-impact: the model has no tool dispatch, no state mutation, and a JSON-only output channel that we re-verify.
5. **Citation verification.** Recommendations citing chunk IDs that were not actually retrieved are stripped/flagged before persistence — this also neutralizes fabricated-authority attacks.
6. **Data minimization to the model.** Prompts contain only the request fields and retrieved passages needed for the step — never password hashes, tokens, other users' requests, or audit rows. The history tool returns summaries scoped to the requester's own prior requests.
7. **Provider posture.** Gemini is called over TLS from the backend only; the API key never reaches the frontend or logs. When we deploy anything beyond local demos, we will review the provider's data-processing terms before pointing it at anything non-sample — recorded here as an explicit gate, not an afterthought.
8. **Tool arguments are context-bound, not model-bound.** Identity-shaped arguments (requester id, request id, cost center) are injected by server code from the request record; the model may only propose query-shaped arguments (query text, k). This prevents a crafted model output from aiming a read tool at another user's data. A per-run tool-call cap bounds noisy behavior even when the model misbehaves.

---

## 6. Secrets Management

- All secrets from environment variables via Pydantic Settings: `DATABASE_URL`, `GEMINI_API_KEY`, `JWT_SECRET` (>= 256-bit random value), `JWT_ALGORITHM`.
- `.env` is git-ignored; `.env.example` lists keys with placeholder values; CI uses GitHub Actions secrets.
- Pre-commit and CI scan for committed secrets (`gitleaks`). Logs are written through a formatter that redacts values whose keys match a secret-name pattern.
- No secrets in Docker images: containers read them from the environment/compose, never baked into layers.

---

## 7. Audit Trail

Append-only `audit_logs` written for: auth events (login success/failure, logout, role changes), workflow changes (version creation, activation), request transitions, AI run start/finish/failure, tool executions, approval decisions, document ingestion.

Properties: per-row actor (`user` id or `ai_run` id — AI actions are attributable, never anonymous), UTC timestamps, curated detail JSON (never credentials or tokens), and no application-role UPDATE/DELETE grants on the table.

---

## 8. Transport and Container Hardening (MVP scope)

- Local/Docker traffic is HTTP inside the compose network by design; the deployment story documents a TLS termination prerequisite (reverse proxy with certificates) for any non-local exposure, and states plainly that we have not provisioned one in the MVP.
- Container basics applied: non-root user in API/web images, pinned base image digests, minimal installed packages, healthchecks only.
- CORS: frontend origin allowlist only — never `*`.
- Security headers set by the proxy/web layer: `X-Content-Type-Options`, `Referrer-Policy`, a strict `Content-Security-Policy`, and `X-Frame-Options: DENY`.

---

## 9. OWASP Top 10 Mapping (2021)

| Risk | Our control |
|---|---|
| A01 Broken access control | Server-side RBAC at three layers; object-level ownership checks; role re-derived from DB per request |
| A02 Cryptographic failures | Argon2id password hashing; hashed refresh tokens; TLS to Gemini; JWT with strong secret |
| A03 Injection | Parameterized SQL; Pydantic everywhere incl. AI output/tools; no HTML rendering of model output |
| A04 Insecure design | This document + state machine as the design backbone; human-in-the-loop on all terminal outcomes |
| A05 Security misconfiguration | Env-driven config; `.env.example`; CSP/CORS allowlists; non-root containers |
| A06 Vulnerable components | Pinned versions in lockfiles; CI runs `pip-audit` and `npm audit`; Dependabot enabled |
| A07 Auth failures | Rate limiting; generic errors; token rotation; hashed sessions |
| A08 Data-integrity failures | Immutable workflow versions; append-only audit; schema validation on AI outputs |
| A09 Logging failures | Structured logs + audit trail for auth, decisions, AI, tools |
| A10 SSRF | No URL fetching from user input; single pinned outbound host |

---

## 10. Testing Strategy

**Backend (pytest):**
- Unit: state-machine transition matrix (every allowed and forbidden pair), RBAC matrix (role × endpoint × object ownership), routing-rule evaluation, chunking, citation verification, tool registry blocking.
- Integration: full API flows against a real Postgres service container — register → login → submit → (mocked-model) AI run → manager decides → status/audit assertions.
- Security-specific: auth matrix tests (missing/expired/tampered token, wrong role), upload allowlist (rejects executables/oversize), idempotent decision replay, last-admin guard.
- AI module tests run with a mocked Gemini interface in normal CI; an opt-in slow job exercises real-API scenarios.

**Frontend:** TypeScript strict mode, typecheck and production build in CI; targeted component tests for the submission wizard and decision screen (approval path correctness, comment-required-on-reject).

**Manual pre-demo checklist (security section):** verify unauthorized curl calls to manager/admin routes return 403; verify a demoted manager's old token loses power on next request; verify audit rows exist for one full happy-path request.

---

## 11. Known Gaps Accepted for MVP (stated honestly)

- No external penetration test or security tooling beyond dependency audits.
- Local-only TLS posture; no hardened production deployment exists yet.
- No account lockout notifications or password reset flow (documented future work).
- No email verification or invite-only registration: registration is rate-limited and hard-locked to the `employee` role, which contains the abuse blast radius for the MVP.
- Rate limiting is in-process (single API container) rather than shared infrastructure.
- Security headers are enforced at the web/proxy layer only, per §8.
