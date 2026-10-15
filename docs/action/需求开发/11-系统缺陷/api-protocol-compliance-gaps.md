> 状态: 已确认 | 严重度: 中 | 日期: 2026-09-19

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

聊天附件的上传和内容读取已按所属接口面补齐状态码、错误体和 schema，不再列入下面的修复批次。2026-10-14 复核范围是 Agent 会话、工作区和花名册，不是 Console / Web / Service 全量接口。

## 2026-10-14 复核：仍不符合所属接口面协议

同一动作在 Console（`/console/api`）和 Web（`/api`）上成对出现。下表「Console」列省略前缀 `/agent/{agent_id}/preview`，「Web」列省略前缀 `/agent`。

| # | 接口 | 面 | 规范要求 | 当前不符 | 批次 |
|---|---|---|---|---|---|
| 1 | `POST .../sessions` | Console | 创建资源返回 201，响应模型进入生成契约 | 运行时 201 `{session_id}`；契约写成 200 未知对象 | 1 |
| 2 | `POST /sessions` | Web | 同上 | 运行时 201，且整包倒出 `SessionSummary`（含 `config_identity`）；契约是 200 未知对象 | 1 登记，2 收口字段 |
| 3 | `GET .../sessions` | Console | 列表用 `data` 包装和分页 | 无上限裸数组 `{session_id, title, updated_at}` | 3 |
| 4 | `GET /sessions` | Web | 同上 | 同上 | 3 |
| 5 | `GET .../sessions/{session_id}` | Console | 详情有固定响应模型；历史有界分页 | `messages` 是开放字典；一次返回全部历史 | 1 登记，3 分页 |
| 6 | `GET /sessions/{session_id}` | Web | 同上 | 比 Console 多 `config_identity` | 2 去掉内部字段，3 分页 |
| 7 | `GET .../events` | Console | 流建立后的失败用终止事件表达 | 生成器只在 `finally` 关闭订阅，中途异常直接断流 | 4 |
| 8 | `GET /sessions/{session_id}/events` | Web | 同上 | 同上 | 4 |
| 9 | `POST .../stop` | Console | 与 Web 同一请求/响应模型 | 入参只有 `client_message_id: string`；响应只有 `{accepted}` | 2 |
| 10 | `POST /sessions/{session_id}/stop` | Web | 同上 | 入参多 `run_id`；响应是完整 `CommandAck` | 2 |
| 11 | `POST .../interactions/{request_id}/resolve` | 两面 | 请求枚举和响应模型入库 | `kind` / `behavior` 是自由字符串；成功体原样转发 Runner | 2 |
| 12 | `POST .../runtime/permission-mode` | 两面 | 响应模型入库 | 成功体 `{accepted}` 未建模。`mode` 取值保持 SDK 驼峰，见「不改」 | 1 |
| 13 | `POST .../runtime/model` | 两面 | 同上 | 成功体 `{accepted}` 未建模 | 1 |
| 14 | `POST .../sessions/files` | Console | 上传协议与正式附件一致 | 响应是 `{path, name, size}`，状态码 200 | 4 |
| 15 | 会话非流式前端调用 | 两面 | 走生成客户端，保留 `{code, message, status}` | 带 `code` 的失败已经保留。没有 `code` 的命令失败才收成 `unavailable`，控件不看这个码 | 不改 |
| 16 | 预览工作区前端类型 | Console | 使用 Console 生成类型 | `workspace-files` 类型取自 Web 契约 | 1 |
| 17 | `POST .../workspace/upload` | 两面 | 多文件、缺文件返回稳定错误码 | 多余文件被丢掉；缺文件是 Werkzeug `BadRequest` | 1 |
| 18 | `GET /agent` 的 `sort_by` | Console | 查询参数与排序结果一致 | 前端传 `last_modified` / `recently_created` / `earliest_created`，后端始终 `updated_at` 降序 | 1 |
| 19 | Console OpenAPI Markdown | Console | 与生成契约同源 | `console-openapi.md` 没有 `preview/sessions` 和 `preview/workspace` | 1 |
| 20 | `PUT /agent/{agent_id}/composer` | Console | 写库成功后的排队失败不能变成 500 | 排队失败记日志，仍返回当前成功体。2026-10-15 停 Redis 保存仍为 200，Redis 恢复后重建成功 | 2 已验收 |
| 21 | `POST /agent/{agent_id}/publish` | Console | 同上 | 与保存同一条排队失败处理 | 2 已验收 |
| 22 | 会话归属 | 两面 | 从认证主体推导归属 | `PreviewAppScopedSessionOwnership.require` 不核对调用人 | 4 |
| 23 | 花名册 / 配置 / 发布 / 会话 / 工作区权限装饰器 | Console | 同一资源的权限装饰器一致 | 创建和删除有资源级 RBAC；保存和发布只有编辑权限；会话和工作区只有登录 | 4 |
| 24 | 历史消息分页与 SSE 水位 | 两面 | 有界分页，断线能衔接 | 已提取为 [agent-session-history-stream-consistency](./agent-session-history-stream-consistency.md) | 4 |

