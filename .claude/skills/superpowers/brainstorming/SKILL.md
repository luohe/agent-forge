---
name: brainstorming
description: 'You MUST use this before any creative work - creating features, building components, adding functionality, or modifying behavior. Explores user intent, requirements and design before implementation.'
---

# Brainstorming Ideas Into Designs

Help turn ideas into fully formed designs and specs through natural collaborative dialogue.

Start by understanding the current project context, then ask questions one at a time to refine the idea. Once you understand what you're building, present the design and get user approval.

<HARD-GATE>
Do NOT invoke any implementation skill, write any code, scaffold any project, or take any implementation action until you have presented a design and the user has approved it. This applies to EVERY project regardless of perceived simplicity.
</HARD-GATE>

## Anti-Pattern: "This Is Too Simple To Need A Design"

Every project goes through this process. A todo list, a single-function utility, a config change — all of them. "Simple" projects are where unexamined assumptions cause the most wasted work. The design can be short (a few sentences for truly simple projects), but you MUST present it and get approval.

## Checklist

You MUST create a task for each of these items and complete them in order:

1. **Explore project context** — check files, docs, recent commits
2. **Offer the visual companion just-in-time** — NOT upfront. The first time a question would genuinely be clearer shown than described, offer it then (its own message); on approval its browser tab opens for you. If no visual question ever arises, never offer it. See the Visual Companion section below.
3. **Ask clarifying questions** — one at a time, understand purpose/constraints/success criteria
4. **Pin down domain vocabulary** — challenge ambiguous terms, converge synonyms to one canonical name, write CONTEXT.md entries (see Domain Vocabulary section below)
5. **Propose 2-3 approaches** — with trade-offs and your recommendation
6. **Present design** — in sections scaled to their complexity, get user approval after each section
7. **Write design doc** — save to `docs/action/需求开发/02-PRD/` 或 `04-架构设计/`（按内容类型选择），文件名用需求简称 and commit
8. **Spec self-review** — quick inline check for placeholders, contradictions, ambiguity, scope (see below)
9. **User reviews written spec** — ask user to review the spec file before proceeding
10. **Design pressure test** — invoke `superpowers:design-pressure-test` to stress-test design decisions
11. **Transition to implementation** — after pressure test passes, invoke writing-plans skill

## Process Flow

```dot
digraph brainstorming {
    "Explore project context" [shape=box];
    "Ask clarifying questions" [shape=box];
    "Propose 2-3 approaches" [shape=box];
    "Present design sections" [shape=box];
    "User approves design?" [shape=diamond];
    "Write design doc" [shape=box];
    "Spec self-review\n(fix inline)" [shape=box];
    "User reviews spec?" [shape=diamond];
    "Invoke writing-plans skill" [shape=doublecircle];

    "Explore project context" -> "Ask clarifying questions";
    "Ask clarifying questions" -> "Propose 2-3 approaches";
    "Propose 2-3 approaches" -> "Present design sections";
    "Present design sections" -> "User approves design?";
    "User approves design?" -> "Present design sections" [label="no, revise"];
    "User approves design?" -> "Write design doc" [label="yes"];
    "Write design doc" -> "Spec self-review\n(fix inline)";
    "Spec self-review\n(fix inline)" -> "User reviews spec?";
    "User reviews spec?" -> "Write design doc" [label="changes requested"];
    "User reviews spec?" -> "Design pressure test" [label="approved"];
    "Design pressure test" -> "Invoke writing-plans skill" [label="passed"];
    "Design pressure test" -> "Write design doc" [label="P0 skipped, revise spec"];
}
```

**The terminal state is invoking design-pressure-test.** Do NOT invoke writing-plans directly. The ONLY skill you invoke after brainstorming is design-pressure-test, which then gates entry to writing-plans.

## The Process

**Understanding the idea:**

- Check out the current project state first (files, docs, recent commits)
- Before asking detailed questions, assess scope: if the request describes multiple independent subsystems (e.g., "build a platform with chat, file storage, billing, and analytics"), flag this immediately. Don't spend questions refining details of a project that needs to be decomposed first.
- If the project is too large for a single spec, help the user decompose into sub-projects: what are the independent pieces, how do they relate, what order should they be built? Then brainstorm the first sub-project through the normal design flow. Each sub-project gets its own spec → plan → implementation cycle.
- For appropriately-scoped projects, ask questions one at a time to refine the idea
- Prefer multiple choice questions when possible, but open-ended is fine too
- Only one question per message - if a topic needs more exploration, break it into multiple questions
- Focus on understanding: purpose, constraints, success criteria

**Domain vocabulary (术语对齐纪律):**

- When the first domain-specific term appears in conversation, activate term discipline for the remainder of brainstorming
- For each core noun: demand a precise one-sentence definition. If two people could reasonably interpret it differently, it's not precise enough
- Converge synonyms: if user says "session" and "conversation" interchangeably, force a choice — one becomes canonical, the other is banned or explicitly defined as distinct
- Challenge overloaded terms immediately: "You said 'agent' — do you mean the LLM agent instance or the tenant-level agent config? Pick one meaning; the other needs a different word."
- Write findings to `CONTEXT.md` in the spec output directory (alongside the spec). Format: `**Term** — definition. Not to be confused with: ...`
- CONTEXT.md is a living artifact — update it as new terms surface during design presentation and pressure test
- If the project already has a CONTEXT.md, read it first and extend rather than duplicate

**Exploring approaches:**

- Propose 2-3 different approaches with trade-offs
- Present options conversationally with your recommendation and reasoning
- Lead with your recommended option and explain why
- YAGNI ruthlessly - remove unnecessary features from every approach and design

