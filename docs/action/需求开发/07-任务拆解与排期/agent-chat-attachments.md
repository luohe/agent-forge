# Agent 聊天直接上传附件 — 任务拆解与排期

> 状态: 已完成（真实长服务 E2E 待具备运行环境后执行） | 日期: 2026-09-16

## 关联文档

- 需求来源: [agent-chat-attachments](../01-需求池/agent-chat-attachments.md)
- PRD: [agent-chat-attachments](../02-PRD/agent-chat-attachments.md)
- 后端 TRD: [agent-chat-attachments-backend](../03-TRD/agent-chat-attachments-backend.md)
- 前端 TRD: [agent-chat-attachments-frontend](../03-TRD/agent-chat-attachments-frontend.md)
- 接口契约: [agent-chat-attachments-api](../05-接口与数据契约/agent-chat-attachments-api.md)
- 交互流程: [agent-chat-attachments](../06-交互与流程/agent-chat-attachments.md)
- 测试验收: [agent-chat-attachments](../08-测试验收/agent-chat-attachments.md)
- 决策记录: [agent-chat-attachments-decisions](../10-决策记录/agent-chat-attachments-decisions.md)
- 实施交接: [agent-chat-attachments-handoff](../99-归档/agent-chat-attachments-handoff.md)

## 1. 只读核查结论

### 1.1 Git 与文档状态

- 当前分支为 `main`，基线提交为 `733af29e`。
- `roadmap.md` 已有未提交修改；需求池、PRD、前后端 TRD、接口契约、交互流程、测试验收、ADR 和交接文档均为已有未跟踪文件。
- 上述已有需求文档不在本计划阶段覆盖、删除、回滚或顺带格式化；本计划作为独立文件提交。
- 需求开发目录要求实现前按 `TRD → 接口契约 → 交互流程 → ADR → 当前代码/测试` 核对，并在实施完成后同步长期文档状态与测试验收记录。

### 1.2 当前代码事实

- Preview 消息仍接收 `files[{path,name}]`，旧上传写入 Workspace；Published 仍接收客户端可控的通用附件 metadata。
- `AgentSessionRuntimeFacade.send()` 当前明确拒绝附件；Node、Runner 和 Claude Adapter 只完成纯文本消息链路。
- `RuntimeSession.send()` 当前只接收字符串，Claude Adapter 调用 `ClaudeSDKClient.query(text)`，尚未发送 raw user envelope。
- Node 消息路由尚未统一校验 `instance_id + generation`；仅生命周期和 Workspace 文件路由已有 generation fencing 模式。
- Runner POST 消息只表示进入 actor 队列，实际 SDK send 在后台 writer 中发生；现有 ACK 不能作为附件 `consumed` 的判据。
- `ClaudeSdkSessionReader` 已使用 `get_session_messages()`，没有扫描 JSONL；但用户 list content 只处理 `tool_result`，会丢失普通 text/image/document block。
- Redis 现有 adapter 可参考全局 key 前缀和 fail-closed 模式，但没有附件状态机、Lua/CAS claim、lease、tombstone 或孤儿清理。
- Docker Runner 只挂载 `workspace`、`claude` 两个读写目录，没有只读 attachments mount。
- 前端 Preview 仍使用旧 Workspace 上传，Published 不支持上传；Composer 附件入口禁用，历史转换和正式消息渲染没有附件模型。

### 1.3 固定实施边界

- 附件是 Claude 用户消息的一部分，Claude transcript 是正式事实源。
- 不建立长期附件表、消息附件关系表或 PostgreSQL SessionStore；不复制到 Workspace；不复用旧 `/preview/sessions/files`。
- 历史和内容读取严格使用 Claude Agent SDK 当前链，不扫描原始 JSONL 补回 compact 前或分支附件。
- 外部消息请求只提交 `client_message_id + text + upload_ids`；浏览器不提交可信路径、MIME、大小、尺寸、hash、instance 或 generation。
- Published 附件授权边界为 `tenant + app + runtime_role`；Session 仅用于消息关联、来源追踪和当前链定位。
- 上传中或失败时禁用发送；上传完成不自动发送；不建立 pending message 或后续消息队列。
- `client_message_id != user_message_uuid`：前者用于幂等/乐观关联，后者由 SDK 生成并从本轮完成后的当前链解析。

## 2. 总体实施顺序与提交边界

```text
Phase 0 SDK 0.2.152 contract probe（硬门禁）
  ↓
Phase 1 临时上传、校验、Redis 状态机和清理
  ↓
Phase 2 Preview/Published → Node → Runner 消息链路及 Claude Adapter
  ↓
Phase 3 SDK 当前链历史投影和附件内容接口
  ↓
Phase 4 Composer 上传、并发控制、AttachmentChip 和发送门禁
  ↓
Phase 5 刷新恢复、图片大图、文件下载及 E2E
```

