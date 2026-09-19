> 状态: 新建 | 严重度: 中 | 日期: 2026-09-19

# 部分新增及存量 API 可能未遵守所属 Dify 接口面的协议规范

## 关联

- 协议规范: [API Schema Guide](../../../../api/controllers/API_SCHEMA_GUIDE.md)
- 后端常驻规则: [API Agent Guide](../../../../api/AGENTS.md)
- 前端常驻规则: [Web Agent Guide](../../../../web/AGENTS.md)
- 接口契约目录规则: [接口与数据契约工作指令](../05-接口与数据契约/CLAUDE.md)
- 首次发现于需求: [Agent 聊天附件接口契约](../05-接口与数据契约/agent-chat-attachments-api.md)
- 相关代码位置: `api/controllers/console/agent/preview_sessions.py`、`api/controllers/web/agent_sessions.py`、`web/features/agent-v2/agent-detail/configure/components/preview/session-transport.ts`

## 现象

在 Agent 聊天附件接口审计中，已确认部分新增 Console/Web API 与原 Dify 所属接口面的协议约定不一致，例如：

1. 附件内容读取的下游 404、413、415、422 未在控制器边界完整转换，可能落入通用异常处理并返回 500。
2. 相同的附件过大场景可能返回 `message_too_large`、`workspace_operation_too_large` 或 `attachment_too_large`，错误码与错误描述不稳定。
3. 缺少文件、多文件和空 filename 的处理没有完全复用原 Dify 文件上传协议。
4. 新增前端附件请求直接使用原生 `fetch`，绕过 Console token 刷新与请求重放、WebApp 登录恢复及统一结构化错误处理。
5. 新增接口的请求、查询、响应和二进制响应未完整进入 OpenAPI/schema 生成链，运行时契约与生成客户端无法保持同源。
6. 前端把后端 `{code, message, status}` 错误压缩为 HTTP status 文本，调用方无法按稳定错误码处理。

以上问题已在聊天附件接口中定位；其他新增及存量接口是否存在同类偏差尚未统一排查，不能据此断言所有接口均受影响。

## 后续修复清单（排除聊天附件）

| 优先级 | 问题 | 状态 |
|---|---|---|
| P0 | Session/HITL/Runtime Control 请求、响应 Schema 缺失，生成契约出现 `body?: never` 和未知响应类型 | 待修复 |
| P0 | Session 创建实际返回 201，但生成契约声明为 200 | 待修复 |
| P0 | SSE Runtime 异常静默断流，没有明确错误终止事件 | 待修复 |
| P0 | Session 历史分页与 SSE 衔接缺陷 | 已提取为独立缺陷：[agent-session-history-stream-consistency](./agent-session-history-stream-consistency.md) |
| P0 | Preview Session ownership 当前为空实现，归属检查实际直接放行 | 待详细确认隔离规则后修复 |
| P0 | Agent Roster、Composer、Publish、Session、Workspace 的资源级 RBAC 不一致 | 待详细确认权限规则后修复 |
| P1 | Session 非流式接口仍使用手写 DTO/REST 调用，未迁移到生成客户端 | 待修复 |
| P1 | Session 列表无分页，返回无上限裸数组 | 待修复 |
| P1 | Session 初始化、列表错误被吞掉或降级为 `unavailable` | 待修复 |
| P1 | Workspace Preview 调用复用 Web API 的生成 DTO | 待修复 |
| P1 | Workspace 上传未拒绝多文件，媒体类型约束不明确 | 待修复 |
| P2 | Roster 的 `sort_by` 参数未生效 | 待修复 |
| P2 | Console OpenAPI Markdown 未包含近期新增接口 | 待修复 |
| P2 | Composer/Publish 数据已提交后，异步任务排队失败仍返回 500 | 待修复 |

其中 ownership 和 RBAC 两项先保留在清单中；后续确认 Session 隔离粒度、Agent 可见范围和编辑权限模型后，再细化验收标准与修复方案。

## 根因（部分已确认，其余待核实）

### 已确认

- 历史 Console、Web、Service API 与 `/openapi/v1` 是不同协议面，过去缺少一份明确区分适用范围的统一代码邻近规范，开发时容易混用或自行定义 wire contract。
- 部分 feature 直接拥有 HTTP transport，绕过了 Web 统一请求层的认证恢复和错误处理能力。
- 部分新增 controller 只实现运行时路由，没有同步注册 Pydantic 请求/响应模型及 Swagger/OpenAPI schema。
- 领域或下游错误跨 gateway、service、controller 传播时，缺少完整且稳定的异常翻译，预期业务错误可能退化为 500。

