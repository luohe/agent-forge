# AgentForge — 多租户 Claude Agent 协作平台

## 愿景

AgentForge 是基于 Claude Agent SDK 的在线多租户智能体协作平台，将 Claude Code 的全部核心能力（自主规划执行、工具调用、MCP 连接、多代理编排）以 Web 服务形态交付给团队和企业用户。平台对标 Dify/AutoGPT 的治理能力，核心差异在于 Claude Agent 的自主规划执行能力与完整的 Skills/Rules/Hooks/MCP/Memory 知识治理体系。通过内置 Marketplace 生态，平台实现 Agent 能力的标准化打包、分发与复用，让每个团队的智能体经验沉淀为可流通的数字资产，从单人工具进化为具备网络效应的生态平台。

## 六大模块分区

| 分区 | 定位 | 包含模块 |
|------|------|----------|
| **通用** | 核心运行时与编排基座 | Agent SDK、Commands、Agents、Settings、功能特性 |
| **知识** | Agent 三层知识注入架构 | Skills、Rules、Memory |
| **能力** | 感知-连接-控制能力层 | LSP、MCP、Hooks |
| **编排** | 多代理协作指挥中枢 | Agent Teams、动态工作流、Ultracode |
| **运行** | 会话启动与自动调度 | CLI Flags 会话配置、定时任务调度 |
| **分发** | 生态流通基础设施 | Plugins 插件分发系统 |

## 核心模块详述

### 通用 — 核心运行时与编排基座

定义了用户意图从接收、分派、执行到管控的完整生命周期。Settings 提供横切治理面，Commands 作为顶层编排入口，Agents 作为受围栏约束的执行单元，Agent SDK 提供底层运行时能力，Features 补充运行时增强特性。

| 模块 | 说明 | 平台特性 |
|------|------|----------|
| Agent SDK | 将 Claude Code 的完整能力以编程接口嵌入应用，支持流式消息、权限控制、MCP 集成和结构化输出 | 每个租户独立 query() 实例 + startup() 预热进程池 + WebSocket 推送 SDKMessage 流 + HIL 权限确认 |
| Commands | 用户通过 /name 触发的编排入口，分派 Agent 执行、汇总结果 | 命令 CRUD + Markdown 编辑器 + 命名空间树 + 斜杠自动补全 + Workflow 阶段审批门控 |
| Agents | 带围栏的专职子代理，独立上下文、最小权限、成本分层 | Agent 可视化编辑器 + 安全策略面板 + 成本仪表盘 + Command-Agent-Skill 三层编排视图 |
| Settings | 横切控制面，五级配置合并，治理权限/钩子/环境变量 | 三级配置 UI（管理员/项目/个人）+ allow/deny/ask 规则构建器 + Permission Mode 选择器 |
| Features | 文件回退、模型策略、内置技能、CI/CD 集成等运行时增强 | 会话级配置面板 + 能力开关 + 内置技能目录 + 文件检查点时间线 |

### 知识 — Agent 三层知识注入架构

管理和注入 Claude 执行任务所需的领域知识、编码规范和历史经验。CLAUDE.md 始终加载 + Rules 按路径匹配懒加载 + Skills 按需显式调用。

| 模块 | 说明 | 平台特性 |
|------|------|----------|
| Skills | 可复用的打包知识单元（SKILL.md + 附属文件），四种模式：API 调用型/生成型/工具型/知识型 | 在线编辑器 + frontmatter 表单 + 版本追踪 + 命名空间树形浏览 |
| Rules | 路径敏感的条件指令，glob 模式匹配懒加载 | glob 路径选择器 + 冲突检测 + 生效预览 + 委派规则模式 |
| Memory | 五层持久化记忆体系，跨会话保持项目/用户偏好/代理经验理解 | CLAUDE.md 编辑器 + Auto Memory 管理面板 + Agent Memory 可视化 + 记忆继承关系图 |

### 能力 — 感知-连接-控制能力层

Agent 与外部世界交互的核心扩展机制。

| 模块 | 说明 | 平台特性 |
|------|------|----------|
| LSP | IDE 级语义代码理解，精确跳转/引用/类型诊断，12 种语言 | 语言服务器开关列表 + 按租户隔离的 LSP 进程池 + 状态面板 |
| MCP | 标准化外部工具连接协议，stdio/HTTP 两种传输 | MCP 管理界面 + 三层权限面板 + Secret Store + Token 开销面板 |
| Hooks | 30 个生命周期事件的自动化拦截与响应，四种处理器类型 | Hook 可视化编排 + 预置安全模板 + 审计日志查看器 + Webhook 集成 |

### 编排 — 多代理协作指挥中枢

从人工编排到半自动编排再到全自动编排的完整谱系。

| 模块 | 说明 | 平台特性 |
|------|------|----------|
| Agent Teams | 多个完整 Claude 会话组成协作团队，共享任务列表并行自主开发 | 团队编排器 + 实时任务看板 + 多路 WebSocket 输出 + 数据契约协商面板 |
| 动态工作流 | JavaScript 脚本控制并行执行、流水线串联、循环验证 | Monaco 编辑器 + IntelliSense + 拓扑预览 + 多代理执行监控面板 |
| Ultracode | 最高 effort 档位，Claude 自主设计并执行工作流 | effort 选择器 + 成本预算管控 + 实时 token 仪表盘 + 使用统计报表 |

