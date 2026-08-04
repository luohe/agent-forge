export const meta = {
  name: 'dify-agent-sdk-migration',
  description:
    'Plan migration from legacy Dify execution to Claude Agent SDK with architecture, security, API, frontend, and handoff outputs.',
  phases: [
    { title: 'Plan', detail: 'Map legacy execution and target SDK architecture' },
    { title: 'Review', detail: 'Review security, backend, frontend, API, and architecture risks' },
    {
      title: 'Handoff',
      detail: 'Create implementation phases, validation gates, and open decisions',
    },
  ],
}

const entry = typeof args === 'string' ? args : args?.entry
if (!entry) {
  throw new Error('agent-sdk-migration requires an entry string, e.g. { entry: "chat execution" }.')
}

const PLAN_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    currentFlow: { type: 'string' },
    targetArchitecture: { type: 'string' },
    phases: { type: 'array', items: { type: 'string' } },
    openQuestions: { type: 'array', items: { type: 'string' } },
    validation: { type: 'array', items: { type: 'string' } },
  },
  required: ['currentFlow', 'targetArchitecture', 'phases', 'openQuestions', 'validation'],
}

const REVIEW_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    area: { type: 'string' },
    risks: { type: 'array', items: { type: 'string' } },
    recommendations: { type: 'array', items: { type: 'string' } },
    blockers: { type: 'array', items: { type: 'string' } },
  },
  required: ['area', 'risks', 'recommendations', 'blockers'],
}

phase('Plan')
const plan = await agent(
  `Plan migration for legacy Dify entry "${entry}" to Claude Agent SDK. For SDK API details, first use .claude/source/claude-agent-sdk/python-sdk-index.md and python-sdk-cheatsheet.md; only read relevant excerpts from docs/action/API文档/python.md when exact signatures or behavior matter. Include legacy execution map, preserve/replace/delete matrix, session/cwd/env/permission/streaming design, phases, validation, and open questions.`,
  {
    label: 'sdk-plan',
    phase: 'Plan',
    schema: PLAN_SCHEMA,
    agentType: 'agent-sdk-integration-planner',
  },
)

phase('Review')
const reviews = await parallel([
  () =>
    agent(`Security review this Agent SDK migration plan for "${entry}": ${JSON.stringify(plan)}`, {
      label: 'security',
      phase: 'Review',
      schema: REVIEW_SCHEMA,
      agentType: 'agent-runtime-security-reviewer',
    }),
  () =>
    agent(
      `Backend boundary review this Agent SDK migration plan for "${entry}": ${JSON.stringify(plan)}`,
      {
        label: 'backend',
        phase: 'Review',
        schema: REVIEW_SCHEMA,
        agentType: 'backend-boundary-reviewer',
      },
    ),
  () =>
    agent(
      `Frontend contract review this Agent SDK migration plan for "${entry}": ${JSON.stringify(plan)}`,
      {
        label: 'frontend',
        phase: 'Review',
        schema: REVIEW_SCHEMA,
        agentType: 'frontend-contract-reviewer',
      },
    ),
  () =>
    agent(
      `API surface review this Agent SDK migration plan for "${entry}": ${JSON.stringify(plan)}`,
      { label: 'api', phase: 'Review', schema: REVIEW_SCHEMA, agentType: 'api-surface-diff' },
    ),
  () =>
    agent(
      `Architecture drift review this Agent SDK migration plan for "${entry}": ${JSON.stringify(plan)}`,
      {
        label: 'architecture',
        phase: 'Review',
        schema: REVIEW_SCHEMA,
        agentType: 'architecture-drift-auditor',
      },
    ),
])

phase('Handoff')
const handoff = await agent(
  `Create a final implementation handoff for Agent SDK migration entry "${entry}". Include phases, stories, disjoint file scopes where possible, dependency waves, validation gates, blockers, and rollback plan. Plan: ${JSON.stringify(plan)} Reviews: ${JSON.stringify(reviews.filter(Boolean))}`,
  {
    label: 'handoff',
    phase: 'Handoff',
  },
)

return { entry, plan, reviews: reviews.filter(Boolean), handoff }
