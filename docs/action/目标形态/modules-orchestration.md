# 编排模块 — 多代理协作指挥中枢

编排层是平台的指挥中枢，将单个 Claude Agent 的能力扩展为多代理协作体系。Agent Teams 基于 Python SDK `agents` 子代理定义与 Celery 并发调度实现角色协作，动态工作流通过 Python 脚本与 `asyncio.gather` 控制精确执行拓扑，Ultracode 利用 SDK `effort` 参数与 `max_budget_usd` 预算控制让 Claude 自主设计并执行工作流。三者构成从人工编排到半自动编排再到全自动编排的完整谱系。

## Agent Teams 多智能体协作团队

多个子代理通过 Python SDK `agents` 参数声明式定义，经 Celery 并发任务调度并行执行，结果通过 SSE 多路复用实时推送。

**核心能力：**
- 子代理声明式定义：通过 SDK `agents` 参数传入 `SubagentDefinition` 列表，每个子代理拥有独立 system prompt、tools、MCP 配置
- Celery 并发调度：每个子代理作为独立 Celery task 并行执行，天然支持分布式扩展与失败重试
- SSE 多路复用推送：单条 SSE 连接中按 `agent_id` 字段区分多个子代理的流式输出，前端按通道分离展示
- Redis pub/sub 协调：子代理间通过 Redis channel 发布消息实现数据传递与同步屏障
- Lead-Teammate 角色模式：Lead 代理声明意图并拆分任务，Teammate 代理自行规划执行细节
- 结果汇聚与审核：支持 barrier 等待全部完成、first-win 竞争、majority-vote 投票等汇聚策略

**平台映射：**
- 团队编排器 UI：可视化定义 Lead + N 个 Teammate 的角色配置（名称、职责、system prompt、Skills/MCP 分配）
- Socket.IO 实时推送 + loro-crdt 协作：前端通过 Socket.IO 接收各 Teammate 实时输出，多用户协同编辑共享的编排配置
- 实时任务看板：展示各子代理状态（pending/running/completed/failed）及进度
- 数据契约协商面板：让用户预定义子代理间的接口约定（输入输出 JSON Schema）
- 按 Teammate 粒度配置模型与 `max_budget_usd` 控制单个子代理成本
- 最大 Teammate 数量限制（3-5）避免协调爆炸，超限需管理员审批

**与现有系统关系：**
- 复用 Dify 已有 Celery worker 基础设施（`api/celery_entrypoint.py`），Agent Teams 任务注册为新的 task 类型
- 复用 Redis 连接池和 pub/sub 通道机制
- 不依赖旧 `core/workflow/` 引擎的 node 编排逻辑，独立运行
- 租户隔离：每个 team 执行关联 `tenant_id`，子代理 cwd/env 按租户沙箱隔离

**市场化：** 中等。团队编排模板（角色组合、SubagentDefinition 列表、协调策略配置）可发布到 Marketplace 供一键克隆使用。

---

## 动态工作流

可编程的多代理编排系统，通过 Python 脚本控制并行执行、流水线串联、循环验证与对抗检验。与旧 Dify workflow node 引擎并行共存，互不替代。

**核心能力：**
- 多代理并行执行：`asyncio.gather()` 最多 16 个 Agent 并行，支持 barrier 等待汇总与 `return_exceptions=True` 容错
- 流水线编排：`pipeline()` 让每个 item 独立穿过多个 stage，异步迭代无屏障阻塞
- 循环穷举模式：连续 K 轮无新发现才停止（loop-until-dry），每轮结果通过 Redis 持久化中间状态
- 对抗验证与 Judge Panel：多维度审查 + skeptic 反驳，多代理投票消除假阳性
- 结构化输出与预算控制：Pydantic model 强制类型安全返回，`max_budget_usd` 动态控制执行深度
- Python 原生编排：编排脚本为标准 Python 模块，可直接使用项目内任何库和工具

**平台映射：**
- Web 端 Python 编辑器（Monaco + Python 语法高亮），内置 `agent`/`parallel`/`pipeline`/`phase` 等内部 API 的补全提示
- 可视化拓扑预览：从 Python AST 解析并行/串行结构，生成执行 DAG 图
- 执行监控面板：通过 SSE 实时展示多 agent 执行进度、阶段切换、budget 消耗曲线
- 结构化返回结果展示（JSON/表格视图）
- 租户级管控：最大并发 agent 数（上限 16）、单次最大 item 数（上限 4096）、token 预算上限
- 工作流模板库一键克隆使用

**与现有系统关系：**
- 旧 Dify workflow node 引擎（`core/workflow/`）保持运行，服务于已有的 node-based 可视化编排场景
- 新动态工作流独立于旧引擎，不复用其 node 定义和执行器，而是直接调用 Agent SDK `query()`
- 两套系统并行共存：旧引擎面向低代码拖拽用户，新动态工作流面向需要精确编程控制的高级场景
- 共享基础设施：Celery task 队列、Redis 状态存储、SSE 推送通道、租户权限体系
- 未来路径：旧引擎逐步收敛为"简单流程自动化"，复杂编排由动态工作流承载，但不设强制迁移时间线

**市场化：** 高。工作流脚本是自包含 Python 文件 + meta 元数据（JSON），代码审查/文件迁移/穷举审计等编排经验的标准化沉淀。执行完成后可提供「一键发布到市场」入口。

---

## Ultracode 全力以赴模式

最高推理档位，将 SDK `effort` 参数最深推理与自动多代理编排结合，通过 `max_budget_usd` 控制成本边界，让 Claude 自主设计并执行工作流。

**核心能力：**
- SDK `effort` 参数驱动：直接映射到 Agent SDK `query()` 的 `effort` 参数，设为最高档位触发深度推理
- `max_budget_usd` 成本控制：通过 SDK 原生预算参数设定执行上限，防止失控消耗（约为普通模式 5-20 倍）
- 自动多代理编排：Claude 在高 effort 模式下自主评估任务复杂度，决定是否拆分为多子代理并行执行
- 智能任务判断：简单任务不无谓 fan-out，只在确认收益大于开销时才启动多代理
- 多触发方式：会话配置 effort level 下拉、API 参数直传、租户级默认策略

**平台映射：**
- 会话设置面板提供 effort level 选择器（low/medium/high/ultracode）
- Ultracode 模式醒目标注高成本警告，需用户二次确认
- 租户/用户维度成本预算上限配置（`max_budget_usd` 阈值管理）
- SSE 推送实时 token 消耗和预算剩余进度条
- 触发多代理编排时，前端展示子代理执行进度面板（复用 Agent Teams 监控组件）
- 按租户维度的使用统计和成本报表（Celery beat 定时聚合）

**与现有系统关系：**
- 直接构建在 Agent SDK `query()` 之上，`effort` 和 `max_budget_usd` 为 SDK 原生参数
- 当 Ultracode 触发多代理编排时，底层复用 Agent Teams 的 Celery 调度和 SSE 多路复用基础设施
- 预算统计数据写入 PostgreSQL，复用 Dify 已有的用量计费表结构
- 不依赖旧 workflow 引擎

**市场化：** 低。Ultracode 是运行模式参数而非可分发制品，但在 Ultracode 模式下自动生成的工作流脚本可作为动态工作流模板发布到 Marketplace。