### 运行 — 会话启动与自动调度

精确控制会话行为边界，以及让 Agent 按时间维度自动重复执行任务。

| 模块 | 说明 | 平台特性 |
|------|------|----------|
| CLI Flags | 控制会话运行时行为：模型/权限/预算/输出格式 | 会话启动配置面板 + 预设模板 + 常用/高级分层展示 |
| 定时任务 | 本地定时循环 + AI 自适应轮询 + 云端持久定时三层能力 | cron 可视化编辑器 + 任务看板 + 执行日志流 + 配额仪表盘 |

### 分发 — 生态流通基础设施

Agent 能力从创建者流转到使用者的标准化机制。

| 模块 | 说明 | 平台特性 |
|------|------|----------|
| Plugins | 将 Skills/Agents/Hooks/MCP/LSP 打包为可安装、可更新、可分享的单元 | Marketplace 商店 + Plugin Builder + 依赖图解析 + 三级作用域安装 + 多源 Registry |

## Marketplace 愿景

定位为「Claude Agent 能力的 App Store」，六大可交易制品类型：

1. **Skills 技能包** — 自包含知识单元，市场主力商品
2. **Agent 定义模板** — 领域专家型/受限执行者型/批量研究型
3. **MCP 连接器** — JSON 声明式服务器配置包
4. **Hook 规则包** — 安全策略/审计合规/CI-CD 集成模板
5. **工作流脚本** — 代码审查/文件迁移/穷举审计等编排经验
6. **综合插件 Plugin** — 多种组件打包为单一安装单元

**治理机制：**
- 依赖图管理 — 安装时自动解析依赖，提示缺失组件
- 版本兼容性 — 语义化版本锁定，标注最低平台版本
- 安全审核 — 外部 CLI 依赖标注、敏感端点审核、Hook 脚本沙箱校验
- 多源分发 — 官方源 + 社区源 + 企业私有源

**商业模式：**
- 免费+付费混合，按 Token 开销和组件复杂度定价
- always-on（持续成本）vs on-invoke（按调用计费）两层成本模型
- 支持 fork/定制，鼓励社区生态演化

## 技术栈

| 层 | 选型 | 理由 |
|----|------|------|
| 前端 | React 19 + Vite + TypeScript + Tailwind CSS + Zustand | Zustand 按功能域拆 Store 天然隔离多模块场景 |
| 编辑器 | Monaco Editor | 工作流 JS 编辑器 + SKILL.md/Rules 的 Markdown 编辑器底座 |
| 后端 | Node.js + Express + ws + TypeScript | SDK 示例全部基于 Express，ws 直接消费 SDKMessage 流 |
| 分层 | routes（Zod 参数校验）→ services（业务 + SDK 调用）→ utils | Clean Architecture 内层不依赖外层 |
| 数据库 | PostgreSQL 15+ | 会话持久化 + 租户数据 + Marketplace 元数据，JSONB 存储灵活配置 |
| 缓存 | Redis 7+ | WS 会话状态 + pub-sub 实时通知 + 分布式锁 |
| Agent | Claude Agent SDK | 仅 server 端，每个租户独立 cwd/env，startup() 预热进程池 |
| 调度 | bull-mq (Redis) | 独立调度引擎，delayed jobs + 重试 + 死信队列 |
| Monorepo | pnpm workspace | client/ + server/ + shared/（共享类型定义） |

## Sprint 路线图

| Sprint | 目标 | 核心模块 |
|--------|------|----------|
| **S0** | 项目骨架搭建 | pnpm workspace、DB schema、Express 路由骨架、WS 连接、React 前端骨架、CI/CD |
| **S1** | 多租户基座 + 前端框架 | 租户隔离、JWT 鉴权、RBAC 权限、前端布局框架、租户管理后台 |
| **S2** | 核心对话引擎 + 历史会话 | query() 集成、WS 流推送、HIL 权限确认、sessionStore、历史会话、会话启动配置 |
| **S3** | 知识治理中心 | Skills CRUD + 在线编辑器、Rules 管理 + 冲突检测、Memory 多层管理、上下文预算可视化 |
| **S4** | 能力扩展层 | MCP 管理 + 进程池 + Secret Store、Hooks 编排 + 安全模板、审计日志、LSP 集成 |
| **S5** | Agent 编排与命令系统 | Agents 编辑器、Commands 管理、斜杠自动补全、Settings 三级配置、三层编排链路视图 |
| **S6** | 多代理编排 | Agent Teams 编排器、动态工作流编辑器、多代理监控面板、Ultracode 成本管控、工作流模板库 |
| **S7** | 定时任务 + 自动化调度 | bull-mq 调度引擎、cron 编辑器、任务看板、实时通知、预设联动 |
| **S8** | Marketplace 生态与插件分发 | Plugin 规范、Marketplace 商店、Plugin Builder、依赖图解析、多源 Registry |
| **S9** | 安全加固 + 生产部署 | 安全审计、性能压测、监控告警、managed-settings、容器化部署、外部 Marketplace 对接 |
