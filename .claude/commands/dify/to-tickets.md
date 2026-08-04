# /dify:to-tickets

Break a plan, spec, or conversation into small implementation tickets with dependencies.

## Usage

```text
/dify:to-tickets <spec-or-plan>
```

## Process

1. Identify vertical slices and blocking edges.
2. Keep tickets small enough for one focused implementation session.
3. Prefer disjoint file scopes when possible.
4. Mark dependencies and validation gates.
5. For large initiatives, group tickets into BMAD-style dependency waves.
6. Do not create external tracker issues unless explicitly asked.

## Output

For each ticket:

- Title.
- Goal.
- Scope.
- Files likely touched.
- Dependencies.
- Acceptance criteria.
- Validation.
- Risks.

Also output dependency waves when useful.