每阶段严格执行 `RED → GREEN → REFACTOR`，完成定向测试、类型检查、lint/格式检查及文档同步后，使用 `git commit -n` 独立提交，不 push。建议提交主题：

1. `test(agent): probe attachment message contracts`
2. `feat(agent): add temporary attachment uploads`
3. `feat(agent): send attachments through runtime`
4. `feat(agent): project and serve message attachments`
5. `feat(web): add chat attachment composer`
6. `feat(web): restore and download chat attachments`

每个提交末尾添加：

```text
Co-Authored-By: Claude Code <noreply@anthropic.com>
```

## 3. Phase 0：Claude Agent SDK 0.2.152 UUID 与 content-block contract probe

### 目标与硬门禁

用仓库锁定的 `claude-agent-sdk==0.2.152` 和 bundled CLI 验证 raw async iterable user envelope 的真实行为。实测结果：调用方指定 UUID 只出现在首次历史，resume 后不再位于 SDK 当前链；SDK 自行生成的用户消息 UUID 跨 resume 稳定。image、PDF document、text document、正文 block 的 shape、title 和顺序可进入首次历史。SDK 不会把应用主动提交的用户消息回显为 live `UserMessage`。

因此硬门禁触发并已修订 ADR-9：`client_message_id` 与 `user_message_uuid` 分离，Adapter 不指定顶层 UUID，Runner 在本轮 Result 后从 SDK 当前链解析真实 UUID。后续 SDK 升级若改变该行为，必须重新运行 probe 并复核契约。

### 修改范围和目标文件

- `api/tests/integration_tests/agent_sdk/test_sdk_contract_probe.py`
- 必要时新增 `api/tests/integration_tests/agent_sdk/fixtures/` 下的最小脱敏 fixture。
- 若 probe 失败，仅修改附件需求文档链和计划；不得修改业务代码。

### Probe 矩阵

- 纯文本、单图片、单 PDF、单 UTF-8 document。
- 多附件加正文，验证附件顺序与正文 block 相对顺序。
- 空正文加附件。
- live、首次 history、resume history 三方 UUID、title、media type、source type 与 block 顺序比对。
- 同 UUID 重试行为：追加、拒绝、重写或重复记录必须被记录，不能推测。
- 验证 `session.send/query` 的哪个完成点可证明 raw user envelope 已被 CLI 接受并进入当前链，为 Phase 2 的 `claimed → consumed/ready` 完成协议提供依据。
- compact 行为只验证 SDK 当前链边界；不得扫描 JSONL 构造产品能力。

### TDD

- **RED**：增加针对指定 UUID、多模态 block、resume 和 live 输出行为的 probe 断言；原 live `UserMessage` 断言按真实行为失败。
- **GREEN**：固定“无 live 用户消息回显、调用方 UUID 跨 resume 不稳定、SDK UUID 跨 resume 稳定”的真实契约，并修订设计。
- **REFACTOR**：抽取脱敏断言助手；失败输出只包含类型、UUID、block 索引和结构，不输出附件正文或 Base64。

### 安全与租户边界

- 使用合成的小型无敏感 fixture，不使用真实用户附件。
- 测试日志、snapshot 和失败 diff 禁止输出 `source.data`、附件正文、凭据、token、cookie 或私有 transcript 内容。
- probe 使用隔离临时目录，结束后清理；不接入生产 tenant/App 数据。

### 验收标准

- [x] 明确 SDK 不回显应用主动提交的 live `UserMessage`，实时链路不等待该事件。
- [x] 调用方指定 UUID 跨 resume 不稳定；SDK 生成 UUID 跨 resume 稳定。
- [x] image/base64、PDF document/base64、text document/text 被 0.2.152 接受并在当前链保留预期 shape、title 和顺序。
- [x] 明确 Runner enqueue ACK 不是 transcript 完成证据；Phase 2 需以 Result/历史确认驱动完成协议。

### 验证命令

```bash
uv run --project api pytest api/tests/integration_tests/agent_sdk/test_sdk_contract_probe.py -m agent_sdk_contract -q
uv run --project api pytest api/tests/unit_tests/core/agent_sdk/adapters/test_claude_agent_sdk_runtime.py -q
```

该 integration probe 若因本地凭据或外部 runtime 不可用无法运行，Phase 0 视为未通过，后续 Phase 不启动，不能以 mock 替代硬门禁。

### 依赖与 commit

- 依赖：无，是全需求第一门禁。
- 独立 commit：probe、脱敏 fixture、probe 证据和必要的契约文档修订。

