---
name: systematic-debugging
description: Use when encountering any bug, test failure, or unexpected behavior, before proposing fixes
---

# Systematic Debugging

## Overview

**Core principle:** ALWAYS build a reproduction command before attempting fixes. No reproduction = no understanding = symptom fixes.

**Violating the letter of this process is violating the spirit of debugging.**

## The Iron Law

```
NO FIXES WITHOUT A DETERMINISTIC REPRODUCTION COMMAND FIRST
```

If you haven't produced a runnable command that reliably triggers the bug, you cannot enter Phase 2.

## When to Use

Use for ANY technical issue:

- Test failures
- Bugs in production
- Unexpected behavior
- Performance problems
- Build failures
- Integration issues

**Use this ESPECIALLY when:**

- Under time pressure (emergencies make guessing tempting)
- "Just one quick fix" seems obvious
- You've already tried multiple fixes
- Previous fix didn't work
- You don't fully understand the issue

**Don't skip when:**

- Issue seems simple (simple bugs have root causes too)
- You're in a hurry (rushing guarantees rework)
- Manager wants it fixed NOW (systematic is faster than thrashing)

## The Phases

You MUST complete each phase before proceeding to the next.

### Phase 1: Build Reproduction Command (硬门禁)

<HARD-GATE>
Phase 1 的唯一目标：产出一个 deterministic、agent-runnable 的命令，运行一次就能让 bug 可靠红掉。
没有这个命令 → 不得进入 Phase 2。不允许"我觉得我理解了"作为退出条件。
</HARD-GATE>

**可接受的产出形态（任选一个即可）：**

| 形态                        | 适用场景     | 示例                                                                 |
| --------------------------- | ------------ | -------------------------------------------------------------------- |
| 单个测试命令                | 已有测试框架 | `pytest tests/agent/test_session.py::test_create -x`                 |
| 测试命令 + 参数             | flaky test   | `pytest tests/xxx.py -x --count=10 --timeout=30`                     |
| curl/httpie 脚本            | API bug      | `curl -X POST localhost:5001/v1/agents -d '...' \| jq .error`        |
| minimal reproduction script | 复杂场景     | `python scripts/repro_issue_123.py` (自包含，<50行)                  |
| git bisect run              | 回归         | `git bisect run pytest tests/xxx.py::test_yyy -x`                    |
| 组合命令                    | 多步骤       | `docker compose up -d && sleep 3 && curl ... && docker compose down` |

**达成 reproduction 的步骤：**

1. **Read error messages completely** — 读完整个 stack trace，记录精确的 error code、行号、文件路径。不要扫一眼就开始猜。

2. **Isolate the trigger** — 找到触发 bug 的最小输入/条件。Strip everything else.

3. **Write the command** — 把上面的发现组装成一个可以 copy-paste 运行的命令。运行它。

4. **Verify determinism** — 连续运行 3 次。3 次都红 → 通过。不稳定 → 加 `--count` 或隔离环境变量直到稳定红。

5. **如果无法 reproduce：**
   - 在组件边界加 diagnostic instrumentation（见下方 Multi-Component 诊断）
   - 运行一次，收集 evidence
   - 用 evidence 缩小范围，重试步骤 3
   - 如果 3 轮仍无法 reproduce → escalate 到用户，不要猜

**Multi-Component 诊断（当系统有多层时）：**

```
For EACH component boundary:
  - Log what data enters component
  - Log what data exits component
  - Verify environment/config propagation
  - Check state at each layer

Run once to gather evidence showing WHERE it breaks
THEN narrow reproduction to the failing component
```

**Phase 1 完成标准：** 一个命令，运行后 exit code ≠ 0（或输出包含明确的 error marker）。写下这个命令，后续所有验证都用它。

---

### Phase 2: Hypothesis Generation

**一次性列出 3-5 个假设，按 falsifiability 排序（最容易证伪的排最前）。**

1. **信息收集（不要猜，先看）：**
   - Check recent changes: `git log --oneline -10`、`git diff`
   - Find working examples: locate similar working code in same codebase
   - Compare differences between working and broken
   - Trace data flow backward (see `root-cause-tracing.md`)

2. **Generate hypotheses:**
   - 每个假设格式：`"我认为 X 是 root cause，因为 Y（证据）。验证方式：Z"`
   - 排序标准：哪个最容易用 Phase 1 的命令 + 最小改动来证伪？排最前
   - 至少 3 个，最多 5 个
   - 不允许只列 1 个（这意味着你在猜而不是在推理）

3. **逐个 falsify：**
   - 从排名第 1 的假设开始
   - 做最小改动来测试（一次一个变量）
   - 用 Phase 1 的 reproduction command 验证
   - 红 → 假设被排除，下一个
   - 绿 → 进入 Phase 3

4. **如果 5 个假设全部被排除：**
   - 回到 Phase 1，用新 evidence 加强 instrumentation
   - 不要凭空猜第 6 个

---

### Phase 3: Fix and Verify

**Fix the root cause, not the symptom:**

