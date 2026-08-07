# Maintenance Guide

本文档说明如何维护 Claude 基础设施，包括新增、修改、废弃 rule、skill、agent、command、workflow、hook、MCP、LSP，以及如何排查 Claude 行为异常。

## 1. 维护原则

1. 不把所有内容塞进 `CLAUDE.md`。
2. `CLAUDE.md` / `AGENTS.md` 只放长期稳定、不可违反的项目约束。
3. Rules 负责路径敏感的“怎么写”。
4. Skills 负责可复用方法论和操作手册。
5. Agents 负责专职判断和扫描。
6. Commands 负责用户入口和流程路由。
7. Workflows 负责多 agent 编排。
8. Hooks 负责体外安全、审计和守卫。
9. MCP / LSP 负责外部能力和语义能力。
10. 所有基础设施变更都应更新对应 reference 文档。

## 2. 新增或修改 rule

### 适用场景

- 某类文件总是需要固定规则。
- 某个目录有稳定的工程边界。
- Claude 经常在同类文件上犯同类错误。

### 新增步骤

1. 确认 rule 是否适合路径触发。
2. 在 `.claude/rules/` 下新增短小 Markdown 文件。
3. 配置准确的 `paths`。
4. 控制内容长度，避免把操作流程放入 rule。
5. 在 `README.md` 或 `maintenance-guide.md` 中补充说明。
6. 用真实路径测试是否会触发。

### 内容建议

每个 rule 包含：

- 适用路径。
- 必须遵守的规则。
- 禁止事项。
- 验证建议。

### 废弃规则

废弃前检查：

- 是否还有路径匹配。
- 是否被文档引用。
- 是否已被更具体的 rule 取代。

废弃方式：

1. 先标记 deprecated。
2. 更新引用文档。
3. 一段时间后删除。

## 3. 新增或修改 skill

### 适用场景

- 有稳定方法论需要复用。
- 某类任务反复出现。
- Agent 或 command 需要加载固定操作手册。

### 新增步骤

1. 在 `.claude/skills/<name>/` 下创建 skill。
2. 明确 skill 的用途、触发场景、内容边界。
3. 不写一次性任务结论。
4. 不承担复杂编排。
5. 如内容很长，将参考资料放附属文件。
6. 更新 `skills-reference.md`。

### 内容边界

Skill 应包含：

- 背景。
- 适用场景。
- 操作步骤。
- 检查清单。
- 命令选择规则。
- 禁止事项。

Skill 不应包含：

- 单次扫描结论。
- 大量当前代码路径事实。
- 复杂多 agent 调度。
- 密钥或个人配置。

## 4. 新增或修改 agent

### 适用场景

- 某类任务需要独立上下文。
- 需要专职扫描或审查。
- 需要最小化工具权限。

### 新增步骤

1. 在 `.claude/agents/` 下新增 agent 定义。
2. 明确职责、适用场景、输入、输出。
3. 明确使用哪些 skills。
4. 明确禁止事项。
5. 研究型 agent 默认只读。
6. 修改型 agent 必须限制路径和工具。
7. 设置合理 maxTurns。
8. 更新 `agents-reference.md`。

### 设计建议

Agent prompt 应包含：

- 任务边界。
- 输入格式。
- 输出格式。
- 证据要求。
- 风险标注规则。
- 不确定时如何处理。

### 废弃 agent

1. 检查 commands/workflows 是否引用。
2. 新 agent 是否已替代旧 agent。
3. 更新 reference 文档。
4. 保留迁移说明后删除。

## 5. 新增或修改 command

### 适用场景

- 用户需要稳定入口。
- 任务有固定流程。
- 需要组合 agent / skill / workflow。

### 新增步骤

1. 在 `.claude/commands/dify/` 下新增 command。
2. 明确参数。
3. 明确流程。
4. 明确调用哪些 agents / workflows。
5. 明确输出格式。
6. 明确失败处理。
7. 更新 `commands-reference.md` 和 `usage-guide.md`。

### Command 边界

Command 应负责：

- 收集输入。
- 解释流程。
- 路由到 agent/workflow。
- 汇总结果。

Command 不应负责：

- 大量领域知识。
- 复杂多 agent 代码。
- 长篇方法论。

## 6. 新增或修改 workflow

### 适用场景