## 4. Phase 1：临时上传、文件校验、Redis 状态机和清理

### 目标

建立 App/Runtime Role 隔离的临时附件领域边界和 Node-owned 文件生命周期；上传只产生短期 `upload_id`，不产生正式消息或长期附件资产。

### 修改范围和目标文件

预计新增：

- `api/core/agent_sdk/application/attachments/`：limits、contracts、errors、ports、claim policy。
- `api/core/agent_sdk/adapters/redis_attachment_upload_store.py`：Redis 状态机、Lua/CAS、lease、tombstone。
- `api/core/agent_sdk/node/attachment_store.py`：流式 `.part`、校验、原子 rename、路径和孤儿清理。
- 对应 `api/tests/unit_tests/core/agent_sdk/...` 单测及 Redis container contract test。

预计修改：

- `api/core/agent_sdk/node/http_surface.py`
- `api/entrypoints/agent_node.py`
- `api/core/agent_sdk/adapters/docker_app_runtime.py`
- `api/core/agent_sdk/adapters/node_http_transport.py`
- `api/core/agent_sdk/adapters/node_agent_client.py`
- `api/services/agent_runtime_composition.py`
- `api/controllers/console/agent/preview_sessions.py`
- `api/controllers/web/agent_sessions.py`
- `api/configs/` 下由 `dify_config` 所有的附件限制配置。
- `docker/docker-compose.yaml`、`docker/docker-compose-template.yaml` 和必要的 Agent Node 部署配置。

最终文件清单以实现前再次扫描为准；旧 Workspace 上传接口保留给 Workspace，自本需求链路中隔离，不直接删除。

### 设计与依赖关系

- 依赖 Phase 0 对消息完成边界的结论，但本阶段不发送 Claude 消息。
- 临时路径固定在受控根：`{runtime_role}/{app_id}/attachments/tmp/{upload_id}`；原始文件名不参与目录拼接。
- Node 上传必须校验控制面附加的可信 `instance_id + generation`；tenant/app/role scope 由控制面解析后传递，浏览器不可提供。
- Redis 物理 key 一律通过 `serialize_redis_name()`；Redis 不可用时 fail closed。
- Runner 增加 `{local_data_path}/attachments → /app-data/attachments:ro`，不得写入或删除。
- 上传校验完成前只存在 `.part`；完成后同目录原子 rename 为 `payload`。
- 显式取消已完成 upload 如增加释放接口，只作用于 ready upload；不得扩张为长期附件删除 API。

### TDD

- **RED**：不可预测 upload ID、流式大小中止、`.part → payload`、路径逃逸/symlink、generation stale、扩展名+声明 MIME+签名/内容联合校验。
- **RED**：图片真实尺寸/方向及 8000 px 限制、PDF 页数及 100 页限制、文本严格 UTF-8、单文件大小限制。
- **RED**：Redis `uploading → ready → claimed → consumed`、失败回滚、claim lease、TTL、consumed tombstone。
- **RED**：一次 Lua/CAS 原子 claim 校验完整 owner scope、重复 ID、数量、编码总量；任一失败全部不变；同 `client_message_id` 幂等；并发仅一次成功；Redis 故障安全关闭。
- **RED**：过期 `.part`、payload 和无有效 Redis 记录孤儿清理；清理失败可观测且不删除其他 scope 文件。
- **GREEN**：最小 store/use case/adapter 和路由实现。
- **REFACTOR**：将类型识别、限额、路径策略和 Redis wire detail 保持在各自边界，Controller 只解析/翻译错误。

### 安全与租户边界

- 完整 scope：`tenant_id + app_id + runtime_role + upload_id`；Node 额外验证 `instance_id + generation`。
- 禁止信任浏览器 MIME、文件名、size、width/height；文件数据不可执行，附件 mount 只读。
- 防止 path traversal、symlink、TOCTOU、decompression bomb 和 PDF 解析资源滥用；解析设置明确时间/内存上限。
- 数量 5、图片 7 MiB/8000 px、PDF 15 MiB/100 页、文本 256 KiB、编码总量 24 MiB、TTL 1 小时、上传超时 5 分钟均由服务端执行。
- 不记录附件正文、Base64、hash 原文之外的内容数据或绝对私有路径。

### 验收标准

- Preview/Published 的 App 级上传均返回服务端校验后的轻量 metadata 和 `upload_id`。
- 跨 tenant/app/runtime role、过期、stale generation、伪造类型、路径逃逸和 Redis 故障负向测试通过。
- 原子 claim、幂等、失败回滚、lease、过期、tombstone、孤儿清理均有测试。
- Runner 只有只读 attachments mount；旧 Workspace 上传未被聊天附件复用。

