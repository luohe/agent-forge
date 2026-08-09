# Agent SDK MVP — Design Pressure Test

> 状态: 已完成 | 日期: 2026-08-09

## 关联文档

- Spec (TRD): [agent-sdk-mvp](agent-sdk-mvp.md)
- ADR: [agent-sdk-mvp-architecture-decisions](../10-决策记录/agent-sdk-mvp-architecture-decisions.md)

---

## A. 涉及端

| 端 | 涉及 | 题数 |
|----|------|------|
| backend | ✅ | 10 |
| frontend | ❌（仅加创建卡片，无独立设计） | 0 |
| infra | ✅ | 5 |
| data | ✅ | 4 |

---

## B.1 决策记录

### Backend

| G-n | 级别 | 问题 | 结论 |
|-----|------|------|------|
| G-1 | P0 | Claude CLI 路径获取 | 环境变量 `CLAUDE_CLI_PATH`，fallback 到 PATH |
| G-2 | P0 | subprocess 生命周期 | 混合模式：首次新启，后续尝试复用存活进程，超时回退新启 |
| G-3 | P0 | 终止子进程方式 | SIGTERM + 5s 超时后 SIGKILL |
| G-4 | P1 | 事件映射粒度 | 1:1 映射，前端已有增量拼接逻辑 |
| G-5 | P0 | session resume 触发 | 服务层查 AgentRuntimeSession(conversation_id, status=ACTIVE) |
| G-10 | P0 | 创建 Agent App 前后端契约 | 弹窗加 Agent 卡片 → POST /apps(mode="agent") → 跳转 /agents/{id}/configure |
| G-13 | P0 | 事件通道时序竞态 | Agent 固定用 Redis Streams + last_id="0" 回放，消除竞态 |
| G-15 | P0 | Agent 事件通道独立性 | 独立 Streams BroadcastChannel 实例，不依赖全局 PUBSUB_REDIS_CHANNEL_TYPE |
| G-17 | P1 | 创建接口路由 | 复用 POST /console/api/apps，mode="agent" |
| G-18 | P2 | API Key 管理 | 复用 Dify model provider 凭证体系，fallback 到环境变量 |

### Data

| G-n | 级别 | 问题 | 结论 |
|-----|------|------|------|
| G-6 | P0 | AgentSoulConfig 向后兼容 | 无 migration，Pydantic default_factory 自动填充 |
| G-8 | P0 | 工具调用持久化 | 复用 message_agent_thoughts 表，tool_result observation 做 32KB 截断 |
| G-12 | P1 | metadata 结构 | message_metadata 只存 usage（<1KB），tool 数据走 message_agent_thoughts |
| G-16 | P1 | Streams key 生命周期 | EXPIRE TTL 10 分钟自动过期 |

### Infra

| G-n | 级别 | 问题 | 结论 |
|-----|------|------|------|
| G-7 | P0 | Worker 优雅停止 | Graceful shutdown：SIGTERM → 停 brpop → 等待在飞 task → 超时退出 |
| G-9 | P1 | crash 后任务恢复 | 不做恢复，用户重发即可（SDK session 在 Anthropic 侧持久） |
| G-11 | P0 | 工作空间共享 | Host bind mount（./volumes/workspaces:/data/workspaces），与现有 storage 模式一致 |
| G-14 | P1 | 启动依赖检查 | 三层：启动预检 fast-fail + 心跳 key + task 级校验 |
| G-19 | P2 | Docker 镜像策略 | 共享镜像 + MODE 分支 |

---

## B.2 假设（有条件实现时列出）

无。全部 P0/P1 已回答。

---

## C. 评分

| 端 | P0 回答 | P0 跳过 | P1 回答 | P1 跳过 | 得分 | 结论 |
|----|---------|---------|---------|---------|------|------|
| backend | 7/7 | 0 | 2/2 | 0 | 100 | **可实现** |
| data | 2/2 | 0 | 2/2 | 0 | 100 | **可实现** |
| infra | 2/2 | 0 | 2/2 | 0 | 100 | **可实现** |

---

## D. 结论

**全端可实现。** 可进入 writing-plans。

关键决策对 TRD 的修订点：
1. Agent 事件通道 → 独立 Redis Streams 实例（非全局配置）
2. 工具调用持久化 → message_agent_thoughts 表 + 32KB 截断
3. API Key → 复用 model provider 凭证 + 环境变量 fallback
4. 工作空间共享 → Host bind mount
5. subprocess 生命周期 → 混合模式（短命 + 复用）
6. 创建入口 → 复用 POST /apps(mode="agent")，前端加卡片