## 2026-10-14 复核：入参和响应结构

字段名大多已是 `snake_case`。下面是结构本身不符合 Dify 常见约定的地方。

| 接口 | 入参结构 | 响应结构 | 不符点 | 批次 |
|---|---|---|---|---|
| Console 创建会话 | 无请求体 | 只有 `{session_id}` | 与 Web 不是同一个结构 | 不改 |
| Web 创建会话 | 无请求体 | `session_id`、`title`、`status`，外加 `config_identity` | 内部配置身份露出给调用方。本仓库前端不读，收窄会改掉已发布响应 | 不改 |
| 两个会话列表 | 无分页参数 | 裸数组 | 没有 `data` / `has_more` / `limit`。`updated_at` 是 SDK `last_modified`，会话列表按毫秒分组 | 3 |
| Console 会话详情 | 无 | `{session_id, instance_status, messages}` | `messages` 未收成消息 DTO | 1 登记，3 分页 |
| Web 会话详情 | 无 | 同上，再加 `config_identity` | 比 Console 多内部字段。本仓库前端不读 | 不改 |
| 消息元素 | — | `id`、`role`、`content`、`created_at`、`run_id`，以及开放的 `tool_events`、`attachments`、`info` | `info` 原样携带 SDK 字段，这是当前投影约定，不在这四批里改成封闭模型 | 不改 |
| Console 停止 | `{client_message_id: string}` | `{accepted}` | 停止按钮传空字符串。收成 UUID 会把停止拒掉 | 不改 |
| Web 停止 | `{client_message_id, run_id?}` | `{accepted, session_id, client_message_id, run_id}` | 与 Console 入参、响应都不同。当前停止不读响应 | 不改 |
| 审批回传 | `kind`、`behavior` 自由字符串；`updated_input` 无类型对象 | `{accepted, request_id}` | 种类还会增加，接口保持字符串 | 不改 |
| 权限模式 / 切换模型 | `{client_request_id, mode\|model}` | `{accepted}` | 成功体未建模。`acceptEdits`、`bypassPermissions` 是 Claude SDK 取值 | 1 登记；取值不改 |
| 事件流 | 无 | `data: {json}`，`event` 在 JSON 内 | 帧格式符合 Dify。`payload` 先铺开再覆盖信封，字段集合不封闭 | 4 补错误终止事件；不封闭 payload |
| 旧文件上传 | 只取表单 `file` | `{path, name, size}`，`path` 带 `workspace/` 前缀，200 | 与附件上传的 `{upload_id, name, media_type, size, expires_at}` 不同 | 4 |
| 工作区目录列表 | `path`、`cursor`、`limit` | `{path, entries, next_cursor, truncated}` | 本仓库浏览器已经按这套字段翻页。改成 `data` / `has_more` 会打断文件树。登记为该接口自己的游标契约 | 1 登记，不改字段名 |
| 工作区 `mtime` | — | 字段名 `mtime`，值是 `st_mtime_ns` | 名字像秒，值是纳秒。界面目前不把它当日期显示 | 3 |
| `GET /agent` | `sort_by` 无枚举 | `{data, has_more, limit, page}`，无 `total` | 排序已在批次 1 生效。现有列表不读 `total` | 1 已落地；`total` 不改 |

有意保留、不放进修复批次：

