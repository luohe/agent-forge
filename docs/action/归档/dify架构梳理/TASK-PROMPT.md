# Dify 架构梳理 — 自动执行任务提示词

> 将此文件内容粘贴到 Claude Code 中作为 /loop 或长任务执行。
> 预计执行时间：5-8 小时。每个 Phase 完成后自动写入对应 md 文件。

---

## 任务目标

对 `/Users/xiazhiqiang14/o2o/auto-agent/source/dify` 项目进行全面架构梳理，产出 4 份文档。使用中文输出。

## 输出位置

所有产出写入 `docs/architecture/` 目录：

```
docs/architecture/
├── phase0-overview.md        # 整体架构
├── phase1-modules.md         # 功能模块（模块×层融合）
├── phase2-traces.md          # 主链路追踪
├── phase3-evaluation.md      # 架构评估
└── TASK-PROMPT.md            # 本文件
```

## 执行规则

1. **严格按 Phase 顺序执行**，每个 Phase 完成后将产出写入对应文件
2. **不要问我问题**，遇到不确定的信息标注 `[待确认]` 继续推进
3. **精确到文件路径和函数名**，不要泛泛而谈
4. **用 Mermaid 画图**，文字描述 + 图形并存
5. **每个 Phase 开始前先在文件头写入进度标记**：`<!-- STATUS: IN_PROGRESS -->`，完成后改为 `<!-- STATUS: DONE -->`
6. 大量使用并行 Agent 加速探索，每个模块/链路可独立派 Agent

---

## Phase 0: 整体架构

**产出文件：** `phase0-overview.md`

### 分析步骤

1. 读取项目根目录结构，识别所有一级目录
2. 读取 `docker/docker-compose.yaml` 和 `docker/docker-compose.middleware.yaml`，理解服务编排
3. 读取各服务入口文件：
   - `api/app.py` 或 `api/__init__.py`（Flask 入口）
   - `api/celery_app.py` 或类似（Worker 入口）
   - `web/package.json`（前端框架）
   - `dify-agent/src/`（Agent V2 入口）
   - `dify-agent-runtime/`（Runtime 入口）
4. 读取 `docker/envs/` 下的环境变量模板

### 产出结构

```markdown
<!-- STATUS: DONE/IN_PROGRESS -->
# Dify 整体架构

## 1. 一级目录职责
| 目录 | 语言/框架 | 职责 | 独立进程? | 入口文件 |
|------|-----------|------|-----------|----------|

## 2. 服务拓扑图

### 文字描述
（各服务的连接关系）

### Mermaid 图
（graph TD 格式的服务关系图）

## 3. 技术栈清单
| 层 | 选型 | 版本（从 package.json/pyproject.toml 读取）| 用途 |
|----|------|------|------|

## 4. Docker Compose 编排
### 服务列表
| 服务名 | 镜像/构建 | 依赖 | 端口 | 说明 |
|--------|-----------|------|------|------|

### 启动顺序
（depends_on 推导）

## 5. 核心通信总览
| 从 | 到 | 方式 | 协议/格式 | 场景 |
|----|---|------|-----------|------|
| Browser | Web (Next.js) | HTTP | — | 页面渲染 |
| Web | API | HTTP + SSE | REST JSON + EventStream | 管理+对话 |
| API | PostgreSQL | TCP | SQL (SQLAlchemy) | 持久化 |
| API | Redis | TCP | Redis Protocol | 缓存/队列/锁 |
| API → Worker | Celery Queue | Redis Broker | JSON Task | 异步任务 |
| API → Plugin Daemon | ? | ? | ? | 插件调用 |
| API → dify-agent | ? | ? | ? | Agent V2 |
| API → Vector DB | TCP/HTTP | 各 DB 协议 | 向量存储检索 |
| API → LLM Provider | HTTPS | 各 Provider SDK | 模型调用 |
（以上为猜测模板，实际从代码中读取确认）

## 6. 核心扩展点总览
| 扩展点 | 代码位置 | 扩展方式 | 当前适配器数量 | 示例 |
|--------|----------|----------|--------------|------|
| 模型 Provider | api/core/model_runtime/ 或 plugin 方式 | ? | ? | OpenAI/Anthropic |
| 向量数据库 | api/core/rag/datasource/ | 适配器 | ? | Qdrant/Weaviate |
| 存储后端 | api/storage/ 或 extensions/ | ? | ? | S3/本地 |
| 工具 | api/core/tools/ | ? | ? | 搜索/计算 |
| 插件 | Plugin Daemon | ? | ? | — |
```

---

## Phase 1: 功能模块（模块×层融合）

**产出文件：** `phase1-modules.md`

### 模块清单（9 个，按此顺序梳理）

