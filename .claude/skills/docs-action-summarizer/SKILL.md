---
name: docs-action-summarizer
description: Use when reading, summarizing, validating, or reorganizing docs/action documents. Distinguishes plan, summary, target-shape, API index, and historical notes.
---

# Docs Action Summarizer

## Rules

- Treat `docs/action` as historical and planning evidence, not source of truth.
- Classify each document: plan, summary, target shape, API index, migration log, usage guide, reference.
- Mark validity: current, partially outdated, outdated, historical-only, unknown.
- Verify code paths, API paths, and module names against current filesystem before using them as facts.

## Output

- Documents scanned.
- Classification.
- Key decisions and open questions.
- Current-code verification points.
- Mismatches between docs and code.
- Suggested next actions.
