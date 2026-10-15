# Agent 内置工具白名单治理（SDK 内置工具口径统一 + 后端校验）

> 状态: 进行中 | 日期: 2026-10-15 | 事实校准: 2026-10-15 | 口径: 可见工具与自动批准已可配置；单一事实源和放行记录未做

## 关联文档

- 伞需求: [agent-tool-bridge](./agent-tool-bridge.md)（本需求为其拆分子需求之一）
- 需求来源: [agent-config-injection](./agent-config-injection.md)（第一刀只透传白名单字符串，未做治理）
- 相关需求: [agent-permission-hitl](./agent-permission-hitl.md)（运行时工具拦截/审批，与本需求的「配置期治理」互补）

---

## 一句话

把 Claude Agent SDK 的内置工具从「前端能勾、后端裸传」补齐为**前后端口径统一的白名单治理**。可见工具和自动批准已经可以分别配置。非法工具名不拦截。单一事实源和危险工具放行记录仍未做。

## 优先级

**P1**——伞需求 [agent-tool-bridge](./agent-tool-bridge.md) 的第一刀。编辑器里的可见工具和自动批准已经落地。前后端工具清单仍是两处手写对齐，危险工具放行还没有审计记录。

## 拆分背景

`agent-config-injection` 第一刀把 `AgentSoulConfig.sdk.allowed_tools` 原样透传，未建立治理面。本需求收敛为「治理」这一独立切片，与 Dify 工具桥接解耦推进。

## 已落地（2026-10-15，代码核实）

字段名和 SDK 选项不是一回事：

- `sdk.allowed_tools` 是历史字段名，表示模型可见集合，对应 SDK 的 `tools`。空列表或未配置按可见全集处理。
- `sdk.auto_approved_tools` 才是 SDK 的 `allowed_tools`，即不询问、直接执行的子集。`null` / 缺省按当前默认推导。显式列表（含 `[]`）按用户选择执行。

高级设置里每个可见工具一行两个选择：左侧可用，右侧自动批准。取消可用时，自动批准一并取消并不可再选。

默认自动批准的可见工具是 `Read`、`Grep`、`Glob`、`EnterPlanMode`。默认不自动批准的是 `Write`、`Edit`、`Bash`、`WebSearch`、`WebFetch`、`Agent`、`AskUserQuestion`。界面上的「高权限」标记只覆盖 `Bash`、`WebSearch`、`WebFetch`，不能拿它当作默认自动批准的依据。

隐藏且非危险的工具（`TaskCreate`、`TaskUpdate`、`TaskGet`、`TaskList`、`Monitor`、`TaskOutput`、`TaskStop`）保持自动批准。隐藏且危险的 `ExitPlanMode` 只有被点名时才自动批准。`ListMcpResourcesTool`、`ReadMcpResourceTool` 仍不启动。

代码入口：

- 前端勾选：`web/features/agent-v2/agent-detail/configure/components/orchestrate/advanced/tool-whitelist.tsx`
- 前端清单：`web/features/agent-v2/agent-composer/builtin-tools.ts`
- 后端清单与默认自动批准：`api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py` 的 `ALL_TOOLS`、`DEFAULT_TOOLS`、`_DANGEROUS_TOOLS`、`_resolve_auto_approved`

## 仍未完成

- 前后端工具清单仍是两处手写对齐，没有单一事实源。
- 危险工具被自动批准时，没有可审计的放行记录。

## 范围

### 做

- **统一工具集事实源**：前端 `builtin-tools.ts` 与后端 `ALL_TOOLS` 仍各写一份；评估以契约或共享定义消除手写对齐。
- **危险工具放行记录**：用户把危险工具设为自动批准时，配置或注入链路留可审计的记录点。
- **默认集与回退语义**：未配置可见工具 = 可见全集；未配置自动批准 = 可见工具减去危险集合。这个语义保持前后端一致，并有测试覆盖。

### 不做

- 运行时工具拦截 / `can_use_tool` 审批 / HITL → [agent-permission-hitl](./agent-permission-hitl.md)。本需求是**配置期治理**，不是运行期拦截。
- Dify 平台工具的白名单（那是桥接子需求的事）→ 本需求只治理 SDK 内置工具。
- 非法工具名拦截。2026-10-14 确认不做：使用方是内网用户，不在保存或注入时拒绝未知工具名。
- 重新解释 `sdk.allowed_tools`。它继续表示模型可见集合，不改成自动批准子集。

## 退出条件

- 前端勾选的可见工具、自动批准与后端启动使用的两套集合口径一致。这一项已落地，清单仍靠手写对齐。
- 危险工具放行有记录。非法工具名不拦截。记录点仍未做。
- 「未配置可见工具 = 可见全集」「未配置自动批准 = 去掉危险工具」在前后端一致且有测试覆盖。语义已落地。

## 待澄清问题（进入 PRD 前）

1. 白名单是「agent 级」单层，还是「租户级默认 + agent 级覆盖」两层？（来自伞需求）
2. 可见工具已经超出早期的 7 个。是否冻结当前清单，还是继续按 SDK 能力扩展，仍未定。
3. 非法工具名：已决定不拦截。见上文「不做」。
4. 危险工具的配置期选择已落地为同一行的「自动批准」勾选，默认不勾。审计记录点仍未做。是否还要单独的确认步骤，未再开。
