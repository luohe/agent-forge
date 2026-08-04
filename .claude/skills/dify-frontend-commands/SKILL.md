---
name: dify-frontend-commands
description: Use when selecting or explaining frontend commands for web/, packages/dify-ui/, or e2e-related frontend changes.
---

# Dify Frontend Commands

## Core rules

- Follow nearest `AGENTS.md` for `web/`, `packages/dify-ui/`, and `e2e/`.
- Read `web/docs/test.md` only for frontend test work and `web/docs/lint.md` only for static checks.
- Do not start long-running dev servers unless explicitly requested.
- New backend calls should use generated `consoleQuery` / `consoleClient` from `@/service/client`.

## Validation selection

- Type or API call change: frontend typecheck and targeted tests if available.
- Component behavior change: component/hook test, or manual verification gap if no test seam.
- i18n change: verify all supported locale files are updated.
- Dify UI primitive change: check `packages/dify-ui/AGENTS.md` and package README.
- E2E path change: use `e2e-cucumber-playwright` and run only scoped E2E when appropriate.

## Output

Recommend the smallest useful command set and state if a validation is skipped or CI-only.
