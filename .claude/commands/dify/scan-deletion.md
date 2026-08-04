# /dify:scan-deletion

Scan deletion impact before removing Dify modules, files, routes, tasks, models, frontend surfaces, Docker/env config, or legacy workflow/agent runtime code.

## Usage

```text
/dify:scan-deletion <target>
```

`<target>` may be a path, directory, symbol, API path, task name, env key, or business concept.

## Process

1. Normalize the target and clarify if ambiguous.
2. Use the `deletion-impact-scanner` agent.
3. Scan backend, frontend, e2e, docker/env, tests, docs/action and DB/migration references.
4. Classify candidates as `delete`, `stub`, `replace`, `preserve`, or `investigate`.
5. Output suggested deletion order and validation commands.

## Output

- Target and scope.
- Risk level.
- References by area.
- Runtime reachability.
- Decision matrix.
- Preserve / do-not-delete list.
- Safe delete candidates.
- Replacement / stub candidates.
- Manual confirmations required.

Do not delete files as part of this command unless the user explicitly approves a follow-up implementation step.
