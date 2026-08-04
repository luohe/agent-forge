# /dify:to-spec

Turn the current conversation, plan, or selected initiative into a Dify/AgentForge spec.

## Usage

```text
/dify:to-spec <topic>
```

## Process

1. Use `dify-grill-with-docs` if the topic is ambiguous.
2. Summarize goal, background, scope and non-goals.
3. Capture current code facts separately from docs/action historical references.
4. Define acceptance criteria and validation plan.
5. Identify risks, dependencies and open questions.
6. Suggest where to save the spec; do not write unless the user confirms.

## Output

- Title.
- Background.
- Goals and non-goals.
- Current state.
- Proposed behavior.
- Affected areas.
- Acceptance criteria.
- Validation plan.
- Open questions.
- Follow-up tickets.
