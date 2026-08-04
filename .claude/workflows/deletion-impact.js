export const meta = {
  name: 'dify-deletion-impact',
  description:
    'Analyze deletion impact for Dify modules and classify delete, stub, replace, preserve, or investigate.',
  phases: [
    { title: 'Scan', detail: 'Scan references, API surface, stubs, docs, and architecture risk' },
    { title: 'Synthesize', detail: 'Build deletion decision matrix and validation plan' },
  ],
}

const target = typeof args === 'string' ? args : args?.target
if (!target) {
  throw new Error('deletion-impact requires a target string, e.g. { target: "workflow" }.')
}

const RESULT_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    area: { type: 'string' },
    summary: { type: 'string' },
    findings: { type: 'array', items: { type: 'string' } },
    preserve: { type: 'array', items: { type: 'string' } },
    candidates: { type: 'array', items: { type: 'string' } },
    validation: { type: 'array', items: { type: 'string' } },
  },
  required: ['area', 'summary', 'findings', 'preserve', 'candidates', 'validation'],
}

phase('Scan')
const scans = await parallel([
  () =>
    agent(
      `Scan deletion impact for target "${target}". Classify references and runtime reachability.`,
      {
        label: 'impact',
        phase: 'Scan',
        schema: RESULT_SCHEMA,
        agentType: 'deletion-impact-scanner',
      },
    ),
  () =>
    agent(`Check API/frontend/docs surface impact if target "${target}" is deleted or replaced.`, {
      label: 'api-surface',
      phase: 'Scan',
      schema: RESULT_SCHEMA,
      agentType: 'api-surface-diff',
    }),
  () =>
    agent(`Audit stub/no-op/compatibility debt around target "${target}".`, {
      label: 'stubs',
      phase: 'Scan',
      schema: RESULT_SCHEMA,
      agentType: 'stub-debt-auditor',
    }),
  () =>
    agent(`Audit architecture drift and preserve boundaries for deleting target "${target}".`, {
      label: 'architecture',
      phase: 'Scan',
      schema: RESULT_SCHEMA,
      agentType: 'architecture-drift-auditor',
    }),
  () =>
    agent(
      `Review docs/action references for target "${target}" and mark current vs historical facts.`,
      { label: 'docs', phase: 'Scan', schema: RESULT_SCHEMA, agentType: 'docs-action-curator' },
    ),
])

phase('Synthesize')
const synthesis = await agent(
  `Synthesize deletion impact for target "${target}". Produce decision matrix delete/stub/replace/preserve/investigate, deletion order, manual confirmations, and validation plan. Scan results: ${JSON.stringify(scans.filter(Boolean))}`,
  {
    label: 'decision-matrix',
    phase: 'Synthesize',
  },
)

return { target, scans: scans.filter(Boolean), synthesis }
