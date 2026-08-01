# 通用模块 — 核心运行时与编排基座

通用类模块构成平台的核心运行时引擎，定义了用户意图从接收、分派、执行到管控的完整生命周期。

## Agent SDK 运行时

将 Claude Code 的完整能力以编程接口嵌入应用，是后端核心运行时引擎。

**核心能力：**
- 通过 `query()` 主函数启动 Agent 循环，流式产出消息，支持 `maxTurns` 和 `maxBudgetUsd` 限制
- 内置 18+ 工具（Bash/Read/Write/Edit/Glob/Grep 等），无需自行实现文件操作和命令执行
- MCP Server 集成：支持 stdio（本地进程）、SDK inline（同进程零开销）、HTTP（远程端点）三种接入方式
- 子代理系统：代码动态定义多个专业代理，主代理按需调度
- 细粒度权限控制：`permissionMode` 五种模式 + `canUseTool` 自定义回调，程序化替代人工确认
- Session 持久化与恢复：支持 resume/continue、外部 `sessionStore` 适配（PostgreSQL 实现）

**平台映射：**
- 每个租户的对话通过独立 `query()` 实例执行
- 后端用 `startup()` 预热进程池，按租户隔离 cwd 和 env
- 通过 WebSocket 将 SDKMessage 流实时推送到前端
- 支持 Human-in-the-Loop 权限确认交互

**SDK 关键概念：** `query()`, `startup()`, `SDKMessage`, `sessionStore`, `canUseTool`, `permissionMode`, `maxTurns`, `maxBudgetUsd`, `SubagentDefinition`

**市场化：** 高度适合。可交易制品包括 MCP Server 配置包、子代理模板、System Prompt 模板、权限策略模板、Agent 工作流模板（完整 query options 配置）。

---

## Commands 斜杠命令编排层

用户通过 `/name` 触发的编排入口，负责收集输入、分派 Agent 执行、汇总结果。

**核心能力：**
- 斜杠命令触发：用户输入 `/command-name` 激活预定义流程，支持 `$ARGUMENTS` 参数传递
- 三种命令类型：直接执行型（单步 Bash）、Agent 编排型（多步调度）、Workflow 编排型（含用户审批门控）
- Frontmatter 配置：`description`、`model`、`allowed-tools`、`argument-hint` 四字段控制行为
- 命名空间分组：子目录自动以冒号分隔形成命名空间
- Command-Agent 协作模式：Command 做编排用轻量模型，重活委托给 Agent 用强模型

**平台映射：**
- 命令管理页面（CRUD）、Markdown 正文编辑器
- 命名空间树形目录管理
- 对话中的斜杠自动补全菜单（模糊搜索 + 折叠 + 参数提示）
- Workflow 阶段可视化与用户审批门控交互

**市场化：** 非常适合。命令本质是带 frontmatter 的 Markdown 文件，体积小、自描述、可独立运行。需支持依赖声明（所需 Agent 和 Skill）和版本管理。

---

## 子代理 Agents

带围栏的专职 Claude 子代理，通过约束创造可预测性。

**核心能力：**
- 独立上下文隔离：完成任务后只返回结果，不污染主对话
- 最小权限安全控制：`allowedTools`/`disallowedTools` 白黑名单限定工具范围
- 成本分层策略：按任务复杂度选择 haiku/sonnet/opus 模型
- 跨会话记忆：`user`/`project`/`local` 三级 memory
- 多触发模式：`PROACTIVELY` 主动触发或被动显式调用，支持后台运行与 `maxTurns` 强制终止
- 三层架构编排：Command（编排层）→ Agent（执行层）→ Skill（能力层），各层可独立替换

**平台映射：**
- Agent 可视化编辑器（frontmatter 表单配置）
- 安全策略面板（allowedTools + maxTurns + permissionMode 组合）
- 按 Agent 粒度的成本仪表盘
- Command → Agent → Skill 三层编排调用链路视图

**市场化：** 高度适合。Agent 定义本质是带 YAML frontmatter 的 Markdown 文件，可按领域专家型/受限执行者型/批量研究型分类展示。

---

## Settings 多层级配置管控

横切控制面，治理所有模块的权限、钩子、环境变量和行为边界。

**核心能力：**
- 多层级配置合并：组织强制、命令行、项目个人、团队共享、全局个人五级优先级，deny 不可被下层解除
- 工具权限精细管控：`allow`/`deny`/`ask` 三态模式匹配语法，支持按工具名、命令前缀、域名、MCP 方法粒度控制
- 生命周期钩子注册：在 settings 中声明 30 个事件的 hook 处理器
- 环境变量注入：通过 `env` 字段向 Agent 运行时注入变量
- MCP 服务器启停治理与输出定制

**平台映射：**
- 三级配置管理 UI：平台管理员级（managed-settings 强制 deny）、项目/空间级、用户个人级
- 可视化 `allow`/`deny`/`ask` 规则构建器（类似安全组编辑器）
- Permission Mode 作为会话安全级别选择器

**市场化：** 中等偏高。可作为配置模板分享：前端开发权限预设、安全合规基线模板、CI/CD Hook 套件等。managed-settings 级别不适合市场流通。

---

## 平台功能特性集

涵盖文件回退、模型策略、多端交互、内置技能、CI/CD 集成等运行时增强能力。

**核心能力：**
- 文件检查点与回退：自动记录编辑快照，支持 `rewindFiles` 回退到任意历史状态
- 模型策略配置：Fast Mode 提速、Advisor 双模型验证、Goal 自动停止条件
- 内置技能体系：预装 code-review / batch / doctor / simplify / init / compact 等高频技能
- CI/CD 集成：`claude -p` 无头模式在 CI 中运行
- 云端高级模式：Ultrareview 多代理并行审查、Ultraplan 多代理并行计划

**平台映射：**
- 会话级配置面板（模型策略、Goal 条件）
- 运行时能力开关（文件检查点、配额管控）
- 内置技能目录（预装技能卡片与斜杠触发）
- 文件检查点以时间线形态集成到会话面板

**市场化：** 偏低，主要作为平台基础能力层。衍生物：模型策略预设模板、CI/CD 工作流模板。