### 验证命令

```bash
make test TARGET_TESTS=./api/tests/unit_tests/core/agent_sdk/application/attachments
make test TARGET_TESTS=./api/tests/unit_tests/core/agent_sdk/adapters/test_redis_attachment_upload_store.py
make test TARGET_TESTS=./api/tests/unit_tests/core/agent_sdk/node
make test TARGET_TESTS=./api/tests/unit_tests/core/agent_sdk/adapters/test_docker_app_runtime.py
make test TARGET_TESTS=./api/tests/unit_tests/controllers/console/test_agent_preview_sessions.py
make test TARGET_TESTS=./api/tests/unit_tests/controllers/web/test_agent_sessions.py
make lint
make type-check
```

真实 Redis Lua 原子性 container suite 若按项目规则属于 CI-owned，记录为未本地执行并列出 CI 命令，不能宣称通过。

### 独立 commit

仅包含临时上传领域、Node 文件/Redis/Docker 接线、上传 Controller、配置及本阶段测试/文档状态，不混入消息发送和前端 Composer。

## 5. Phase 2：Preview/Published → Node → Runner 消息链路及 Claude Adapter

### 目标

将外部 `upload_ids` 转为服务端可信附件输入，经过 Preview/Published → Node → Runner 传递，并由 Claude Adapter 独占 raw user envelope 和 image/PDF/text content block 构造。

### 修改范围和目标文件

- `api/core/agent_sdk/application/session_runtime/contracts.py`
- `api/core/agent_sdk/application/session_runtime/ports.py`
- `api/core/agent_sdk/application/session_runtime/facade.py`
- `api/core/agent_sdk/application/contracts.py`
- `api/core/agent_sdk/adapters/node_session_gateway.py`
- `api/core/agent_sdk/adapters/node_agent_client.py`
- `api/core/agent_sdk/adapters/node_http_transport.py`
- `api/core/agent_sdk/node/http_surface.py`
- `api/core/agent_sdk/node/runner_proxy.py`
- `api/core/agent_sdk/application/runner/http_surface.py`
- `api/core/agent_sdk/application/runner/session_actor.py`
- `api/core/agent_sdk/application/runner/sdk_runtime_port.py`
- `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py`
- `api/controllers/console/agent/preview_sessions.py`
- `api/controllers/web/agent_sessions.py`
- `api/services/agent_runtime_composition.py`
- 相应 Controller、Facade、Node、Runner、Actor、Adapter 单测。

### 设计与依赖关系

- 依赖 Phase 0 的 UUID、block 顺序和 SDK 接受边界，以及 Phase 1 的原子 claim。
- 外部 payload 收敛为 `client_message_id(UUID v4) + text + upload_ids`；移除聊天链路中的客户端 `files`/通用 metadata。
- 应用层使用 vendor-neutral `RuntimeUserInput`/可信附件 DTO；Claude raw dict 只存在于 Adapter。
- Node 重新验证 `instance_id + generation` 和 claim scope，再把受控 Runner 相对路径、MIME、大小、hash/title 传给 Runner；不传绝对 host path。
- Adapter 发送顺序以 Phase 0 probe 为准，并保持 `upload_ids` 选择顺序。
- ACK 返回 `accepted/session_id/client_message_id/user_message_uuid=null/run_id=null`，只代表进入 Runner 队列；完成事件再返回 SDK `user_message_uuid`。

### claim 完成协议

现有 Runner enqueue ACK 早于 SDK send，不能驱动 `consumed`。本阶段必须按 Phase 0 证据实现显式完成协议：

1. Node 原子 claim 全部 upload 后向 Runner 发送可信输入；
2. Runner actor 在 Phase 0 证明的 SDK 接受点之后，经仅内部、受实例代次和 claim token 保护的 Node completion 通道报告成功；
3. Node 将 claim 原子转为 consumed、删除临时文件并保留短期 tombstone；
4. SDK send 失败或排队/actor 失败时通过同一协议回滚为 ready；
5. Node/Runner 崩溃由 claim lease 回收，旧 generation 的迟到 completion 不得修改新实例状态；
6. completion/清理失败只记录结构化告警，不把已经进入 transcript 的消息回滚为用户可见失败。

如果 Phase 0 证明 SDK 能在入队前完成不可变输入读取且有更小的可靠完成边界，可在不削弱上述幂等、代次和失败恢复保证的前提下收敛实现，并同步 ADR/接口契约。

### TDD

