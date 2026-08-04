---
name: dify-diagnosing-bugs
description: Use for unclear bugs, regressions, flaky behavior, performance issues, or frontend/backend contract failures. Follows reproduce → minimise → hypothesise → instrument → fix → regression-test.
---

# Dify Diagnosing Bugs

Use this skill when the cause is not already known.

## Process

1. Reproduce or define the observable failure.
2. Minimise to the smallest input, route, component, task, or test.
3. Form hypotheses tied to evidence.
4. Instrument temporarily if needed, keeping logs reversible and non-sensitive.
5. Fix the root cause, not just the symptom.
6. Add or update regression coverage.
7. Run the smallest relevant validation.

## Dify-specific checks

- API contract drift: compare backend route, generated client, frontend call, docs/action.
- Tenant issues: verify owner chain and `tenant_id` propagation.
- Agent runtime issues: verify session ownership, cwd/env, permission and streaming events.
- Workflow removal issues: distinguish true legacy workflow residue from shared RAG/file/plugin infrastructure.

## Output

- Reproduction path.
- Minimal failing case.
- Hypotheses considered.
- Evidence for chosen root cause.
- Fix summary.
- Regression test or validation gap.