- 需要多 agent 并行扫描。
- 需要固定阶段和结构化输出。
- 需要 findings 验证或对抗审查。
- 任务成本高，但结果需要可靠。

### 新增步骤

1. 在 `.claude/workflows/` 下新增 workflow script。
2. 定义 meta：name、description、phases。
3. 明确输入 schema。
4. 明确阶段：scan、review、verify、synthesize。
5. 控制 agent 数量和成本。
6. 对高风险 findings 做验证。
7. 更新 `workflows-reference.md`。

### 设计建议

- 默认用 pipeline，不需要 barrier 时不要强行等待所有 agent。
- 对未知规模问题使用 loop-until-dry。
- 对高风险 findings 使用 adversarial verify。
- 对大目录扫描先收敛 target。

### 废弃 workflow

1. 检查 commands 是否引用。
2. 检查是否有替代 workflow。
3. 保留迁移说明。
4. 更新 workflows reference。

## 7. 新增或修改 hook

### 适用场景

- 需要强制拦截危险操作。
- 需要审计工具调用。
- 需要敏感文件守卫。

### 新增步骤

1. 在 `.claude/hooks/` 下新增脚本。
2. 保持脚本小而明确。
3. 在 `.claude/settings.json` 注册。
4. 区分 deny、ask、allow。
5. 输出清晰错误信息。
6. 不记录 secret。
7. 更新 `security-and-permissions.md`。

### 注意事项

- Hook 不能作为唯一安全边界。
- 生产 Agent SDK runtime 必须有后端 policy。
- Hook 失败时，高危操作不应静默放行。

## 8. MCP 维护

### 新增 MCP 前检查

- 是否确实需要外部工具。
- 是否有更低风险替代方式。
- 是否涉及 secret。
- 是否会访问外网或内部系统。
- 是否有只读模式。
- 是否可按工具粒度授权。

### 修改步骤

1. 更新 `.mcp.json`。
2. 不写入密钥。
3. 配置权限。
4. 更新 `security-and-permissions.md`。
5. 更新 `usage-guide.md` 中的使用说明。

### 废弃 MCP

1. 移除配置。
2. 移除相关 permissions。
3. 更新文档。
4. 检查 commands/workflows 是否依赖。

## 9. LSP 维护

### 新增或升级 LSP

1. 明确语言范围：Python、TypeScript。
2. 确认语言服务器安装方式。
3. 验证 go to definition / find references。
4. 记录启动成本和已知限制。
5. 更新使用说明。

### 排查 LSP 异常

- 检查启动目录是否正确。
- 检查依赖是否安装。
- 检查 tsconfig / pyproject。
- 检查语言服务器版本。
- 大仓索引慢时，先用 grep/rg 辅助。

## 10. Claude 行为异常排查

### 常见问题

| 现象                           | 可能原因                   | 处理方式                      |
| ------------------------------ | -------------------------- | ----------------------------- |
| Claude 没加载某条规则          | paths 不匹配               | 检查 rule frontmatter         |
| Claude 使用错误命令            | skill 未触发或命令文档过时 | 更新 skill / AGENTS           |
| Claude 过度 review             | rule 太泛或 agent 职责过宽 | 收窄 paths 和职责             |
| Claude 忽略 docs/action 时效性 | 缺少 docs-action rule      | 补 rule / skill               |
| Claude 想直接删除文件          | deletion-safety 未触发     | 强制走 `/dify:scan-deletion`  |
| hooks 噪音过多                 | hook 匹配太宽              | 降低普通命令输出              |
| MCP 权限过多                   | `.mcp.json` 太泛           | 精简 server 和 tool allowlist |

### 排查顺序

1. 看任务路径是否有对应 rule。
2. 看 command 是否选择正确。
3. 看 agent 职责是否重叠。
4. 看 skill 是否过时。
5. 看 hooks/settings 是否拦截。
6. 看 MCP/LSP 是否影响上下文。
7. 必要时用 safe-mode / bare 模式排除插件和 hook 影响。

## 11. 版本和评审建议

1. `.claude/**` 变更应走 review。
2. settings/hooks/MCP 变更必须额外安全 review。
3. 新 agent/command/workflow 应附带使用示例。
4. 新 skill 应更新 `skills-reference.md`。
5. 大范围基础设施调整应写 decision log。
6. 每次完成一个阶段，应更新 `acceptance-checklist.md`。