- **RED**：Controller UUID v4、空消息、重复 upload ID、完整 ACK 和错误映射。
- **RED**：Facade 全量 claim 后才调用 gateway，任一失败不进 Node；Redis 失败不退化为纯文本发送。
- **RED**：Node 消息请求必须带可信 instance/generation；stale generation、跨 scope 和客户端伪造 metadata 被拒绝。
- **RED**：Runner 只接受受控相对路径；actor 保持消息顺序、mid-turn 行为和 terminal 去重。
- **RED**：Adapter image/base64、PDF document/base64+title、UTF-8 document/text+title、附件/正文顺序、UUID envelope、hash/大小复核。
- **RED**：SDK 成功 consume、SDK/actor/Node 失败回 ready、重复 completion 幂等、迟到 generation completion 无效、清理失败不反转正式消息。
- **GREEN**：贯通最小消息链路。
- **REFACTOR**：分离外部请求、可信内部 DTO、Claude wire adapter 和完成协议，移除旧聊天 `files` 分支而不删除 Workspace 功能。

### 安全与租户边界

- 浏览器永远不能构造 Runner 路径或 Claude blocks。
- Node 每次消息请求验证完整 owner scope、instance 和 generation；Runner token 与 completion token 不写日志。
- Adapter 在读取只读文件后复核大小、hash 和 UTF-8；禁止 symlink/越界读取。
- 一条消息所有 upload 要么全部进入同一 Claude user envelope，要么一个也不进入。

### 验收标准

- Preview/Published 都能发送 text-only、attachment-only 和 text+attachments。
- `client_message_id` 与 SDK `user_message_uuid` 分离；完成事件可将乐观消息映射到首次历史和 resume 后稳定的 SDK UUID。
- Claude Adapter 生成正确 image、PDF document、text document blocks；多附件顺序稳定。
- SDK 失败可重试，成功后临时文件清理；无部分 claim/部分发送。
- Runner 不提供上传接口，Node 消息链路实施 generation fencing。

### 验证命令

```bash
make test TARGET_TESTS=./api/tests/unit_tests/core/agent_sdk/application/session_runtime
make test TARGET_TESTS=./api/tests/unit_tests/core/agent_sdk/adapters/test_node_session_gateway.py
make test TARGET_TESTS=./api/tests/unit_tests/core/agent_sdk/adapters/test_node_agent_client.py
make test TARGET_TESTS=./api/tests/unit_tests/core/agent_sdk/node/test_runner_proxy.py
make test TARGET_TESTS=./api/tests/unit_tests/core/agent_sdk/application/runner
make test TARGET_TESTS=./api/tests/unit_tests/core/agent_sdk/adapters/test_claude_agent_sdk_runtime.py
make test TARGET_TESTS=./api/tests/unit_tests/controllers/console/test_agent_preview_sessions.py
make test TARGET_TESTS=./api/tests/unit_tests/controllers/web/test_agent_sessions.py
make lint
make type-check
```

### 独立 commit

仅包含消息契约、claim 编排、Node/Runner/Adapter/完成协议、Controller 与本阶段测试/文档状态。

## 6. Phase 3：SDK 当前链历史投影和附件内容接口

### 目标

基于 `get_session_messages()` 当前链，把用户 mixed content 安全投影为正文和轻量附件摘要，并按 `session_id + SessionMessage.uuid + block_index` 提供受控内容读取。

### 修改范围和目标文件

- `api/core/agent_sdk/application/contracts.py`
- `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py`
- `api/core/agent_sdk/application/runner/message_projection.py`
- `api/core/agent_sdk/application/runner/sdk_runtime_port.py` 或独立 content reader port。
- `api/core/agent_sdk/application/runner/http_surface.py`
- `api/core/agent_sdk/node/runner_proxy.py`
- `api/core/agent_sdk/node/http_surface.py`
- `api/core/agent_sdk/adapters/node_agent_client.py`
- `api/core/agent_sdk/adapters/node_session_gateway.py`
- `api/controllers/console/agent/preview_sessions.py`
- `api/controllers/web/agent_sessions.py`
- OpenAPI/schema owner及生成后的 `@dify/contracts`；生成文件只通过项目生成流程更新。
- 对应 reader/projection/content/controller/schema 测试。

### 设计与依赖关系

- 依赖 Phase 0 的 UUID/current-chain shape 和 Phase 2 的真实 transcript。
- 有序遍历原始 user `message.content`：普通 text 合并为正文，image/document 转为摘要，继续保留既有 tool_result 投影。
- `block_index` 使用原 content 数组索引，不使用附件数组索引或 `message.id`。
- 历史 DTO 永不返回 `source.data`、Base64、PDF 内容或文本正文。
- 图片无原名时合成 `<message_uuid>-<block_index>.<受控扩展名>`；历史 width/height 缺失返回 null，不逐图解码。
- 内容接口每次重新从 SDK 当前链定位 message/block；不读取原始 JSONL，不建立长期索引表。

