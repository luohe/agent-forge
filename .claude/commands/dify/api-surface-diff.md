# /dify:api-surface-diff

Compare backend API routes, frontend calls, generated clients, handwritten REST helpers, E2E usage, and docs/action API documents.

## Usage

```text
/dify:api-surface-diff [target]
```

`target` may be an API path, resource name, page, feature, or omitted for current diff scope.

## Process

1. Use the `api-surface-diff` agent.
2. Inspect backend routes/controllers/resources under `api/`.
3. Inspect frontend generated client use and handwritten API helpers.
4. Inspect E2E API usage and docs/action API references.
5. Report route/call/doc mismatches and contract drift.

## Output

- Backend routes found.
- Frontend calls found.
- Docs/action entries found.
- E2E references found.
- Diff findings by severity.
- Recommended fixes.
- Recommended validation commands.

Treat docs/action as historical evidence, not source of truth.