- `PUT /agent/{agent_id}/composer` 的请求把 `agent_soul` 收成开放对象，响应是 `AgentSoulConfig`。结构校验在服务内，失败保持业务 422。收成入口模型会把失败变成普通 400。
- 权限模式取值保持 SDK 的驼峰写法。改成 `snake_case` 会和 Runner / Claude SDK 断开。
- 审批回传的 `kind`、`behavior` 保持字符串。种类还会增加，收成枚举会把还没列进去的回传拒掉。

## 修复批次

按改动面和是否打断现有调用排序。前一批的生成契约是后一批的基础。每一批都要同时改 Console 与 Web，并补对应测试。

### 批次 1：补登记，不改已经在用的 JSON

难度低。运行时成功体保持现状，只让模型和生成契约跟上，并修几个局部行为。

代码已落地，待验收（2026-10-14）。会话成功 JSON 未改，只补了请求/响应模型和 201 契约。工作区列表字段名未改。上传缺文件、多文件、缺 `parent_path` 改为稳定错误体。花名册 `sort_by` 已按三个取值排序，未知值返回 400 `invalid_param`。Console / Web OpenAPI Markdown 和 `@dify/contracts` 已按当前代码重新生成。

- 为会话创建、列表、详情、停止、审批、权限模式、切换模型、事件流登记请求/响应模型。创建接口的契约状态码改为 201。
- 工作区目录列表按现有 `entries` / `next_cursor` / `truncated` 登记，不改名。
- 重新生成 Console OpenAPI Markdown，补上 `preview/sessions` 和 `preview/workspace`。
- 预览工作区前端改为引用 Console 生成类型。
- 工作区上传拒绝多文件和缺文件，返回稳定的 `{code, message, status}`。契约写明当前接受任意媒体类型，只限制大小。
- `sort_by` 实现 `last_modified`、`recently_created`、`earliest_created`。未知取值返回 400。

### 批次 2：同一动作收成一份 DTO

难度中。2026-10-15 复核后只改有实际故障的一项。

已验收（2026-10-15）：保存配置和发布在数据库提交成功后，排队失败记日志并仍返回当前成功体，不再变成 500。停掉 Redis 后保存返回 200，日志为 `agent app rebuild enqueue failed after commit`；Redis 恢复后再次保存返回 200，并完成预览容器重建。整份缺陷仍未关闭，批次 3、批次 4 未做。

不改：

- 创建会话、会话详情去掉 `config_identity`。本仓库前端不读它，但会改掉已经发布的 Web 响应，没有当前功能收益。
- 停止接口收成同一份入参和响应，并把 `client_message_id` 收成 UUID。停止按钮现在传的是空字符串，收成 UUID 会把这次停止拒掉。
- 审批回传的 `kind`、`behavior` 收成枚举。种类还会增加，接口继续留字符串。里面的 `ResolveInteractionCommand` 仍只认现有三种，那是另一层的限制。
- 花名册列表补 `total`。现有列表不用这个字段。
- 非流式会话调用改到生成客户端。后端已经带回 `code` 的失败会原样保留；没有 `code` 的响应才会被收成 `unavailable`，权限和模型控件不看这个码。Published 的认证头是手写的，整段换生成客户端不值当。SSE 仍手写。

### 批次 3：列表包装和时间单位

难度较高。会话列表页面用裸数组，并用毫秒做「今天 / 昨天」分组；改包装或改成秒都会让分组错位。工作区 `mtime` 实际是纳秒。

- 两个会话列表改为 `{data, has_more, limit}`，并给查询补上 `limit`。
- `updated_at` 与花名册一样改为 Unix 秒，同时改 `session-list.tsx` 的分组。
- 工作区 `mtime` 改为秒，或改名为 `mtime_ns` 并让契约与值一致。选一种，两面一起改。
- 历史分页的接口形状留在批次 4，本批只处理列表包装和时间。

### 批次 4：先定规则再改

难度高。缺产品或隔离规则，直接改会选错边界。

