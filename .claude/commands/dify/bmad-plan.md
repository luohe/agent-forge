# /dify:bmad-plan

Create a BMAD-style planning-only handoff for large Dify → AgentForge initiatives.

## Usage

```text
/dify:bmad-plan <initiative>
```

## Process

1. Analysis: scan current code, docs/action, constraints, risks and stakeholders.
2. Planning: define goals, non-goals, milestones, acceptance criteria.
3. Solutioning: propose one architecture, API/data/security style and naming model.
4. Implementation-handoff: split into stories with disjoint file scopes when possible.
5. Group stories into dependency waves.
6. Produce validation gates and open decisions.

## Output

- Initiative summary.
- Analysis findings.
- Target architecture.
- Decisions.
- Stories.
- Disjoint file scopes.
- Dependency waves.
- Validation gates.
- Handoff manifest.

This command plans and orchestrates only. It does not write application code.
