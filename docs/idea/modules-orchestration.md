# 编排模块 — 多代理协作指挥中枢

编排层是平台的指挥中枢，将单个 Claude Agent 的能力扩展为多代理协作体系。Agent Teams 提供共享任务列表的角色协作，动态工作流提供 JavaScript 脚本控制的精确执行拓扑，Ultracode 让 Claude 自主设计并执行工作流。三者构成从人工编排到半自动编排再到全自动编排的完整谱系。

## Agent Teams 多智能体协作团队

多个完整 Claude Code 会话组成协作团队，通过共享任务列表并行自主开发。

**核心能力：**
- 多 Teammate 并行执行：每个成员拥有完整上下文窗口和 CLAUDE.md/MCP/Skills/Hooks
- 共享任务列表协调：`TaskCreate`/`TaskCompleted` 结构化协作
- `SendMessage` 直接通信：Teammates 间点对点消息协商
- 专属 Hook 事件：`TeammateIdle`/`TaskCreated`/`TaskCompleted` 自动化监控
- 自主决策执行：Lead 只声明意图，Teammates 自行规划实现

**平台映射：**
- 团队编排器 UI：可视化定义 Lead + N 个 Teammate 的角色（名称、职责、Skills/MCP 分配）
- 实时任务看板展示共享任务列表状态
- 用 WebSocket 流替代 tmux 分屏，在 Web 面板中并排展示各 Teammate 实时输出
- 数据契约协商面板让用户预定义接口约定
- 按 Teammate 粒度配置模型控制成本
- 设置最大 Teammate 数量限制（3-5）避免协调爆炸

**市场化：** 中等。团队编排模板（角色组合与任务分工方案）可分享。

---

## 动态工作流

可编程的多代理编排系统，通过 JavaScript 脚本控制并行执行、流水线串联、循环验证与对抗检验。

**核心能力：**
- 多代理并行执行：`parallel()` 最多 16 个 Agent 并行，barrier 模式等待汇总
- 流水线编排：`pipeline()` 让每个 item 独立穿过多个 stage，无屏障
- 循环穷举模式：连续 K 轮无新发现才停止（loop-until-dry）
- 对抗验证与 Judge Panel：多维度审查 + skeptic 反驳，消除假阳性
- 结构化输出与预算控制：JSON Schema 强制类型安全返回，`budget` API 动态控制深度

**平台映射：**
- Web 端 JavaScript 编辑器（Monaco），内置 `agent`/`parallel`/`pipeline`/`phase` 等 API 的 IntelliSense 补全
- 可视化拓扑预览
- 执行监控面板：实时展示多 agent 执行进度、阶段切换、budget 消耗曲线
- 结构化返回结果展示
- 租户级管控：最大并发 agent 数（上限 16）、单次最大 item 数（上限 4096）、token 预算上限
- 工作流模板库一键克隆使用

**市场化：** 高。工作流脚本是自包含 JavaScript 文件 + meta 元数据，代码审查/文件迁移/穷举审计等编排经验的标准化沉淀。执行完成后可提供「一键发布到市场」入口。

---

## Ultracode 全力以赴模式

最高 effort 档位，将 xhigh 最深推理与自动多代理编排结合，让 Claude 自主设计并执行工作流，不计成本追求最优结果。

**核心能力：**
- 自动多代理编排：Claude 自主设计 workflow 方案并拆分执行
- xhigh 最深推理深度：effort level 最高档
- 智能任务判断：自动评估任务复杂度，简单任务不无谓 fan-out
- 多触发方式：prompt 关键词、`/effort` 命令、settings 配置、CLI 参数、SDK 编程参数
- 成本预算控制：`--max-budget-usd` 防止失控，约为普通模式 5-20 倍

**平台映射：**
- 会话设置面板提供 effort level 下拉选择器（low/medium/high/xhigh/ultracode）
- ultracode 醒目标注高成本警告
- 每个租户/用户实现成本预算上限配置
- 会话中实时展示 token 消耗和预算剩余
- 触发 workflow 时前端展示多代理执行进度面板
- 按租户维度的使用统计和成本报表

**市场化：** 低。Ultracode 是运行模式而非可分发制品，但关联的工作流脚本和质量模式模板可分享。
