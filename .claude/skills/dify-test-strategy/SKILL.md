---
name: dify-test-strategy
description: Use after implementation, deletion, API migration, or runtime changes to choose the smallest effective backend/frontend/e2e/manual validation plan.
---

# Dify Test Strategy

## Goal

Choose validation that is small enough to run but strong enough to catch the likely failure mode.

## Decision tree

1. Backend-only behavior: targeted backend test first, then lint/type if broad.
2. Frontend-only behavior: typecheck and targeted component/hook test if available.
3. API contract change: backend targeted test + generated client/frontend call check + `/dify:api-surface-diff`.
4. Deletion: impact scan first, then targeted import/type/test checks.
5. Agent SDK runtime/security: plan review + runtime security review + targeted API/frontend/session tests.
6. E2E user-path change: scoped Cucumber/Playwright scenario or manual verification checklist.
7. CI-only gap: state explicitly; do not pretend it was validated locally.

## Output

- Changed risk area.
- Recommended local commands.
- CI-only checks.
- Manual verification checklist.
- Validation gaps.
