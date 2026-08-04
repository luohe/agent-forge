# /dify:docs-action-scan

Classify and validate docs/action or Claude infrastructure planning documents.

## Usage

```text
/dify:docs-action-scan <path-or-topic>
```

## Process

1. Use `docs-action-curator`.
2. Classify documents as plan, summary, target shape, API index, migration log, usage guide, reference, or historical-only.
3. Mark validity against current code.
4. Extract decisions, risks, open questions and follow-ups.
5. Recommend whether to produce a spec, ticket list, decision log, or handoff manifest.

## Output

- Documents scanned.
- Classification and validity.
- Key decisions.
- Code verification points.
- Mismatches.
- Recommended next actions.

Do not rewrite docs unless explicitly asked.
