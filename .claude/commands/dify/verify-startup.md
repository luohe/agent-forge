# /dify:verify-startup

Recommend the smallest useful validation plan for current changes.

## Usage

```text
/dify:verify-startup [scope]
```

## Process

1. Inspect changed files or provided scope.
2. Use `dify-test-strategy`, `dify-backend-commands`, and `dify-frontend-commands`.
3. Group validation by backend, frontend, E2E, docker, docs, Agent runtime, security.
4. Mark commands as local-friendly, CI-only, or manual.
5. Do not start long-running services unless explicitly requested.

## Output

- Changed risk areas.
- Recommended local commands.
- CI-only checks.
- Manual verification checklist.
- Validation gaps.
