# ADR-013: Tenant-based Access Control & Multi-tenancy

## Status
Implemented
Extended 2026-04-30 (iter 73) — per-tenant API key management service added with 6 REST endpoints; plaintext returned once on create/rotate, stored as SHA-256 hash in `tenant_api_keys` collection with idempotent revoke and revoke-then-create rotate semantics.

## Context
The patent references a Client System (140) and Admin System (130) that interact with the Model Implementation Service (110) through a network, implying multi-user and potentially multi-tenant access patterns. In an enterprise environment in a large company, multiple teams and use cases need isolated access to their own collections, evaluations, and results while sharing the same platform infrastructure.

The current platform implements user-level data isolation by extracting user identity from the `x-forwarded-preferred-username` proxy header and filtering all data queries by `user_name`. This provides basic per-user tenancy but lacks role-based access control, team-based grouping, or administrative capabilities.

## Decision
Implement tenant-based access control:

1. **User Identity**: Extract user identity from proxy authentication header (`x-forwarded-preferred-username`) with a fallback to a default user ID.
2. **Data Isolation**: Filter all MongoDB queries by `user_name` to ensure users only see their own data.
3. **Per-user Scope**: Collections, documents, Q/A pairs, evaluations, suites, schedules, and reports are all scoped to the authenticated user.
4. **Write Ownership**: All created records include `user_name` field set at creation time.
5. **Update Protection**: Update operations include `user_name` in the query filter to prevent cross-user modification.

## Patent Reference
- Claims: 38 (client system authentication), 39 (admin system access control), 40 (multi-tenant data isolation)
- Figures: FIG 1 (Client System 140, Admin System 130)

## Implementation Status
- [x] User identity extraction from proxy header (`x-forwarded-preferred-username`)
- [x] Default user fallback (DEFAULT_USER_ID=1)
- [x] User-scoped collection queries (`/get_collection`)
- [x] User-scoped Q/A queries (`/get_question_groundtruth`, `/groundtruth_generation/get_question_set`)
- [x] User-scoped evaluation queries (`/evaluation/get_evaluation_list`)
- [x] User-scoped suite queries (`/evaluation/list_suite`)
- [x] User-scoped topic listing (`/evaluation/list_topics`)
- [x] User-scoped report generation
- [x] User-scoped schedule management
- [x] User identity propagated to Databricks jobs (notebook_params)
- [x] Write ownership on all created records
- [x] Role-based access control (RBAC) — `RBACService` in `services/rbac_service.py` with 4 roles: admin, manager, evaluator, viewer
- [x] Admin System (130) implementation — `AdminPanel.jsx` frontend, 13 `/admin/*` API endpoints
- [x] Team/organization-level grouping — teams CRUD via `/admin/teams`, member management via `/admin/teams/{team_name}/members`
- [x] Shared collections across users — `/admin/teams/{team_name}/share` endpoint for resource sharing
- [x] Permission management UI — `AdminPanel.jsx` manages user roles and permissions
- [x] API key management per tenant (auth remains proxy-header-based) — `ApiKeyService` (`services/api_key_service.py`) with `/tenant/api-keys/{create,list,get,revoke,rotate,summary}` REST endpoints; plaintext surfaced once on create/rotate, SHA-256 hashed at rest, idempotent revoke (`skipped_reason=not_found|already_revoked`), rotate = revoke-then-create preserving caller-visible name (iter 73, 2026-04-30)
- [x] Resource quotas per tenant — `/admin/quotas` endpoints, `resource_quotas` MongoDB collection
- [x] Audit logging of access and modifications — `/admin/audit` endpoint, `audit_log` MongoDB collection

## Domain Model (DDD)
- **Bounded Context**: Identity & Access Management
- **Aggregates**:
  - `Tenant` (tenant_id, name, users[], quotas{}, settings{})
  - `UserProfile` (user_id, user_name, roles[], teams[], preferences{})
- **Entities**:
  - `Role` (role_id, name, permissions[])
  - `Permission` (resource_type, action, scope)
  - `Team` (team_id, name, members[], shared_resources[])
- **Value Objects**:
  - `UserIdentity` (username: string, source: proxy_header|api_key)
  - `AccessScope` (user|team|organization|admin)
  - `ResourceOwnership` (resource_id, owner_user_name, created_at)
