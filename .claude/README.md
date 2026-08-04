# Dify Claude Infrastructure

This directory contains repo-local Claude Code infrastructure for the Dify → AgentForge migration.

## Directory roles

- `rules/`: path-sensitive constraints for how code should be written.
- `skills/`: reusable methodology and operation guides. Existing entries may symlink to `.agents/skills/`.
- `agents/`: specialized read/review/planning subagents.
- `commands/`: user-facing slash command entry points.
- `workflows/`: dynamic multi-agent workflow scripts.
- `hooks/`: local safety and audit hook scripts.
- `source/claude-agent-sdk/`: lightweight indexes and cheatsheets for large Agent SDK docs.

## Current rollout

The first rollout focuses on low-risk foundations:

1. Align existing rule paths with this repository layout.
2. Add Dify / AgentForge specific rules.
3. Add core read-only agents for deletion, stubs, API surface, SDK planning, and runtime security.
4. Add Dify slash commands as stable user entry points.

Hooks, workflows, MCP, and additional skills are planned as later phases.

## Methodology coordination

This repo may reference Matt Pocock Skills for clarification, specs, tickets, TDD, diagnosis, codebase design, and review discipline. It may reference BMAD for large planning-only initiatives using Analysis → Planning → Solutioning → Implementation-handoff.

External methodologies are advisory. They must not override Dify-specific rules, tenant boundaries, deletion safety, or the AgentForge target architecture.

## MCP / LSP

Project MCP config lives in `.mcp.json` and currently includes Playwright and Context7. Use them only for authorized local/dev browser debugging and documentation lookup.

LSP setup is documented in `docs/action/claude基础设施建设/lsp-setup.md`; target coverage is TypeScript for `web/`, `cli/`, `packages/`, `e2e/` and Pyright for `api/`.

## Reference docs

See `docs/action/claude基础设施建设/README.md` for the full construction plan, usage guide, references, and acceptance checklist.
