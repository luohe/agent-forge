---
name: dify-grill-with-docs
description: Use before medium or large Dify/AgentForge changes when requirements, boundaries, terminology, success criteria, or documentation targets are unclear. Inspired by Matt Pocock's grilling/shared-language workflow, adapted for this repo.
---

# Dify Grill With Docs

Use this skill to align with the user before implementation.

## When to use

- The request affects multiple modules or teams.
- The user asks for a plan, migration, deletion, Agent SDK integration, or architecture change.
- Requirements are ambiguous or terms may mean different things in Dify vs AgentForge.
- A spec, ticket breakdown, or decision log may be needed.

Do not use for simple typo fixes, direct one-file changes, or pure reading tasks.

## Process

1. Restate the goal in Dify/AgentForge terms.
2. Identify unknowns across:
   - scope and non-goals
   - affected users and tenants
   - API/front-end/runtime boundaries
   - data and migration impact
   - security and permissions
   - validation expectations
   - documentation targets
3. Ask only decision-changing questions.
4. Build a shared glossary when terms are overloaded, especially `app`, `agent`, `workflow`, `tool`, `runtime`, `session`, `tenant`.
5. Convert answers into one of:
   - implementation plan
   - spec
   - tickets
   - decision log
   - BMAD-style handoff manifest

## Output

- Clarified goal.
- Confirmed scope and non-goals.
- Open questions.
- Shared terminology.
- Suggested next command or workflow.

Do not write long-term docs unless the user asks or the command explicitly produces a spec/decision log.
