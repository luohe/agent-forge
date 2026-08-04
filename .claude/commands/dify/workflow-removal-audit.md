# /dify:workflow-removal-audit

Audit legacy Dify workflow removal residue and accidental deletion boundaries.

## Usage

```text
/dify:workflow-removal-audit [scope]
```

## Process

1. Use `deletion-impact-scanner`, `stub-debt-auditor`, `api-surface-diff`, and `architecture-drift-auditor` as needed.
2. Search for old workflow engine, editor, route, task, queue, env, docker, test and docs residue.
3. Distinguish true legacy workflow code from shared infrastructure.
4. Classify findings as remove, stub, replace, preserve, or investigate.
5. Recommend validation and follow-up tickets.

## Preserve by default unless evidence says otherwise

- RAG / dataset / knowledge infrastructure.
- File upload, parsing, storage and signing.
- Plugin tools and MCP tools.
- Tenant/RBAC/auth/account/workspace/app foundations.
- PostgreSQL, Redis, Celery and Docker shared infrastructure.

## Output

- Residue summary.
- Findings by area.
- Preserve list.
- Cleanup candidates.
- Stub/compatibility debt.
- API/front-end mismatches.
- Recommended validation.
