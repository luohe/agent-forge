# 运行模块 — 会话启动与自动调度

运行层解决两个核心问题：如何精确控制每次 Agent 会话的行为边界（模型选择、权限等级、资源预算），以及如何让 Agent 超越单次对话按时间维度自动重复执行任务。

---

## 1. 会话启动配置（CLI Flags）

控制每次 Agent 会话的运行时行为，是将所有配置模块激活的入口钥匙。

### 1.1 核心能力

| 能力域 | 说明 | SDK 对应参数 |
|--------|------|-------------|
| 权限模式 | 六级自主权控制 | `permission_mode`: `default` / `acceptEdits` / `plan` / `dontAsk` / `bypassPermissions` / `auto` |
| 模型选择 | 推理能力与成本取舍 | `model`: opus / sonnet / haiku |
| 推理努力度 | 控制思考深度 | `effort`: low / medium / high |
| 预算控制 | 防止意外消耗 | `max_budget_usd`、`max_turns`、`task_budget` |
| 交互模式 | REPL 对话 vs 脚本化调用 | 非交互模式不等待 HITL 确认 |
| 会话生命周期 | 继续、恢复、命名、分叉历史会话 | 会话 ID 续接机制 |

### 1.2 平台映射

#### 前端配置面板

- **模型与推理深度**：下拉框选择 opus/sonnet/haiku + effort 级别滑块
- **权限模式**：单选组件，管理员可通过 RBAC 锁定租户最高可选等级
- **预算/轮次**：数值输入 + 滑块，`max_budget_usd` 和 `max_turns` 双重上限
- **分层展示**：常用配置平铺，高级配置折叠
- **预设模板**：快捷入口允许保存和加载常用参数组合

#### 后端实现

| 组件 | 路径 | 职责 |
|------|------|------|
| 会话创建 API | `controllers/console/` + `controllers/service_api/` | 接收启动参数 |
| SSE 流式输出 | `Response(mimetype="text/event-stream")` | Agent 消息实时推送 |
| 租户边界 | `tenant_id` 贯穿 controller → service → task | 确保会话归属 |
| 配置校验 | Pydantic v2 request models | 参数合法性验证 |

### 1.3 与现有系统关系

| 现有系统 | 关系 |
|----------|------|
| Dify App 配置 | 会话启动配置是 App 级参数的运行时覆盖层 |
| RBAC 权限 | `permission_mode` 上限由租户管理员设定 |
| 模型额度管理 | `max_budget_usd` 与租户级 billing quota 联动 |
| SSE Streaming | 复用现有 `text/event-stream` 响应模式 |

### 1.4 市场化

低。启动配置是运行时参数，但常用参数组合预设（如"代码审查模式"、"快速问答模式"）可作为辅助品类分享。

---

## 2. 定时任务调度（Scheduled Tasks）

让 Agent 按时间规则自动重复执行任务，基于 Celery Beat + 分批轮询架构。

### 2.1 核心能力

| 能力 | 说明 | 实现机制 |
|------|------|----------|
| Cron 定时触发 | 标准 cron 五字段表达式 + 时区支持 | `WorkflowSchedulePlan.cron_expression` + `timezone` |
| 可视化时间配置 | hourly/daily/weekly/monthly 转 cron | `ScheduleService.visual_to_cron()` |
| 分批轮询调度 | Beat 每分钟触发 poller，批量取到期任务并行派发 | `poll_workflow_schedules` → `group().apply_async()` |
| 熔断保护 | 单 tick 最大派发数限制 | `WORKFLOW_SCHEDULE_MAX_DISPATCH_PER_TICK` |
| 锁竞争安全 | 防止多 worker 重复执行 | `SELECT ... FOR UPDATE SKIP LOCKED` |
| CRUD 生命周期 | 创建/更新/删除/启用/禁用 | `ScheduleService` + `AppTrigger.status` |
| 租户隔离执行 | 以租户 owner/admin 身份执行 | `ScheduleService.get_tenant_owner()` |

### 2.2 平台映射

#### 数据模型

