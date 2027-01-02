# Conversation Cost Observability Plan

> **For agentic workers:** Execute inline and keep all usage records tenant-scoped and free of prompt text or credentials.

**Goal:** Show trusted model usage, known cost, and latency for each chat and model-backed stage in a dedicated admin menu page.

**Architecture:** Capture actual gateway usage and timing at model-call seams, compute cost only when a configured per-model price exists, and persist a minimal usage event alongside each chat turn. An IAM-protected API aggregates per-tenant summaries and conversation details. A dedicated Vue page renders daily totals, token/cost counters, latency, per-stage records, and unknown-price status.

**Tech Stack:** FastAPI, SQLAlchemy/Alembic, existing model policies, Vue 3, Element Plus, pytest.

---

### Task 1: Define safe usage records and persistence

**Files:**
- Create: `packages/governance/model_usage.py`
- Modify: `packages/database/models.py`
- Create: `migrations/versions/d07010000001_model_usage_events.py`
- Test: `tests/unit/test_model_usage.py`

- [ ] Record stage, model alias, input/output/total tokens, known micro-USD cost, cost basis, request/conversation IDs, elapsed/TTFT/TPOT, and timestamp. Store no prompt or answer text.
- [ ] Leave cost unknown when gateway usage or configured prices are unavailable. Do not convert a reservation estimate into actual spend.
- [ ] Add tenant/time and conversation indexes. Apply the migration in an isolated database test.

### Task 2: Capture model-backed chat stages

**Files:**
- Modify: `packages/governance/model_gateway.py`
- Modify: `packages/orchestration/intent.py`
- Modify: `apps/admin_api/routers/studio.py`
- Test: `tests/unit/test_model_usage.py`
- Test: `tests/integration/test_studio_model_usage.py`

- [ ] Capture intent, normal answer, title, and governed Skill/Agent calls with actual usage and measured timings.
- [ ] Attach a turn-local collector through the complete response lifecycle, then persist usage events with the resulting StudioRun ID in the same save transaction.
- [ ] Keep e2e first-content latency distinct from model TTFT and per-token decode time.
- [ ] Verify multiple turns aggregate under one conversation while remaining distinct by stage and request.

### Task 3: Add the protected API and dedicated menu page

**Files:**
- Create: `apps/admin_api/routers/cost_observability.py`
- Modify: `apps/admin_api/main.py`
- Modify: `packages/services/navigation_tree.py`
- Modify: `apps/admin_web/src/utils/navigationTree.ts`
- Modify: `apps/admin_web/src/router/index.ts`
- Modify: `apps/admin_web/src/api/catalog.ts`
- Create: `apps/admin_web/src/views/CostObservability.vue`
- Test: `tests/integration/test_cost_observability.py`
- Test: `apps/admin_web/src/utils/navigationTree.test.ts`

- [ ] Require `iam:manage` and scope every query to the caller's tenant.
- [ ] Return summary, daily trend, per-stage/model breakdown, recent conversations, and per-conversation details with actual-vs-unknown cost status.
- [ ] Add a distinct “成本观测” top-level menu entry while preserving tenant menu preferences and existing access rules.
- [ ] Test tenant isolation, permission denial, empty result, unknown price, and a known-cost stream record.
- [ ] Run focused Python tests, frontend tests, and Node 22 production build.