1. **应用管理** — 入口：`api/controllers/console/app/`, `api/core/app/`, `web/app/components/app/`
2. **知识库** — 入口：`api/controllers/console/datasets/`, `api/core/rag/`, `web/app/components/datasets/`
3. **模型管理** — 入口：`api/core/model_runtime/`, `api/controllers/console/` 中模型相关
4. **工具系统** — 入口：`api/core/tools/`, `web/app/components/tools/`
5. **插件系统** — 入口：`api/core/plugin/`, `web/app/components/plugins/`
6. **MCP 集成** — 入口：`api/core/mcp/`, `api/controllers/mcp/`
7. **多租户与权限** — 入口：`api/core/rbac/`, `api/models/account.py`, `api/controllers/console/auth/`
8. **监控与日志** — 入口：`api/core/ops/`, `api/core/telemetry/`
9. **定时任务** — 入口：`api/schedule/`, `api/tasks/`

### 每个模块的分析步骤

对每个模块执行以下操作：

1. **找入口**：从 Controller 开始，grep 相关路由注册
2. **向下追踪**：Controller → Service → Core，记录调用链
3. **找数据表**：在 `api/models/` 中 grep 相关 Model 类
4. **找异步任务**：在 `api/tasks/` 中 grep 相关 Task
5. **找前端对应**：在 `web/app/` 和 `web/service/` 中找对应页面和请求封装
6. **找通信**：标注本模块涉及的跨进程/跨模块调用
7. **找扩展点**：标注本模块提供的可插拔/可替换设计

### 每个模块的产出模板

```markdown
## {序号}. {模块名}（{英文名}）

### 功能边界
- 包含：...
- 不包含：...

### 文件索引
| 层 | 路径 | 核心类/函数 | 说明 |
|----|------|------------|------|
| Controller | | | |
| Service | | | |
| Core | | | |
| Task | | | |
| Model | | | |
| 前端页面 | | | |
| 前端组件 | | | |
| 前端请求 | | | |

### 核心数据表
| 表名 | Model 类 | 用途 | 关键字段 |
|------|----------|------|----------|

### 通信
| 从 → 到 | 方式 | 数据格式 | 场景 |
|----------|------|----------|------|

### 扩展点
| 扩展点 | 代码位置 | 扩展方式 | 当前适配器 |
|--------|----------|----------|-----------|

### 模块间依赖
→ 依赖：...
← 被依赖：...
```

### 跨模块公共视图（模块梳理完后产出）

**追加在 phase1-modules.md 末尾：**

#### A. 前端路由 + 状态管理总图

分析步骤：
1. 读取 `web/app/` 下所有路由目录（Next.js App Router）
2. 在 `web/app/components/` 和 `web/` 根目录 grep `createContext|useContext|zustand|create\(|swr`
3. 读取 `web/service/` 目录，梳理 API 请求封装方式
4. 读取认证相关：token 注入、刷新机制

产出：
```markdown
## 跨模块视图 A：前端架构

### 路由分组
| 路由组 | 路径 | 布局 | 包含页面 |
|--------|------|------|----------|

### 状态管理
| 方案 | 使用位置 | 职责 |
|------|----------|------|

### 请求层封装
- 基础封装方式
- 认证 Token 注入
- SSE/WebSocket 流式处理
- 错误处理统一方式
```

#### B. 数据表 ER 关系总图

分析步骤：
1. 读取 `api/models/` 下所有文件
2. 提取所有 Model 类及其外键关系
3. 按业务域分组

产出：
```markdown
## 跨模块视图 B：数据层

### 核心表分组
| 分组 | 表 | 关键外键 |
|------|---|----------|

### ER 关系图（Mermaid erDiagram）

### 迁移管理
- 使用什么工具（Alembic?）
- migration 文件位置
```

#### C. 异步基础设施总图

分析步骤：
1. 读取 `api/tasks/` 所有任务文件
2. 在代码中 grep `celery|@shared_task|@celery_app.task`
3. grep Redis 使用：`redis|RedisClient|cache`
4. 读取 `api/schedule/` 定时任务注册

产出：
```markdown
## 跨模块视图 C：异步基础设施

### Celery 队列
| 队列名 | 任务 | 消费者 | 说明 |
|--------|------|--------|------|

### Redis 用途
| 用途 | Key 模式/说明 | 模块 |
|------|--------------|------|
| Celery Broker | — | 全局 |
| 缓存 | | |
| 分布式锁 | | |
| 限流 | | |
| Pub/Sub | | |
| 会话状态 | | |

### 定时任务
| 任务名 | 周期 | 说明 |
|--------|------|------|
```

---

## Phase 2: 主链路追踪（5 条）

**产出文件：** `phase2-traces.md`

### 链路清单