### TDD

- **RED**：mixed text/image/document/tool_result 的正文、摘要、顺序和原始 block index。
- **RED**：DTO 序列化不含 `source.data`、Base64、PDF/text 正文；大 payload 不进入 snapshot。
- **RED**：message 不在当前链、重复 UUID 防误命中、索引越界、非附件 block、unsupported source/MIME、严格 Base64、超限响应。
- **RED**：Preview/Published owner scope、跨 tenant/app/runtime role、Session/current-chain 定位负向测试。
- **RED**：只有受控图片可 inline；PDF、文本、HTML、SVG 强制 attachment；`nosniff`、RFC 5987 文件名。
- **GREEN**：实现 reader port 和 Runner→Node→Controller 二进制代理。
- **REFACTOR**：历史摘要与内容解码共享受控 block 分类，但不让内容数据进入历史 DTO。

### 安全与租户边界

- Published 不按 end-user Session 所有权额外隔离，但必须验证合法 tenant+app+published role，并验证目标消息确属路由 Session 的 SDK 当前链。
- Preview 与 Published role 永久隔离；越权与不存在统一资源隐藏。
- 二进制响应不得被日志中间件或错误快照记录；主动内容不得 inline。

### 验收标准

- SDK 当前链中的图片、PDF、文本可恢复摘要；compact 后退出当前链的附件不被补回。
- 列表响应轻量且不含内容数据；历史图片尺寸可为 null。
- 图片可 inline/下载，PDF/文本只下载；内容和文件名安全头正确。
- Preview/Published、Node、Runner 全链路的 current-chain、block 和 owner scope 负向测试通过。

### 验证命令

```bash
make test TARGET_TESTS=./api/tests/unit_tests/core/agent_sdk/adapters/test_claude_agent_sdk_runtime.py
make test TARGET_TESTS=./api/tests/unit_tests/core/agent_sdk/application/runner
make test TARGET_TESTS=./api/tests/unit_tests/core/agent_sdk/node
make test TARGET_TESTS=./api/tests/unit_tests/controllers/console/test_agent_preview_sessions.py
make test TARGET_TESTS=./api/tests/unit_tests/controllers/web/test_agent_sessions.py
uv run --project api pytest api/tests/unit_tests/commands/test_generate_swagger_specs.py api/tests/unit_tests/controllers/test_swagger.py -q
make lint
make type-check
```

### 独立 commit

仅包含历史投影、内容 reader/路由/安全响应、生成契约和本阶段测试/文档状态。

## 7. Phase 4：Composer 上传、并发控制、AttachmentChip 和发送门禁

### 目标

在 Preview/Published 共用聊天 UI 中实现直接上传草稿、最多 3 并发、24px AttachmentChip、取消/移除/重试和不可绕过的发送门禁。

### 修改范围和目标文件

预计新增 Agent 聊天附件专属模块：

- `web/features/agent-v2/agent-detail/configure/components/preview/attachments/types.ts`
- `.../attachments/upload-queue.ts`
- `.../attachments/use-chat-attachments.ts`
- `.../attachments/attachment-chip.tsx`
- 对应 `__tests__/`。

预计修改：

- `web/features/agent-v2/agent-detail/configure/components/preview/preview-thread.tsx`
- `web/features/agent-v2/agent-detail/configure/components/preview/agent-session-chat.tsx`
- `web/features/agent-v2/agent-detail/configure/components/preview/hooks/use-agent-session.ts`
- `web/features/agent-v2/agent-detail/configure/components/preview/session-transport.ts`
- Published transport/chat owner（当前为 `web/app/(shareLayout)/agent/[token]/published-agent-session-chat.tsx`，实现前再次核对是否应下沉共享模块）。
- `web/app/components/base/file-uploader/file-type-icon.tsx` 仅复用类型图标，不复用 Workspace `FileEntity`。
- 所有支持 locale 的 `web/i18n/` 文案。
- 生成的 Console/Web API client types，不增加长期手写 DTO mirror。

### 设计与依赖关系

- 依赖 Phase 1 上传 API、Phase 2 消息 API 和 Phase 3 生成契约。
- 文件选择器和拖放进入同一验证与上传队列；最多 5 个，最多 3 个同时 uploading。
- 上传队列保持选择顺序；取消只影响对应请求；重试复用本地 item 但使用服务端允许的新 upload。
- Composer 状态不复用 Workspace 文件模型，不创建 pending message，不保存自动发送意图。
- 发送前冻结 `text + upload_ids` 和 `client_message_id` UUID v4；先以 client ID 创建乐观消息，收到完成事件后替换为 SDK `user_message_uuid`，失败恢复草稿。
- Preview/Published 共用状态与展示组件，各自 transport 负责认证。

