# Handoff Manifest Template

This template is for BMAD-style planning-only handoffs. It splits a large Dify → AgentForge initiative into stories that can be implemented by agents or humans with minimal semantic and file conflicts.

## Initiative

- Name:
- Date:
- Owner:
- Status: draft / ready-for-dev / in-progress / complete

## Goal

Describe the outcome in one paragraph.

## Non-goals

-

## Current state

- Code facts verified:
- docs/action references:
- Open uncertainties:

## Target architecture

- Backend:
- Frontend:
- Runtime:
- Data model:
- Security:
- Testing:

## Decisions

| Decision | Chosen option | Reason | Alternatives | Risks |
| -------- | ------------- | ------ | ------------ | ----- |
|          |               |        |              |       |

## Stories

### Story <n>: <title>

- Goal:
- Scope:
- Non-goals:
- Files likely touched:
- Disjoint file ownership:
- Dependencies:
- Acceptance criteria:
- Validation commands:
- Manual verification:
- Risks:
- Rollback:

## Dependency waves

### Wave 0: preparation

- Stories:
- Gate:

### Wave 1: foundation

- Stories:
- Gate:

### Wave 2: integration

- Stories:
- Gate:

### Wave 3: cleanup

- Stories:
- Gate:

## Validation gates

- Local:
- CI-only:
- Manual:
- Security:
- Migration/deletion:

## Handoff checklist

- [ ] Stories have clear file scopes.
- [ ] Dependencies are explicit.
- [ ] Security gates are explicit.
- [ ] Validation commands are listed.
- [ ] Open questions are not hidden.
- [ ] No story requires two agents to edit the same file concurrently unless sequenced.