| # | 链路 | 入口提示 |
|---|------|----------|
| 1 | Chat 对话（含 Agent 循环） | `api/controllers/*/chat*.py` → `api/core/app/` |
| 2 | 文档上传 → 向量化 | `api/controllers/console/datasets/` → `api/tasks/` |
| 3 | Workflow 执行 | `api/controllers/*/workflow*.py` → `api/core/workflow/` |
| 4 | 工具调用（含 Plugin + MCP） | `api/core/tools/` → `api/core/plugin/` → `api/core/mcp/` |
| 5 | Agent V2（dify-agent） | `dify-agent/src/` → `dify-agent-runtime/` |

### 每条链路的分析步骤

1. **找前端入口**：在 `web/service/` 中找对应 API 调用函数
2. **找 Controller**：对应的路由处理函数
3. **逐层追踪**：从 Controller 向下，read 每一层的调用，记录文件+函数
4. **标注分支**：if/else、策略选择、模式切换的分叉点
5. **标注通信穿越**：每次跨进程/跨模块的调用
6. **画序列图**：Mermaid sequence diagram

### 每条链路的产出模板

```markdown
## 链路 {#}: {链路名}

### 触发条件
（用户什么操作触发）

### 序列图
（Mermaid sequenceDiagram）

### 关键文件 + 函数
| 步骤 | 文件 | 函数/类 | 说明 |
|------|------|---------|------|

### 通信穿越
| 从 → 到 | 方式 | 数据格式 | 说明 |
|----------|------|----------|------|

### 关键分支
- 分支1：在 `文件:行号` 处，条件是 ...，走 A 或 B
- 分支2：...

### 异常处理
- 场景1 → 处理方式
- 场景2 → 处理方式

### ⚠️ 与 Phase 1 静态分析的差异（如有）
- ...
```

---

## Phase 3: 架构评估

**产出文件：** `phase3-evaluation.md`

### 分析步骤

1. 回顾 Phase 0/1/2 的产出
2. 对每个模块评估复杂度和设计质量
3. 提取对 AgentForge 有价值的设计模式
4. 标注架构风险

### 产出结构

```markdown
# Dify 架构评估

## 1. 模块复杂度排名
| 模块 | 对外接口数 | 内部文件数 | 扩展点数 | 跨模块依赖数 | 综合复杂度 |
|------|-----------|-----------|----------|-------------|-----------|

## 2. 设计亮点（可复用模式）
### 亮点 1: ...
- 代码位置：
- 设计思路：
- 对 AgentForge 的启示：

### 亮点 2: ...
（...）

## 3. 架构风险 / 技术债
| # | 风险 | 位置 | 影响 | 严重度 |
|---|------|------|------|--------|

## 4. 对 AgentForge 的映射
| Dify 模块 | AgentForge 对应模块 | 可复用程度 | 需改进的点 |
|-----------|-------------------|-----------|-----------|
| 应用管理 | Agent SDK 运行时 | 中 | ... |
| 知识库 | Skills/Memory | 高 | ... |
| 模型管理 | — (用 SDK 原生) | 低 | — |
| 工具系统 | MCP 外部工具连接 | 高 | ... |
| 插件系统 | Plugins + Marketplace | 高 | ... |
| MCP 集成 | MCP 模块 | 直接复用 | ... |
| 多租户 | 租户隔离 | 中 | ... |
| 编排引擎 | Agent Teams + 动态工作流 | 高 | ... |
| 定时任务 | bull-mq 调度 | 中 | 技术栈不同 |

## 5. 关键架构决策记录
| 决策 | Dify 的选择 | 推测原因 | AgentForge 是否沿用 |
|------|------------|----------|-------------------|
```

---

## 执行策略

### 并行化建议

- Phase 0：单线程即可，读几个关键文件
- Phase 1：可并行 — 每 2-3 个模块派一组 Agent 同时探索
- Phase 2：可并行 — 5 条链路各派一个 Agent 独立追踪
- Phase 3：依赖前面所有产出，必须串行

### 文件读取优先级

当分析某个模块/链路时，优先读取：
1. `__init__.py` / `index.ts` — 了解导出和公开接口
2. Controller/路由文件 — 了解对外接口
3. Service 文件 — 了解业务编排
4. Model 文件 — 了解数据结构
5. Core 文件 — 了解核心逻辑

### 不确定时的处理

- 通信协议不确定 → 标注 `[待确认: 可能是 HTTP/gRPC/...]`
- 文件找不到 → 标注 `[未找到: 预期在 xxx 但不存在]`
- 逻辑复杂无法完全追踪 → 标注 `[深度有限: 仅追踪到 xxx 层]`
- 多个可能的路径 → 都列出，标注 `[多路径: 取决于 xxx 条件]`

### 质量检查

每个 Phase 完成后，自检：
- [ ] 所有文件路径是否真实存在（用 ls/find 验证）
- [ ] Mermaid 图语法是否正确
- [ ] 表格是否完整（无空列）
- [ ] 模块间依赖是否双向标注（A 依赖 B，则 B 被 A 依赖也要写）