### TDD

- **RED**：第 6 个附件上传前拒绝；最多 3 并发；顺序稳定；单文件失败不污染其他项。
- **RED**：queued/uploading/retrying/failed 均禁用按钮、Enter 和直接 submit；全部 uploaded 后仍不自动发送。
- **RED**：取消、移除、失败重试、5 分钟超时和 Session 切换行为。
- **RED**：发送失败恢复文字/附件；重复点击和 stale async completion 不产生重复消息。
- **RED**：object URL 在移除、切 Session、卸载释放；服务端 metadata 覆盖浏览器猜测。
- **RED**：AttachmentChip 的语义、accessible name、tooltip、键盘菜单、focus-visible 和正式/草稿操作差异。
- **GREEN**：实现共享 hook、queue、transport 和 Chip。
- **REFACTOR**：保持 Composer owner 只有一个附件状态源，抽离纯队列状态机，避免 effect 驱动隐式发送。

### UI 验收

- Composer 左下角 `+` 菜单包含“从计算机上传”，支持 Enter/Escape/focus；同时支持桌面拖放。
- 24px 高、6px 圆角/横向 padding、4px 内 gap、16px 类型图标、12px 文件名、10px 辅助信息、12px 操作图标、16px 热区、最大宽 240px。
- 多附件 `flex-wrap`，间距 6px，与正文间距 8px；文件名 truncate+tooltip。
- 图片 Chip 内不展开缩略图；Composer Chip 有 uploading/ready/failed、取消/移除/重试；正式消息无编辑操作。

### 安全与租户边界

- 前端大小/MIME 检查仅作提示，不能替代服务端权威校验。
- 不保存或打印附件正文/Base64；不把 upload ID 放入跨 App/role 的共享缓存 key。
- object URL 只用于当前本地图片，生命周期受控；PDF/文本不创建在线预览。

### 验证命令

```bash
cd web && vp test run features/agent-v2/agent-detail/configure/components/preview
vp check web/features/agent-v2/agent-detail/configure/components/preview web/app/\(shareLayout\)/agent
pnpm --dir web lint:tss
```

命令从仓库根执行时按项目脚本等价调用；静态检查范围根据实际修改文件收敛。

### 独立 commit

仅包含 Composer 上传队列、transport、AttachmentChip、发送门禁、i18n 和前端定向测试，不混入大图/下载/E2E。

## 8. Phase 5：刷新恢复、图片大图、文件下载及 E2E

### 目标

完成乐观消息与历史 DTO 的统一附件展示、刷新恢复、真实图片大图/下载、PDF/文本下载，以及 Preview/Published 可运行 E2E。

### 修改范围和目标文件

- `web/features/agent-v2/agent-detail/configure/components/preview/preview-message-converter.ts`
- `web/features/agent-v2/agent-detail/configure/components/preview/preview-thread.tsx`
- `web/features/agent-v2/agent-detail/configure/components/preview/hooks/use-agent-session.ts`
- `.../attachments/image-dialog.tsx` 或符合 `web/docs/overlay.md` 的现有 overlay owner。
- Preview/Published 内容下载 transport；binary download 保留集中式协议 adapter。
- `e2e/features/agent-v2/` 下附件 feature/step definitions。
- `e2e/fixtures/test-materials/` 下小型、无敏感、确定性图片/PDF/UTF-8 文本 fixture。
- 前后端测试验收和需求状态文档。

### 设计与依赖关系

- 依赖 Phase 3 内容接口和 Phase 4 统一附件展示模型。
- 乐观消息与刷新历史都转换为同一 `MessageAttachment` 视图模型和 AttachmentChip；client ID 到 SDK UUID 的替换不改变视觉或附件顺序。
- 图片内容仅在点击后加载真实大图；缺失 width/height 不触发列表阶段下载/解码。
- 图片下载显式使用 download 模式；PDF/文本点击即下载，绝不在线预览或预取正文。
- object URL 在 Dialog 关闭、消息替换、Session 切换和卸载时释放。

### TDD

- **RED**：历史 image/document 摘要转换，刷新前后同款 Chip 和稳定顺序。
- **RED**：图片点击才请求 inline 内容、显示真实大图、关闭/Escape/focus return、下载行为。
- **RED**：PDF/文本从不预取/inline，只触发 download；downloadable/previewable false 的降级状态。
- **RED**：历史尺寸为 null 时只显示文件名，不逐图请求。
- **RED**：Preview/Published 分别完成上传→等待→主动发送→历史刷新→图片查看/附件下载；失败、越权和刷新恢复场景。
- **GREEN**：实现 converter、Dialog/download adapter 和 E2E。
- **REFACTOR**：统一即时/历史渲染，移除重复附件卡片和旧 Workspace 聊天 transport 残留。