1. **Create Failing Test Case (if Phase 1 command is ad-hoc)**
   - If Phase 1 的 reproduction 是 curl/script 而非 test，现在把它转为 automated test
   - Use the `superpowers:test-driven-development` skill for writing proper failing tests
   - 如果 Phase 1 已经是 pytest 命令 → 跳过，直接用它

2. **Implement Single Fix**
   - Address the root cause identified in Phase 2
   - ONE change at a time
   - No "while I'm here" improvements
   - No bundled refactoring

3. **Verify Fix**
   - 运行 Phase 1 的 reproduction command → 必须绿
   - 运行完整 test suite → 无新增失败
   - Use the `superpowers:verification-before-completion` skill before claiming success

4. **If Fix Doesn't Work**
   - STOP
   - Count: How many fixes have you tried?
   - If < 3: Return to Phase 2, generate new hypotheses with the new evidence
   - **If ≥ 3: STOP and question the architecture (step 5 below)**
   - DON'T attempt Fix #4 without architectural discussion

5. **If 3+ Fixes Failed: Question Architecture**

   **Pattern indicating architectural problem:**
   - Each fix reveals new shared state/coupling/problem in different place
   - Fixes require "massive refactoring" to implement
   - Each fix creates new symptoms elsewhere

   **STOP and question fundamentals:**
   - Is this pattern fundamentally sound?
   - Are we "sticking with it through sheer inertia"?
   - Should we refactor architecture vs. continue fixing symptoms?

   **Discuss with your human partner before attempting more fixes**

   This is NOT a failed hypothesis - this is a wrong architecture.

## Red Flags - STOP and Follow Process

If you catch yourself thinking:

- "I think I understand the problem, let me just fix it" ← **没有 reproduction command 就开始修 = 违规**
- "Quick fix for now, investigate later"
- "Just try changing X and see if it works"
- "Add multiple changes, run tests"
- "Skip the test, I'll manually verify"
- "It's probably X, let me fix that" ← **只有 1 个假设 = 没有在推理**
- "I don't fully understand but this might work"
- "Pattern says X but I'll adapt it differently"
- "Here are the main problems: [lists fixes without investigation]"
- Proposing solutions before building reproduction command
- **"One more fix attempt" (when already tried 2+)**
- **Each fix reveals new problem in different place**

**ALL of these mean: STOP. Return to Phase 1.**

**If 3+ fixes failed:** Question the architecture (see Phase 3.5)

## your human partner's Signals You're Doing It Wrong

**Watch for these redirections:**

- "Is that not happening?" - You assumed without verifying
- "Will it show us...?" - You should have added evidence gathering
- "Stop guessing" - You're proposing fixes without understanding
- "Ultra-think this" - Question fundamentals, not just symptoms
- "We're stuck?" (frustrated) - Your approach isn't working

**When you see these:** STOP. Return to Phase 1.

## Common Rationalizations

| Excuse                                       | Reality                                                                 |
| -------------------------------------------- | ----------------------------------------------------------------------- |
| "Issue is simple, don't need process"        | Simple issues have root causes too. Process is fast for simple bugs.    |
| "Emergency, no time for process"             | Systematic debugging is FASTER than guess-and-check thrashing.          |
| "Just try this first, then investigate"      | First fix sets the pattern. Do it right from the start.                 |
| "I'll write test after confirming fix works" | Untested fixes don't stick. Test first proves it.                       |
| "Multiple fixes at once saves time"          | Can't isolate what worked. Causes new bugs.                             |
| "Reference too long, I'll adapt the pattern" | Partial understanding guarantees bugs. Read it completely.              |
| "I see the problem, let me fix it"           | Seeing symptoms ≠ understanding root cause.                             |
| "One more fix attempt" (after 2+ failures)   | 3+ failures = architectural problem. Question pattern, don't fix again. |

## Quick Reference

| Phase                      | Key Activities                                              | Success Criteria                               |
| -------------------------- | ----------------------------------------------------------- | ---------------------------------------------- |
| **1. Reproduction (门禁)** | 写出 deterministic 命令，连续 3 次 red                      | 一个 copy-paste 可运行的命令                   |
| **2. Hypotheses**          | 收集信息，生成 3-5 个假设，按 falsifiability 逐个验证       | 定位 root cause                                |
| **3. Fix and Verify**      | 写 test（如需）、实现单一修复、用 reproduction command 验证 | Bug resolved, reproduction command turns green |

## When Process Reveals "No Root Cause"

If systematic investigation reveals issue is truly environmental, timing-dependent, or external:

1. You've completed the process
2. Document what you investigated
3. Implement appropriate handling (retry, timeout, error message)
4. Add monitoring/logging for future investigation

**But:** 95% of "no root cause" cases are incomplete investigation.

## Supporting Techniques

These techniques are part of systematic debugging and available in this directory:

- **`root-cause-tracing.md`** - Trace bugs backward through call stack to find original trigger
- **`defense-in-depth.md`** - Add validation at multiple layers after finding root cause
- **`condition-based-waiting.md`** - Replace arbitrary timeouts with condition polling
