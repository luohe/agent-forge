export const meta = {
  name: 'dify-bmad-planning',
  description:
    'Plan a large Dify to AgentForge initiative using BMAD-style analysis, planning, solutioning, and implementation handoff.',
  phases: [
    { title: 'Analysis', detail: 'Map current code, docs, constraints, risks, and uncertainties' },
    {
      title: 'Planning',
      detail: 'Define goals, non-goals, milestones, acceptance criteria, and work boundaries',
    },
    { title: 'Solutioning', detail: 'Synthesize one coherent architecture and decision set' },
    {
      title: 'Handoff',
      detail: 'Split into stories, disjoint file scopes, dependency waves, and validation gates',
    },
  ],
}

const initiative = typeof args === 'string' ? args : args?.initiative

if (!initiative) {
  throw new Error(
    'bmad-planning requires an initiative string, e.g. { initiative: "Agent SDK runtime" }.',
  )
}

const ANALYSIS_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    currentState: { type: 'string' },
    verifiedFacts: { type: 'array', items: { type: 'string' } },
    docsActionReferences: { type: 'array', items: { type: 'string' } },
    risks: { type: 'array', items: { type: 'string' } },
    openQuestions: { type: 'array', items: { type: 'string' } },
  },
  required: ['currentState', 'verifiedFacts', 'docsActionReferences', 'risks', 'openQuestions'],
}

const PLAN_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    goals: { type: 'array', items: { type: 'string' } },
    nonGoals: { type: 'array', items: { type: 'string' } },
    milestones: { type: 'array', items: { type: 'string' } },
    acceptanceCriteria: { type: 'array', items: { type: 'string' } },
    boundaries: { type: 'array', items: { type: 'string' } },
  },
  required: ['goals', 'nonGoals', 'milestones', 'acceptanceCriteria', 'boundaries'],
}

const SOLUTION_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    architecture: { type: 'string' },
    decisions: { type: 'array', items: { type: 'string' } },
    apiStyle: { type: 'string' },
    dataModel: { type: 'string' },
    securityModel: { type: 'string' },
    validationStrategy: { type: 'string' },
  },
  required: [
    'architecture',
    'decisions',
    'apiStyle',
    'dataModel',
    'securityModel',
    'validationStrategy',
  ],
}

const HANDOFF_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    stories: {
      type: 'array',
      items: {
        type: 'object',
        additionalProperties: false,
        properties: {
          title: { type: 'string' },
          goal: { type: 'string' },
          likelyFiles: { type: 'array', items: { type: 'string' } },
          dependencies: { type: 'array', items: { type: 'string' } },
          acceptanceCriteria: { type: 'array', items: { type: 'string' } },
          validation: { type: 'array', items: { type: 'string' } },
          risks: { type: 'array', items: { type: 'string' } },
        },
        required: [
          'title',
          'goal',
          'likelyFiles',
          'dependencies',
          'acceptanceCriteria',
          'validation',
          'risks',
        ],
      },
    },
    waves: {
      type: 'array',
      items: {
        type: 'object',
        additionalProperties: false,
        properties: {
          name: { type: 'string' },
          storyTitles: { type: 'array', items: { type: 'string' } },
          gate: { type: 'string' },
        },
        required: ['name', 'storyTitles', 'gate'],
      },
    },
    validationGates: { type: 'array', items: { type: 'string' } },
    openDecisions: { type: 'array', items: { type: 'string' } },
  },
  required: ['stories', 'waves', 'validationGates', 'openDecisions'],
}

phase('Analysis')
const analysis = await agent(
  `Analyze this Dify → AgentForge initiative: ${initiative}. Verify current code facts and docs/action references. Do not plan implementation yet.`,
  {
    label: 'analysis',
    phase: 'Analysis',
    schema: ANALYSIS_SCHEMA,
  },
)

phase('Planning')
const plan = await agent(
  `Using this analysis, define goals, non-goals, milestones, acceptance criteria, and boundaries for initiative "${initiative}". Analysis: ${JSON.stringify(analysis)}`,
  {
    label: 'planning',
    phase: 'Planning',
    schema: PLAN_SCHEMA,
  },
)

phase('Solutioning')
const solution = await agent(
  `Create one coherent solution for initiative "${initiative}". Respect Dify-specific rules: tenant boundaries, deletion safety, AgentForge target, generated clients, and backend command constraints. Analysis: ${JSON.stringify(analysis)} Plan: ${JSON.stringify(plan)}`,
  {
    label: 'solutioning',
    phase: 'Solutioning',
    schema: SOLUTION_SCHEMA,
  },
)

phase('Handoff')
const handoff = await agent(
  `Create an implementation handoff manifest for initiative "${initiative}". Split into stories with disjoint file scopes where possible, dependency waves, validation gates, and open decisions. Do not write code. Analysis: ${JSON.stringify(analysis)} Plan: ${JSON.stringify(plan)} Solution: ${JSON.stringify(solution)}`,
  {
    label: 'handoff',
    phase: 'Handoff',
    schema: HANDOFF_SCHEMA,
  },
)

return {
  initiative,
  analysis,
  plan,
  solution,
  handoff,
}