### 安全与租户边界

- 下载请求沿各 surface 的现有认证 transport；URL/cache key 包含 surface、app/agent、runtime role、session、message UUID 和 block index。
- 不将 binary response、token、cookie 或正文附加到 E2E 报告；fixture 只含公开合成内容。
- E2E 覆盖跨 App/role 或不可见附件的负向行为时，不枚举资源存在性。

### 验收标准

- Preview 和 Published 均完成上传、发送、历史恢复、真实图片大图及所有附件下载。
- PDF/文本无在线预览；图片不在 Chip 内铺缩略图。
- 刷新前后保持同款 24px Chip；历史尺寸 null 合法。
- 可运行 E2E 实际执行并记录结果；需长服务或外部 runtime 的 CI-owned 场景明确列出且不宣称通过。
- PRD、TRD、接口契约、交互流程、ADR、任务计划和测试验收按实现事实更新为已完成；交接等过渡文档维持归档。

### 验证命令

```bash
cd web && vp test run features/agent-v2/agent-detail/configure/components/preview
vp check web/features/agent-v2/agent-detail/configure/components/preview web/app/\(shareLayout\)/agent e2e/features/agent-v2
pnpm --dir web lint:tss
pnpm -C e2e e2e -- --tags "@agent-v2 and @agent-backend-runtime"
pnpm -C e2e e2e:external -- --tags "@agent-v2 and @agent-backend-runtime and @web-app-runtime"
```

E2E 一次只运行一个进程。需要启动 API/Web/Agent runtime 等长服务时，先按 `dev/` 现有脚本执行并取得用户明确授权；未授权或环境缺失时记录为未执行。

### 独立 commit

仅包含历史前端、大图/下载、E2E、最终文档状态和测试验收记录。

## 9. 跨阶段验证与文档维护

每阶段完成后至少执行：

1. 本阶段最小定向测试，保留 RED 失败证据和 GREEN 结果摘要。
2. 受影响后端 `make lint`、`make type-check`；受影响前端 `vp check <paths>`、`pnpm --dir web lint:tss`。
3. `git diff --check` 和 staged diff 人工核对，确认不含附件正文、Base64、token、cookie 或无关改动。
4. 更新本计划对应 checklist、`08-测试验收/agent-chat-attachments.md` 的实际结果；长期方案与实现不一致时同步 PRD/TRD/API/ADR，而不是让代码静默偏离。
5. 独立 `git commit -n`，不 push。

完成前再执行可承受的受影响测试合集和 schema/contracts 生成一致性检查；全量或 container integration 若由 CI 所有，必须在最终报告中逐项列为未执行及原因。

## 10. 实施检查清单

### Phase 0

- [x] 已确认无 live `UserMessage` 回显，并完成相关契约修订。
- [x] SDK 生成 UUID 在首次 history/resume 当前链一致，调用方 UUID 不再进入生产 envelope。
- [x] image/PDF/text block shape、title、顺序和完成边界有真实证据。

### Phase 1

- [x] 流式临时上传、文件校验和原子 rename。
- [x] Redis Lua/CAS 原子 claim、幂等、lease、TTL、tombstone。
- [x] generation fencing、路径安全、只读 mount、孤儿清理。

### Phase 2

- [x] Preview/Published 只提交 upload IDs（旧字段仅保留内部兼容，不用于新 UI）。
- [x] Node/Runner 可信 DTO 与独立于浏览器 SSE 的完成回调协议。
- [x] Claude Adapter image/PDF/text blocks，UUID 由 SDK 生成。
- [x] 成功 consume、失败回 ready，无部分发送。

### Phase 3

- [x] SDK 当前链 mixed-content 历史摘要。
- [x] DTO 无内容数据，图片尺寸缺失为 null。
- [x] current-chain 内容读取、inline/download 安全和授权负向测试。

### Phase 4

- [x] `+` 菜单、拖放、最多 5 个、最多 3 并发。
- [x] 24px AttachmentChip、取消/移除/重试、发送门禁。
- [x] 上传完成不自动发送，失败恢复草稿。

### Phase 5

- [x] 刷新前后同款 Chip。
- [x] 图片真实大图和下载；PDF/文本只下载。
- [x] Preview/Published E2E 场景与步骤已落地，静态检查通过。
- [ ] 真实长服务 E2E 尚未执行：需要显式启动 API/Web/Agent Node/Runner。