- **Domain Events**:
  - `UserAuthenticated`, `AccessDenied`
  - `ResourceCreated` (with ownership), `ResourceShared`
  - `RoleAssigned`, `PermissionGranted`

## Implementation Details (v2, April 2026)

### RBACService (`services/rbac_service.py`)
- `Role` enum: ADMIN, MANAGER, EVALUATOR, VIEWER
- `ROLE_PERMISSIONS` matrix mapping roles to granular `resource:action` permissions (e.g., `evaluation:run`, `collection:create`)
- Permission checks at endpoint level

### MongoDB Collections
| Collection | Purpose |
|-----------|---------|
| `users` | User records with `user_name`, `role`, `email`, `status` (active/deactivated) |
| `teams` | Team records with `name`, `members[]`, `shared_resources[]` |
| `resource_quotas` | Per-user/team resource limits |
| `audit_log` | Chronological record of admin actions with timestamp, actor, action, target |

### API Endpoints (13)
| Method | Path | Description |
|--------|------|-------------|
| POST | `/admin/users` | Create user |
| GET | `/admin/users` | List users |
| GET | `/admin/users/{user_id}` | Get user details |
| PUT | `/admin/users/{user_id}/role` | Update user role |
| PUT | `/admin/users/{user_id}/deactivate` | Deactivate user |
| GET | `/admin/users/{user_id}/permissions` | Get user permissions |
| POST | `/admin/teams` | Create team |
| GET | `/admin/teams` | List teams |
| GET | `/admin/teams/{team_name}` | Get team details |
| POST | `/admin/teams/{team_name}/members` | Add team member |
| DELETE | `/admin/teams/{team_name}/members/{user_id}` | Remove team member |
| POST | `/admin/teams/{team_name}/share` | Share resources with team |
| POST | `/admin/quotas` | Set resource quotas |
| GET | `/admin/quotas/{entity_id}` | Get quota info |
| GET | `/admin/audit` | Query audit log |

### Frontend
- Admin Panel at `/admin` (`frontend/src/Components/Admin/AdminPanel.jsx`)
- Redux slice: `frontend/src/Redux/Slice/AdminSlice.js`

## Consequences
**Benefits:**
- Proxy-based authentication integrates seamlessly with enterprise SSO infrastructure
- Per-user data isolation is simple, effective, and requires no complex authorization logic
- User identity propagation to Databricks ensures job-level data isolation
- Default user fallback enables development/testing without proxy infrastructure

**Tradeoffs:**
- No authentication at the application level (entirely dependent on proxy/gateway)
- `x-forwarded-preferred-username` header can be spoofed if accessed directly (bypassing proxy)
- ~~No role-based access control~~ — Now implemented with 4 roles and permission matrix
- ~~No admin interface~~ — AdminPanel.jsx provides full user/team/quota management
- Default user ID (1) is a security concern in production - allows unauthenticated access
- ~~No resource quotas~~ — Now configurable via `/admin/quotas` endpoints
- ~~No audit trail~~ — Now implemented via `audit_log` collection and `/admin/audit` endpoint

## Technical Details
- **Identity Extraction**: `request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID` pattern used in every endpoint
- **DEFAULT_USER_ID**: Hardcoded as `1` in `app.py`
- **Query Pattern**: Every MongoDB query includes `{"user_name": user_id}` filter
- **Write Pattern**: Every insert includes `user_name` field in the document
- **Update Pattern**: Update queries include `{"user_name": user_id}` in the filter criteria
- **Job Propagation**: `params['user_name'] = user_id` added to Databricks notebook_params
- **No Session Management**: Stateless per-request authentication via header
- **CORS**: Open CORS policy (`allow_origins=["*"]`) - acceptable behind enterprise proxy, risky for direct access

## Delivery — 2026-04-30 (API key management)

