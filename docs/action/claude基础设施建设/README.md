# Claude 基础设施建设中间文档

本目录用于沉淀 Dify → AgentForge 改造过程中的 Claude Code 基础设施设计、建设任务、使用方式和维护规范。

这些文档是建设过程中的中间产物，最终可按需要同步到 `docs/action/` 或整理为团队正式规范。

## 建设目标

建设一套面向当前仓库的 Claude 开发基础设施，使后续开发具备：

1. 路径敏感的项目规则。
2. 可复用的 skills。
3. 专职 agents。
4. 显式 slash commands。
5. 多 agent workflows。
6. 安全 hooks。
7. MCP / LSP 能力接入。
8. 标准化使用文档。
9. 可持续维护机制。

最终让日常开发从：

```text
临时描述任务 → Claude 猜上下文 → 修改 → 人工兜底
```

变成：

```text
标准命令入口 → 专项 agent 扫描 → 计划 → 执行 → 验证 → review → 记录
```

## 文档索引

- [00-current-state.md](00-current-state.md)：现状盘点。
- [01-task-list.md](01-task-list.md)：建设任务总列表。
- [02-target-architecture.md](02-target-architecture.md)：目标架构与目录设计。
- [usage-guide.md](usage-guide.md)：日常使用手册。
- [commands-reference.md](commands-reference.md)：slash commands 参考。
- [agents-reference.md](agents-reference.md)：agents 参考。
- [skills-reference.md](skills-reference.md)：skills 参考。
- [workflows-reference.md](workflows-reference.md)：dynamic workflows 参考。
- [mcp-setup.md](mcp-setup.md)：MCP 配置、用途和安全边界。
- [lsp-setup.md](lsp-setup.md)：LSP 目标、使用和验收方式。
- [../claude-agent-sdk/python-sdk-index.md](../claude-agent-sdk/python-sdk-index.md)：Claude Agent SDK Python 大文档索引。
- [../claude-agent-sdk/python-sdk-cheatsheet.md](../claude-agent-sdk/python-sdk-cheatsheet.md)：Claude Agent SDK Python 速查表。
- [methodology-coordination.md](methodology-coordination.md)：Matt Pocock Skills / BMAD 协同方案。
- [security-and-permissions.md](security-and-permissions.md)：权限、安全与 hooks 设计。
- [maintenance-guide.md](maintenance-guide.md)：维护手册。
- [acceptance-checklist.md](acceptance-checklist.md)：验收清单。

## 推荐阅读顺序

1. 先读 [00-current-state.md](00-current-state.md)，了解当前已有能力和缺口。
2. 再读 [02-target-architecture.md](02-target-architecture.md)，理解目标结构。
3. 用 [01-task-list.md](01-task-list.md) 作为执行清单。
4. 完成建设后，以 [usage-guide.md](usage-guide.md) 作为日常使用入口。
5. 后续维护时参考 [maintenance-guide.md](maintenance-guide.md)。
