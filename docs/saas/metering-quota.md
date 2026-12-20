# Workstream 3: metering-quota

Branch `saas/metering-quota`. Per-tenant usage metering and plan quotas, extending the existing per-visitor daily quota (`visitor_quota.py`, which is unchanged and still runs first).

## Done
- `studio/server/metering.py` (new): counters for `tokens`, `images`, `video_seconds` per tenant, per UTC day and UTC month. Redis when configured (shared with the media worker), otherwise process memory.
- Limits live in `studio/config/platform.yaml` -> `metering` (plans free/pro/team, `default_plan`, `video_seconds_per_shot`). `0` = unlimited. Off by default; enable with `metering.enabled: true` or `STUDIO_METERING_ENABLED=1` (env wins).
- Blocking: `assert_github_star_or_raise` (the single gate already called by image/video/LLM/TTS paths) now calls `metering.enforce(kind or "text")`.
  - image/video: charged atomically on admission (1 image; `video_seconds_per_shot` seconds), rolled back if any period is over its cap.
  - text/TTS: blocked only when the tokens cap is already reached; real tokens are added afterwards by a hook in `usage_store.record_usage` (successful text events).
  - Over limit raises `MeteringError` (subclass of `GitHubStarError`, code `quota_exceeded`) -> existing handler returns HTTP 403 with a localized message.
- API: `GET /api/settings/quota` -> `{enabled, tenant, plan, plans, periods:{day|month:{metric:{used,limit,remaining}}}}`.
- UI: `QuotaPanel.jsx` (new) shown at the top of the Usage page (`UsageSettings`).
- Strings: server messages in `ui_messages.py` (zh/en); UI keys `quota_*` in `locales/zh.json`, `en.json`.

## Not done / notes
- **Vietnamese**: this worktree has no `vi` locale (`SUPPORTED = ["zh","en"]`, no `vi.json`). The `vi` strings for UI are staged in `studio/config/locales/metering.vi.json` (merge into `vi.json` when it lands); plan labels in `platform.yaml` already carry `vi`. Server messages in `ui_messages.py` have no `vi` yet.
- **Durability**: without Redis, counters reset on restart and are per-process. A persistent ledger (PG) is a follow-up; billing's credit ledger may supersede this.
- Video seconds are an estimate per shot (config), not the real clip duration; failed generations are not refunded. Pass `video_seconds=` to `enforce` when the real duration is known.
- Token overshoot: one request can exceed the cap by its own size (blocked from the next call).
- The Usage log/charts (`usage_store`) are still global, not filtered by tenant.
- `/api/settings/usage` and the new quota endpoint show the current visitor's tenant only; no admin cross-tenant view (workstream 5).

## Dependencies
- **auth-tenancy** (`saas/auth-tenancy`, unmerged): thin seam only. `metering.current_tenant()` reads `tenantId`/`orgId`/`workspaceId` from the auth user (falls back to user id / client IP), or call `metering.set_tenant_resolver(fn)`. Adjust to the real tenant field once that branch merges.
- **billing**: plan assignment via `user["planId"]` or `metering.set_plan_resolver(fn(tenant)->plan_id)`. Plan ids must match `metering.plans` in `platform.yaml`; billing's plan definitions should be merged with / reuse this section (avoid two plan tables).
- **job-reliability**: media worker jobs run outside the request context; the tenant must be propagated into the worker (contextvar set from job payload) so `enforce` sees the right tenant.

## Testing
`python -m pytest tests/studio/test_metering.py tests/studio/test_visitor_quota.py -q` (needs `pytest`, `pyyaml`). Covers disabled no-op, rollback, daily vs monthly, video seconds, token recording, tenant isolation, plan/tenant resolvers, summary, gate hook, usage_store hook. The frontend was not built here (no `node_modules`).