**What shipped (iter 73):**
- `services/api_key_service.py` — `ApiKeyService` with pure helpers `default_generate_api_key`, `default_hash_api_key`, `default_summarize_keys` plus six service methods: `create_key`, `list_keys`, `get_key`, `revoke_key`, `rotate_key`, `summarize`.
- Status constants exported: `STATUS_ACTIVE`, `STATUS_REVOKED`, `DEFAULT_KEY_PREFIX = "seal"`, `DEFAULT_KEY_BYTES = 32` (≥256 bits entropy).
- Six REST endpoints under `/tenant/api-keys/*` (`/create`, `/list`, `/get`, `/revoke`, `/rotate`, `/summary`) — `ValueError → HTTP 400`, `/get` returns `404` when key unknown.
- New persisted collection `tenant_api_keys` — one document per key, UUID4 `api_key_id`, ISO-Z `created_at` / `revoked_at`, SHA-256 `hashed_key`, prefix hint (`seal_xxxxxxxx`), optional `note` + `created_by` / `revoked_by` trimmed/nulled.
- 78 unit tests (`tests/test_api_key_service.py`) covering constants, pure helpers (including entropy uniqueness, hash determinism, prefix validation, nbytes bounds), service methods (create + duplicate-active-name block, list + status/tenant filtering + limit clamping, get + missing, revoke idempotency, rotate + prefix carry-over + name preservation, summarize aggregation, full lifecycle) — 0.12 s suite, all pass under `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`.

**Design rationale:**
- **Management-only, not enforcement** — ADR-013 is explicit that runtime auth remains proxy-header-based; this service mints/rotates/revokes keys for downstream tooling (CI gates, external integrators) and audit-trail purposes. The collection shape leaves room to bolt on a verify path later without data migration.
- **Plaintext surfaced exactly once** — `create_key` and `rotate_key` return the full token in their response and never again. The DB stores only the SHA-256 hash and a `prefix` hint (e.g. `seal_AbcDefGh`) for UI display so accidental key-sharing via screenshots or DB dumps can't leak secrets.
- **`secrets.token_urlsafe(32)` for CSPRNG** — stdlib cryptographic RNG, 43-char URL-safe alphabet, ≥256 bits entropy. Avoids `uuid4` (not cryptographic-strength guaranteed) and third-party dependencies.
- **SHA-256 for at-rest hashing** — not a password, so no need for bcrypt/argon2's slow verification. Collision resistance is the required property; SHA-256 suffices and is stdlib. `hashlib.sha256(plain.encode()).hexdigest()` is stored verbatim — no salt because plaintext entropy is already ≥256 bits.
- **Prefix validation restricts to alphanumeric + underscore** — prevents shell/log escaping issues if the prefix ever leaks into error messages or CLI output. Default `seal` prefix is the product name; callers can pass `ci`, `prod`, etc.
- **`nbytes` bounded 16..64** — below 16 bytes (128 bits) is below CSPRNG comfort zone; above 64 is pointless. Defaults at 32 (256 bits) match AWS/GCP/Anthropic-style tokens.
- **`status` closed taxonomy** (`active|revoked`) validated at service boundary — no limbo states. Rotation creates a new active record and revokes the old; there is no "expired" or "disabled" because the ADR doesn't need them yet.
- **`revoke_key` idempotent** — returns `skipped_reason=not_found` or `already_revoked` instead of raising. Matches iter 70's schedule-rate-limit delete semantics so cleanup pipelines (e.g. GitHub Actions cron that sweeps old keys) can re-run safely.
- **`rotate_key` = revoke + create atomic-ish pair** — preserves caller-visible `name` (`ci-runner` stays `ci-runner` through rotation so configs don't need updating). Implementation carries over the `prefix` segment and `note` unless explicitly overridden. The duplicate-active-name check in `create_key` passes because we revoke *before* minting — race window is microseconds in-process.
- **`list_keys` projection strips `hashed_key`** — hashed secret never leaves the service layer even on list; UI only sees the `prefix` hint. Extra defense against UI devs accidentally exposing it.
- **Active-name uniqueness enforced at `create_key`** — blocks two concurrent `seal_ci-runner` keys for the same tenant, which would confuse the audit trail. Different tenants can re-use names freely.
- **`list_keys` sorts desc by `created_at`, clamps limit 1..500** — bounded memory, recent work first; matches iters 70-72 list conventions.
- **`summarize` aggregates per-tenant + per-status** — feeds a dashboard tile ("10 active / 3 revoked across 4 tenants"). Stdlib-only, no Mongo aggregation — callable over the already-filtered list so it respects tenant/since filters.
- **Stdlib-only (secrets, hashlib, datetime, uuid, typing)** — module imports safely without `databricks_langchain` / pandas / NumPy, matching the pattern from iters 62-72.

