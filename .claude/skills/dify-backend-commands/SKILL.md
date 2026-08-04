---
name: dify-backend-commands
description: Use when selecting or explaining backend commands for api/ changes. Captures Dify repo command conventions and local/CI boundaries.
---

# Dify Backend Commands

## Core rules

- Run backend checks from repository root.
- Direct Python commands must use `uv run --project api <command>`.
- Docker-backed backend integration suites are normally CI-owned and not expected locally.
- Do not start long-running services as routine agent work.

## Standard commands

- Format and lint: `make lint`
- Type check: `make type-check`
- Unit tests: `make test`
- Targeted tests: `make test TARGET_TESTS=./api/tests/<path>`

## Command selection

- Small service/function change: targeted test if available.
- Schema/model/controller change: targeted test + type/schema checks where relevant.
- Task/worker change: targeted test and idempotency review; do not start worker unless explicitly requested.
- Docker/integration dependency: document CI-only gap if local runtime is not available.

## Output

When recommending commands, include why each command is needed and whether it is local-friendly or CI-owned.
