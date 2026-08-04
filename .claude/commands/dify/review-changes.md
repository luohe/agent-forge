# /dify:review-changes

Review current changes across backend, frontend, E2E, docs, and runtime/security risk areas.

## Usage

```text
/dify:review-changes [focus]
```

`focus` is optional, for example `backend`, `frontend`, `api`, `security`, `agent-sdk`, `deletion`, or `docs`.

## Process

1. Inspect current git diff and changed files.
2. Route by path and focus:
   - `api/**` → backend review and tenant boundary checks.
   - `web/**`, `packages/**` → frontend contract review.
   - `e2e/**` → E2E review.
   - deletion-like changes → `deletion-impact-scanner` / `stub-debt-auditor` as needed.
   - API changes → `api-surface-diff` as needed.
   - Agent SDK/runtime/MCP/tool changes → `agent-runtime-security-reviewer`.
3. Review on two axes inspired by Matt Pocock's review discipline:
   - Standards: does the change follow repo rules, architecture and safety constraints?
   - Spec: does the change implement the requested behavior or originating plan?
4. Report only concrete findings tied to observable failure, violated contract, security boundary, data integrity risk, or actionable maintenance problem.
5. Recommend minimal validation commands.

## Output

- Changed areas.
- Confirmed findings ordered by severity.
- Plausible risks or verification gaps.
- Recommended fixes.
- Recommended validation.
- Manual review required.

If no issues are found, say so and state material verification gaps.
