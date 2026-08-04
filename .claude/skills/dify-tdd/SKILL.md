---
name: dify-tdd
description: Use when implementing testable Dify backend/frontend behavior or bug fixes with a clear seam. Encourages red-green-refactor while respecting repo-specific test limits.
---

# Dify TDD

Use this skill to create fast feedback loops for implementation work.

## When to use

- The behavior can be tested at a service, function, hook, component, or API-contract seam.
- A bug has a reproducible case.
- A feature slice has clear acceptance criteria.

Do not force TDD when tests are CI-only, require heavy integration environments, or the task is pure documentation/config review.

## Process

1. Find the smallest meaningful seam.
2. Write or identify a failing test or type-level check.
3. Run the smallest validation command.
4. Implement the minimum code to pass.
5. Refactor while keeping the test green.
6. Add regression coverage for the observed failure.
7. Report commands run and remaining validation gaps.

## Repo-specific guidance

- Backend commands run from repo root; direct Python uses `uv run --project api <command>`.
- Backend integration tests are CI-owned and not expected locally by default.
- Frontend test policy lives in `web/docs/test.md`.
- E2E is for user paths, not every detail.

## Output

- Chosen test seam.
- Failing test or equivalent feedback signal.
- Implementation summary.
- Validation commands and results.
- Refactor notes.
