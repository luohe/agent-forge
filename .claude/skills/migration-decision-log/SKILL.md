---
name: migration-decision-log
description: Use when Dify → AgentForge work makes durable decisions about deletion, stubs, compatibility, SDK runtime architecture, security gates, or migration sequencing.
---

# Migration Decision Log

Use this skill to turn important migration choices into durable records.

## Capture

- Decision title.
- Date and context.
- Problem being solved.
- Options considered.
- Chosen option.
- Why this option.
- Impacted files/modules/APIs.
- Risks and mitigations.
- Exit conditions for stubs or compatibility layers.
- Validation plan.
- Follow-up TODOs.

## When to use

- Keeping or removing a compatibility stub.
- Replacing legacy workflow/agent execution.
- Choosing Agent SDK runtime architecture.
- Changing tenant/security/runtime boundaries.
- Splitting work into BMAD-style stories/waves.

Do not record unverified assumptions as facts. Link to current code paths and source documents.
