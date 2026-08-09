# CLAUDE.md

## 目的

本文件是 Claude Code 的项目级常驻上下文，只放稳定、明确、需要每次都知道的事实和约束。

它的目的不是承载完整设计文档、API 参考、路线图或临时计划；这些内容应放在 `docs/action/`，并且在使用前必须结合当前代码验证。宁可这里内容少，也不要写入尚未落地或不确定的信息。

## 项目定位

本仓库当前是 Dify monorepo，正在向 AgentForge 方向改造。AgentForge 的目标是基于 Claude Agent SDK 构建多租户 Claude Agent 协作平台，但当前实现仍以现有 Dify 代码结构为准。

处理任务时，以当前文件系统、最近的 scoped `AGENTS.md`、实际代码和测试为准；`docs/action/` 中的文档是规划、迁移、API 和基础设施参考，不自动等同于当前事实。

## 当前仓库结构

主要目录：

- `api/`：Python 后端 API、服务、任务、模型和 worker 相关代码。
- `web/`：前端应用。
- `docker/`：部署和容器相关资产。
- `cli/`：CLI 包。
- `e2e/`：Cucumber / Playwright 端到端测试。
- `packages/`：monorepo 内部共享包。
- `sdks/`：SDK 相关代码。
- `docs/action/`：架构梳理、迁移计划、API 文档、目标形态、Claude 基础设施建设文档，以及开发阶段需求与技术文档。

## AgentForge 目标分区

以下是目标形态的概念分区，用于理解迁移方向；不要把它们当作当前已全部实现的事实。

| 分区 | 定位 | 包含能力 |
|---|---|---|
| 通用 | 核心运行时与编排基座 | Agent SDK、Commands、Agents、Settings、功能特性 |
| 知识 | Agent 知识注入体系 | Skills、Rules、Memory |
| 能力 | 感知、连接、控制能力层 | LSP、MCP、Hooks |
| 编排 | 多代理协作指挥中枢 | Agent Teams、动态工作流、Ultracode |
| 运行 | 会话启动与自动调度 | CLI Flags、定时任务 |
| 分发 | 能力打包与复用 | Plugins、Marketplace |

## 必须遵守的工作约束

- 修改文件时，先阅读并遵守最近的 scoped `AGENTS.md`。
- 后端命令从仓库根目录运行；直接 Python 命令使用 `uv run --project api <command>`。
- 后端 integration tests 默认是 CI-owned，不要求本地常规运行。
- 不要把启动长服务作为常规 agent 工作，除非用户明确要求。
- 删除或大规模替换前必须先扫描影响面；不要只因为名称包含 `workflow`、`agent`、`tool` 就判断可以删除。
- 涉及租户、权限、session、文件、知识库、插件、MCP、Agent runtime 时，优先检查多租户边界和安全影响。
- 涉及 Claude Agent SDK API 细节时，先读 `.claude/source/claude-agent-sdk/python-sdk-index.md`，再读速查表；只有需要精确行为时才按片段读取 `docs/action/API文档/python.md`。

## 需求开发文档目录

`docs/action/需求开发/` 是项目唯一的需求开发文档管理入口，承载从需求池到发布运维全生命周期的工作文档。详细目录规划和维护规范见 `docs/action/需求开发/CLAUDE.md`。

**每次工作完成后必须维护该目录：**
- 过渡文件（审计报告、临时分析、迁移快照等一次性产出）→ 移入 `99-归档/`。
- 非过渡文件（PRD、TRD、ADR、接口契约等长期方案）→ 保留原位，状态标注为 `已完成`。
- 其中的文档不自动等同于当前已实现事实，使用前仍需结合当前代码和测试验证。

## Claude 基础设施

repo-local Claude 基础设施位于 `.claude/`：

- `rules/`：短小的路径敏感规则。
- `skills/`：可复用方法论和命令、测试、安全指南。
- `agents/`：用于扫描、审查、规划和安全分析的专职子代理。
- `commands/`：slash command 入口。
- `workflows/`：多 agent 动态工作流脚本。
- `hooks/`：安全和审计钩子。
- `source/claude-agent-sdk/`：Claude Agent SDK 大文档的轻量索引和速查，不存完整副本。

Claude 基础设施的建设、使用和维护文档位于 `docs/action/claude基础设施建设/`，只在相关任务中按需读取。

## 常用参考文档

| 用途 | 路径 |
|---|---|
| AgentForge 目标形态 | `docs/action/目标形态/` |
| 开发阶段需求、PRD、TRD 和配套技术文档 | `docs/action/需求开发/` |
| Claude 基础设施建设文档 | `docs/action/claude基础设施建设/` |
| Claude 基础设施原始参考 | `docs/action/claude基础设施文档/` |
| Claude Agent SDK Python 源文档 | `docs/action/API文档/python.md` |
| Claude Agent SDK 轻量索引 | `.claude/source/claude-agent-sdk/` |
| Dify 架构梳理 | `docs/action/dify架构梳理/` |
| 迁移/删除计划与总结 | `docs/action/reform/`、`docs/action/修改进度总结/` |
| 功能和接口梳理 | `docs/action/功能梳理/` |