**Presenting the design:**

- Once you believe you understand what you're building, present the design
- Scale each section to its complexity: a few sentences if straightforward, up to 200-300 words if nuanced
- Ask after each section whether it looks right so far
- Cover: architecture, components, data flow, error handling, testing
- Be ready to go back and clarify if something doesn't make sense

**Design for isolation and clarity (invoke `mattpocock-skills:codebase-design` for the full deep-module vocabulary):**

- Design **deep modules**: a lot of behaviour behind a small interface, placed at a clean seam. Ask: can I reduce the interface? Can I hide more complexity inside? (Depth = leverage for callers + locality for maintainers.)
- For each module, you should be able to answer: what does it do (interface), how do you use it (small surface), and what does it depend on (seam placement)?
- Apply the **deletion test**: if you removed the module and complexity reappeared across N callers, it was earning its keep; if it vanished, the module was a pass-through.
- The **interface is the test surface** — callers and tests cross the same seam. If you need to test past the interface, the module is probably the wrong shape.
- **One adapter = hypothetical seam. Two adapters = real seam.** Don't introduce a seam unless something actually varies across it.
- Smaller, well-bounded modules are also easier for you to work with - you reason better about code you can hold in context at once, and your edits are more reliable when files are focused. When a file grows large, that's often a signal that it's doing too much.

**Working in existing codebases:**

- Explore the current structure before proposing changes. Follow existing patterns.
- Where existing code has problems that affect the work (e.g., a file that's grown too large, unclear boundaries, tangled responsibilities), include targeted improvements as part of the design - the way a good developer improves code they're working in.
- Don't propose unrelated refactoring. Stay focused on what serves the current goal.

## After the Design

**Documentation:**

- Write the validated design (spec) to `docs/action/需求开发/` 对应子目录（PRD → `02-PRD/`，技术方案 → `03-TRD/`，架构 → `04-架构设计/`，决策 → `10-决策记录/`）
  - (User preferences for spec location override this default)
  - Fallback if no project rule: `docs/superpowers/specs/YYYY-MM-DD-<topic>-design.md`
- Use elements-of-style:writing-clearly-and-concisely skill if available
- Commit the design document to git

**Spec Self-Review:**
After writing the spec document, look at it with fresh eyes:

1. **Placeholder scan:** Any "TBD", "TODO", incomplete sections, or vague requirements? Fix them.
2. **Internal consistency:** Do any sections contradict each other? Does the architecture match the feature descriptions?
3. **Scope check:** Is this focused enough for a single implementation plan, or does it need decomposition?
4. **Ambiguity check:** Could any requirement be interpreted two different ways? If so, pick one and make it explicit.

Fix any issues inline. No need to re-review — just fix and move on.

**User Review Gate:**
After the spec review loop passes, ask the user to review the written spec before proceeding:

> "Spec written and committed to `<path>`. Please review it and let me know if you want to make any changes before we start writing out the implementation plan."

Wait for the user's response. If they request changes, make them and re-run the spec review loop. Only proceed once the user approves.

**Design Pressure Test (门禁):**

- After the user approves the spec, invoke `superpowers:design-pressure-test` — this is mandatory for ALL specs
- The pressure test gates entry to writing-plans: if any端 has P0 skipped items, that端 cannot proceed to plan
- Do NOT skip this step regardless of perceived simplicity

**Pressure Test Recovery (恢复协议):**

When pressure test returns 不可实现 for any端, enter **targeted spec revision mode** — NOT a full brainstorming restart:

1. Only discuss the P0 skipped items that caused the block
2. Skip: clarifying questions, propose approaches, full design presentation
3. Keep: user confirms the revision, spec self-review (modified sections only)
4. Directly edit the spec file's relevant sections
5. Re-invoke `superpowers:design-pressure-test` (incremental mode)
6. Max 3 recovery loops — after that, suggest escalation or allow user override

**Implementation (after pressure test passes):**

- After pressure test concludes with 可实现 or 有条件实现 for all端, invoke the writing-plans skill
- Do NOT invoke writing-plans directly — always go through design-pressure-test first

## Visual Companion

A browser-based companion for showing mockups, diagrams, and visual options during brainstorming. Available as a tool — not a mode. Accepting the companion means it's available for questions that benefit from visual treatment; it does NOT mean every question goes through the browser.

**Offering the companion (just-in-time):** Do NOT offer it upfront. Wait until a question would genuinely be clearer shown than told — a real mockup / layout / diagram question, not merely a UI _topic_. The first time that happens, offer it then, as its own message:

> "This next part might be easier if I show you — I can put together mockups, diagrams, and comparisons in a browser tab as we go. It's still new and can be token-intensive. Want me to? I'll open it for you."

**This offer MUST be its own message.** Only the offer — no clarifying question, summary, or other content. Wait for the user's response. If they accept, start the server with `--open` so their browser opens to the first screen automatically. If they decline, continue text-only and don't offer again unless they raise it.

**Per-question decision:** Even after the user accepts, decide FOR EACH QUESTION whether to use the browser or the terminal. The test: **would the user understand this better by seeing it than reading it?**

- **Use the browser** for content that IS visual — mockups, wireframes, layout comparisons, architecture diagrams, side-by-side visual designs
- **Use the terminal** for content that is text — requirements questions, conceptual choices, tradeoff lists, A/B/C/D text options, scope decisions

A question about a UI topic is not automatically a visual question. "What does personality mean in this context?" is a conceptual question — use the terminal. "Which wizard layout works better?" is a visual question — use the browser.

If they agree to the companion, read the detailed guide before proceeding:
`skills/brainstorming/visual-companion.md`