### 待核实

- Console、Web、Service API 的其他新增接口中，是否还存在状态码、错误体、分页、认证主体、字段命名、SSE、上传下载或 schema 生成不一致。
- 是否有历史接口在迁移到 Pydantic 或生成客户端时无意改变了原 wire contract。
- 是否有前端模块直接使用原生 `fetch` 或手写 REST helper，从而绕过统一认证与错误语义。
- 是否存在 Console/Web/Service controller 误用 `/openapi/v1` 专属 DTO、错误、装饰器或分页协议。

## 影响面

- **爆炸半径：** 潜在覆盖 Console、Web、Service API 及其前端、SDK、API Key 调用方；当前明确影响 Agent 聊天附件链路。
- **功能影响：** 客户端可能收到错误状态码、无法识别稳定错误码、认证过期后无法恢复，或因生成 contract 缺失而依赖手写 DTO。
- **维护影响：** 同类接口可能形成多个错误码、分页结构或 transport 实现，增加后续兼容和迁移成本。
- **安全与多租户：** 当前已确认项未证明存在跨租户越权；但后续审计必须检查每个 surface 的认证主体、tenant/App/EndUser 来源和资源隐藏语义。
- **数据影响：** 当前未发现数据损坏；错误状态和重试语义不稳定可能导致调用方错误重试或错误提示。

## 处置

### 已完成的预防措施

- 已在 `api/controllers/API_SCHEMA_GUIDE.md` 记录原 Dify Console/Web/Service 协议基线和兼容性检查清单。
- 已在 `api/AGENTS.md` 强制 API 开发先声明所属 surface，并隔离 `/openapi/v1` 专属协议。
- 已新增 `api/controllers/openapi/AGENTS.md`，限制 OpenAPI v1 wire contract 向历史接口面扩散。
- 已在 `web/AGENTS.md` 禁止 feature-local 原生 `fetch` 绕过统一认证恢复与结构化错误处理。
- 已在 `05-接口与数据契约/CLAUDE.md` 强制接口契约声明 surface、认证、请求、响应、错误和兼容策略。

### 后续统一排查

1. 建立接口清单，按以下 surface 分批审计：
   - Console：`api/controllers/console/**`
   - Web：`api/controllers/web/**`
   - Service：`api/controllers/service_api/**`
   - OpenAPI v1：`api/controllers/openapi/**`，仅检查其自身专属契约，不用其规范反向要求前三类接口。
2. 每个接口至少核对：
   - 路径与 HTTP method；
   - 认证主体及 tenant/App/user owner chain；
   - 请求字段、默认值、未知字段行为；
   - 成功响应、媒体类型和状态码；
   - `{code, message, status}` 或所属 surface 的既有错误协议；
   - 页码/游标分页；
   - SSE 事件、心跳、终态和流内错误；
   - multipart、上传、下载和二进制响应；
   - Pydantic 运行时模型、Swagger/OpenAPI 和生成客户端是否同源；
   - 前端是否通过统一 transport 并保留结构化错误。
3. 排查结果按“明确违规、历史兼容例外、合理的 surface 专属契约、无法判定”分类，避免把风格差异误报为 bug。
4. 对确认问题按影响面拆分修复任务；涉及 breaking change 的接口必须版本化或补充 ADR 和迁移方案。
5. 增加跨 surface 静态/契约门禁，至少防止历史 controller 依赖 `/openapi/v1` 专属 `@accepts`、`@returns`、`ErrorBody`、`OpenApiError` 或 `PaginationEnvelope`。
6. 为四份独立 OpenAPI spec 建立回归检查，并对关键接口补充 controller、错误映射、认证和客户端恢复测试。

## 完成标准

- [ ] Console、Web、Service API 已按目录完成全量或明确范围的接口清单审计。
- [ ] 每个发现项都有代码位置、复现条件、协议依据和严重度，且区分历史兼容例外。
- [ ] 高、中严重度问题已拆分修复并关联 commit/PR；暂缓项有明确 owner 和原因。
- [ ] 四个 API surface 的 wire contract 未发生无意交叉依赖。
- [ ] 新增 API 的运行时模型、OpenAPI/schema 和客户端契约保持一致。
- [ ] 前端新增调用不绕过统一认证恢复与结构化错误处理。
- [ ] 关键协议约束已有自动化回归或静态边界检查。