```
WorkflowSchedulePlan（定时计划）
├── app_id          → 绑定 App
├── tenant_id       → 租户隔离
├── cron_expression → 调度表达式
├── timezone        → 时区
└── next_run_at     → 下次执行时间

AppTrigger（触发器开关）
├── trigger_type    → webhook / schedule / plugin
├── status          → enabled / disabled / unauthorized / error
└── node_id         → 关联 WorkflowSchedulePlan

WorkflowTriggerLog（执行日志）
├── trigger_type / trigger_data / inputs / outputs
├── status / error / elapsed_time / total_tokens
└── celery_task_id / retry_count
```

#### Celery 调度架构

```
┌─────────────────────────────────────────────────────────┐
│  worker_beat 容器 (MODE=beat)                            │
│  Celery Beat 进程                                        │
│  ├── poll_workflow_schedules   每1分钟                    │
│  ├── trigger_provider_refresh  每1分钟                    │
│  ├── clean_messages            每天凌晨4点               │
│  ├── check_upgradable_plugin   每15分钟                  │
│  └── ... 共 12+ 定时任务                                 │
└────────────────────────┬────────────────────────────────┘
                         │ 按 crontab/timedelta 触发
                         ▼
┌─────────────────────────────────────────────────────────┐
│  Redis Broker（队列路由）                                │
└────────────────────────┬────────────────────────────────┘
                         │ worker 消费
                         ▼
┌─────────────────────────────────────────────────────────┐
│  worker 容器 (MODE=worker)                               │
│  poll_workflow_schedules:                                │
│   1. SELECT WHERE next_run_at <= NOW() FOR UPDATE       │
│      SKIP LOCKED                                        │
│   2. 计算 next_run_at, UPDATE                           │
│   3. group(run_schedule_trigger.s(id)...).apply_async() │
└─────────────────────────────────────────────────────────┘
```

#### 关键配置项

| 配置项 | 默认值 | 说明 |
|--------|--------|------|
| `ENABLE_WORKFLOW_SCHEDULE_POLLER_TASK` | `true` | 启用定时调度轮询 |
| `WORKFLOW_SCHEDULE_POLLER_INTERVAL` | 1 分钟 | 轮询间隔 |
| `WORKFLOW_SCHEDULE_POLLER_BATCH_SIZE` | 100 | 每批最大取出数 |
| `WORKFLOW_SCHEDULE_MAX_DISPATCH_PER_TICK` | 0（无限） | 熔断阈值 |

#### 前端交互

- **任务管理面板**：`AppTrigger` 列表按 `trigger_type` 分栏
- **创建向导**：视觉模式（频率下拉 + 时间选择器）或 cron 直接输入
- **执行日志流**：`WorkflowTriggerLog` 分页展示
- **启用/禁用开关**：修改 `AppTrigger.status` 即生效

### 2.3 与现有系统关系

| 现有组件 | 角色 | 路径 |
|----------|------|------|
| Celery Beat | 全局定时触发器 | `docker-compose.yaml` → `worker_beat` 容器 |
| Celery Worker | 任务执行器 | `docker-compose.yaml` → `worker` 容器 |
| `ext_celery.py` | Beat schedule 注册 | `api/extensions/ext_celery.py` |
| `schedule/` 目录 | 定时任务实现 | `api/schedule/*.py`（12+ 文件） |
| `ScheduleService` | 定时计划 CRUD | `api/services/trigger/schedule_service.py` |
| `WorkflowSchedulePlan` | 计划持久化 | `api/models/trigger.py` |
| Trigger Controller | Webhook/Plugin 入口 | `api/controllers/trigger/` Blueprint |

### 2.4 AgentForge 演进方向

架构基座（Celery Beat + PostgreSQL + Redis）保持不变，变化集中在执行层：

| 当前状态 | AgentForge 目标 |
|----------|----------------|
| `run_schedule_trigger` 执行工作流节点 | 定时唤起 Claude Agent Session |
| 固定 cron 表达式 | 增加 AI 自适应轮询（Agent 自主决定间隔） |
| 7 天本地限制 | 云端持久化定时（Beat + DB 无上限） |
| 工作流 trigger 日志 | Agent Session 级 audit log |

### 2.5 市场化

低。定时任务是运行时调度机制，但定时任务模板（如"每日代码审查"、"每周安全扫描"）可作为 Agent Skill 附属分享。