- 会话归属：定「按调用人」还是「按应用内可见」，再替换 `PreviewAppScopedSessionOwnership` 的空 `require`。
- 权限装饰器：定谁能看、谁能改，再补花名册、保存、发布、会话、工作区的资源级 RBAC。
- 事件流：中途失败发送约定的 `error` 终止事件，而不是直接断开。历史分页和断线水位沿 [agent-session-history-stream-consistency](./agent-session-history-stream-consistency.md) 做。
- `POST .../preview/sessions/files`：确认没有调用方后删除或改到正式附件上传结构。在此之前保持现状并在契约里标成遗留上传。

## 根因（部分已确认，其余待核实）

### 已确认

- 历史 Console、Web、Service API 与 `/openapi/v1` 是不同协议面，过去缺少一份明确区分适用范围的统一代码邻近规范，开发时容易混用或自行定义 wire contract。
- 部分 feature 直接拥有 HTTP transport，绕过了 Web 统一请求层的认证恢复和错误处理能力。
- 部分新增 controller 只实现运行时路由，没有同步注册 Pydantic 请求/响应模型及 Swagger/OpenAPI schema。
- 领域或下游错误跨 gateway、service、controller 传播时，缺少完整且稳定的异常翻译，预期业务错误可能退化为 500。

### 2026-10-14 已核实的范围

- Agent 会话、工作区、花名册的协议和字段结构已复核，结论和批次见上文。
- Console、Web、Service 控制器没有引用 `/openapi/v1` 的 `ErrorBody`、`@accepts` 或 `PaginationEnvelope`。
- 全库其它新增接口、历史接口迁移是否改了原 wire contract，仍未做目录级清单。

## 影响面

- **爆炸半径：** 本次确认项集中在 Agent 会话、工作区和花名册的 Console / Web 接口，以及对应的预览前端。全库其它接口尚未逐条审计。
- **功能影响：** 客户端可能收到错误状态码、无法识别稳定错误码、认证过期后无法恢复，或因生成 contract 缺失而依赖手写 DTO。
- **维护影响：** 同类接口可能形成多个错误码、分页结构或 transport 实现，增加后续兼容和迁移成本。
- **安全与多租户：** 租户仍从登录态推导。同一应用内的会话归属检查是空的，任意 `session_id` 都能通过，放在批次 4，等隔离规则确定后再改。
- **数据影响：** 当前未发现数据损坏；错误状态和重试语义不稳定可能导致调用方错误重试或错误提示。

## 处置

### 已完成的预防措施

- 已在 `api/controllers/API_SCHEMA_GUIDE.md` 记录原 Dify Console/Web/Service 协议基线和兼容性检查清单。
- 已在 `api/AGENTS.md` 强制 API 开发先声明所属 surface，并隔离 `/openapi/v1` 专属协议。
- 已新增 `api/controllers/openapi/AGENTS.md`，限制 OpenAPI v1 wire contract 向历史接口面扩散。
- 已在 `web/AGENTS.md` 禁止 feature-local 原生 `fetch` 绕过统一认证恢复与结构化错误处理。
- 已在 `05-接口与数据契约/CLAUDE.md` 强制接口契约声明 surface、认证、请求、响应、错误和兼容策略。

### 修复顺序

按上文四个批次执行：批次 1 补登记，批次 2 只保留保存和发布的排队失败处理，批次 3 改列表包装和时间单位，批次 4 在隔离规则和权限模型确定后改归属、RBAC、事件流终态和遗留上传。

全库其它接口仍按下面的清单继续审计，不和这四批混在同一次改动里：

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

- [ ] Console、Web、Service API 已按目录完成全量接口清单审计。Agent 会话、工作区、花名册这一段已在 2026-10-14 复核。
- [x] 这一段的发现项已区分「要改的结构」「该接口自己的游标契约」和「有意保留」。
- [ ] 四个批次都已修复并关联 commit。批次 4 在规则确定前保持不动。
- [ ] 高、中严重度问题已拆分修复并关联 commit/PR；暂缓项有明确 owner 和原因。
- [ ] 四个 API surface 的 wire contract 未发生无意交叉依赖。
- [ ] 新增 API 的运行时模型、OpenAPI/schema 和客户端契约保持一致。
- [ ] 前端新增调用不绕过统一认证恢复与结构化错误处理。
- [ ] 关键协议约束已有自动化回归或静态边界检查。
