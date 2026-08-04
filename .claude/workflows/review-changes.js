export const meta = {
  name: 'dify-review-changes',
  description:
    'Review current Dify changes across backend, frontend, e2e, docs, architecture, and runtime security.',
  phases: [
    { title: 'Review', detail: 'Run path-focused review agents' },
    { title: 'Synthesize', detail: 'Deduplicate findings and recommend validation' },
  ],
}

const focus = typeof args === 'string' ? args : args?.focus || 'current git diff'

const FINDINGS_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    area: { type: 'string' },
    summary: { type: 'string' },
    findings: {
      type: 'array',
      items: {
        type: 'object',
        additionalProperties: false,
        properties: {
          severity: { type: 'string', enum: ['P0', 'P1', 'P2', 'P3'] },
          title: { type: 'string' },
          evidence: { type: 'string' },
          recommendation: { type: 'string' },
        },
        required: ['severity', 'title', 'evidence', 'recommendation'],
      },
    },
    validation: { type: 'array', items: { type: 'string' } },
  },
  required: ['area', 'summary', 'findings', 'validation'],
}

phase('Review')
const reviews = await parallel([
  () =>
    agent(
      `Review backend-relevant changes for ${focus}. Use backend boundary, tenant, task, model and API rules.`,
      {
        label: 'backend',
        phase: 'Review',
        schema: FINDINGS_SCHEMA,
        agentType: 'backend-boundary-reviewer',
      },
    ),
  () =>
    agent(
      `Review frontend-relevant changes for ${focus}. Use generated client, i18n, component, state, and Agent UI rules.`,
      {
        label: 'frontend',
        phase: 'Review',
        schema: FINDINGS_SCHEMA,
        agentType: 'frontend-contract-reviewer',
      },
    ),
  () =>
    agent(`Review e2e/user-path impact for ${focus}.`, {
      label: 'e2e',
      phase: 'Review',
      schema: FINDINGS_SCHEMA,
      agentType: 'e2e-reviewer',
    }),
  () =>
    agent(
      `Audit architecture drift for ${focus}, especially Dify to AgentForge migration direction.`,
      {
        label: 'architecture',
        phase: 'Review',
        schema: FINDINGS_SCHEMA,
        agentType: 'architecture-drift-auditor',
      },
    ),
  () =>
    agent(`Review runtime/security impact for ${focus}, if any. If none, say no relevant scope.`, {
      label: 'security',
      phase: 'Review',
      schema: FINDINGS_SCHEMA,
      agentType: 'agent-runtime-security-reviewer',
    }),
])

phase('Synthesize')
const synth = await agent(
  `Synthesize these review results. Deduplicate findings, separate confirmed findings from plausible gaps, and recommend minimal validation. Results: ${JSON.stringify(reviews.filter(Boolean))}`,
  {
    label: 'synthesis',
    phase: 'Synthesize',
  },
)

return { focus, reviews: reviews.filter(Boolean), synthesis: synth }
