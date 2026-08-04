# /dify:audit-stubs

Audit stub, no-op, TODO, NotImplementedError and temporary compatibility debt left by Dify → AgentForge migration.

## Usage

```text
/dify:audit-stubs [scope]
```

`scope` is optional and may be `api/`, `web/`, `e2e/`, a directory, or a feature keyword.

## Process

1. Use the `stub-debt-auditor` agent.
2. Search for stub/no-op/TODO/NotImplemented and migration compatibility markers.
3. Trace callers and runtime reachability.
4. Rank items as `P0` / `P1` / `P2` / `P3`.
5. Recommend remove, replace, keep with exit condition, or investigate.

## Output

- Summary.
- Highest-risk items first.
- Full candidate table.
- Cleanup plan.
- Recommended validation commands.
- Manual checks and gaps.

Default to read-only. Do not modify files unless the user explicitly asks to fix selected items.
