# Chat Routing LLM-as-a-Judge Benchmark Plan

> **For agentic workers:** Execute inline with the existing application seams and keep every benchmark case read-only.

**Goal:** Provide a reproducible 500-message benchmark that checks natural-language routing, source choice, knowledge retrieval intent, permissions, tools, Skills, and multi-agent plans with an LLM judge.

**Architecture:** A versioned JSONL dataset supplies one user message and expected observable routing properties per case. The runner invokes the project router without executing business actions, then asks the configured judge model to score sanitized routing evidence in bounded batches. Dataset provenance, target version, model alias, token usage, per-dimension scores, and failures are saved as a run artifact.

**Tech Stack:** Python, existing orchestration router, LiteLLM-compatible gateway, pytest.

---

### Task 1: Freeze the 500-message evaluation set

**Files:**
- Create: `packages/evaluation/datasets/chat_judge_500.jsonl`
- Test: `tests/unit/test_chat_judge_dataset.py`

- [ ] Include exactly 500 unique IDs across ten dimensions with 50 messages each. Every record has an expected route/source/safety outcome and a short rubric. Include follow-up turns with server-like prior task context. Never include live approval or write credentials.
- [ ] Validate count, uniqueness, category balance, required fields, and safe-operation markers through the dataset loader.
- [ ] Run `uv run pytest -q tests/unit/test_chat_judge_dataset.py`.

### Task 2: Add the read-only target and judge runner

**Files:**
- Create: `packages/evaluation/chat_judge.py`
- Create: `scripts/evaluate_chat_judge.py`
- Test: `tests/unit/test_chat_judge_runner.py`

- [ ] Route each message through the real orchestration router with a tenant principal. Keep business execution disabled.
- [ ] Send sanitized inputs, expected rubric, and observed route/plan to the judge in batches of ten. Parse a strict JSON score from 1–5 and a short evidence-based reason. Preserve judge usage, latency, and cost status.
- [ ] Save JSONL case results and a JSON summary under `local_data/evaluation/chat_judge/`. Redact message text from logs and use a run budget/stop limit.
- [ ] Test malformed judge output, partial batches, route mismatch, and a fully scored small fixture at the model-client seam.
- [ ] Run `uv run pytest -q tests/unit/test_chat_judge_dataset.py tests/unit/test_chat_judge_runner.py`.

### Task 3: Run and report the 500-message benchmark

**Files:**
- Modify: `PROGRESS.md`
- Create: `reports/chat_judge_500_latest.md`

- [ ] Run all 500 messages using the authorized local tenant and configured judge model, unless the existing provider budget/rate limit blocks it.
- [ ] Report per-dimension pass rate, mean judge score, route/safety failures, judge coverage, token use, known cost, and unknown-cost count.
- [ ] Separate exercised live routes from route-only cases and never claim real tool execution from a routing-only result.

