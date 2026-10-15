> 状态: 已完成 | 严重度: 高 | 日期: 2026-10-14 | 修复: `a002d817`

# 已发布 Agent 在 Preview 保存配置后，不点发布也会进入生产

## 关联

- 发现于需求: [Agent 发布数据层与配置解析接线](../01-需求池/agent-publish-data-layer.md)
- 相邻需求: [Agent 编辑与发布前端](../01-需求池/agent-edit-publish-frontend.md)
- 对照实现: `dify-main` 的草稿 / 发布分离（见下方「对照」）
- 代码位置:
  - 保存即激活快照: `api/services/agent_roster_service.py:261-314`
  - 发布只翻转标记: `api/services/agent_roster_service.py:344-403`
  - 保存只排队 preview 重建、发布只排队 published 重建: `api/controllers/console/agent/roster.py:447-491`
  - Composer 读取 active snapshot: `api/services/agent_roster_service.py:246-258`
  - Preview 与 Published 都读 `active_config_snapshot_id`: `api/services/agent_runtime_resolver.py:66-116`
  - 指纹漂移触发本角色重建: `api/core/agent_sdk/application/session_runtime/facade.py:375-393`
  - 容器目标指纹与注入只读 active snapshot，不区分角色: `api/tasks/create_agent_app_instance_task.py:224-266`
- 已有草稿表未被保存路径使用: `api/models/agent.py:261-296`（`AgentConfigDraft`）

`01-需求池/agent-publish-data-layer.md` 写于发布接口落地之前，其中「没有 publish controller」已过时。本缺陷以当前代码为准。

## 现象

触发条件：Agent 已经至少发布过一次（`active_config_is_published=true`）。之后在 Preview / Composer 里修改配置并保存，不点击发布。

观察到的行为：

1. 保存立刻把 `active_config_snapshot_id` 指到新快照，并只重建 preview 容器。
2. 下一次生产会话请求（打开会话、发消息、订阅事件）发现 published 容器的已应用指纹和当前快照不一致，后台重建 published 容器，把未发布的配置打进去。
3. 触发漂移的那一次请求仍用旧容器；重建完成后，后续生产请求使用新配置。

从未发布过的 Agent 不受影响：生产解析在 `active_config_is_published=false` 时直接拒绝。

复现：

1. 发布一个可运行的 Agent，确认 Web 会话使用该版本。
2. 在 Composer 修改提示词或模型并保存，不点发布。
3. 用已发布的 Web 入口再发一条消息。
4. published 容器被重建，新配置生效。

## 根因（已确认）

保存和发布写的是同一份指针，两边又读这同一份指针。

- `save_composer`（`agent_roster_service.py:298-310`）每次内容变化都新建 `AgentConfigSnapshot`，并更新 `active_config_snapshot_id` 与 `active_config_has_model`。它不写 `AgentConfigDraft`。
- `publish_agent`（`agent_roster_service.py:384-385`）只把 `active_config_is_published` 置为 true，不记录「发布的是哪一版」。发布注释自己写明模型没有「已发布快照」字段。
- Preview 解析（`agent_runtime_resolver.py:66-79`）和 Published 解析（同文件 `101-116`）都读取 `active_config_snapshot_id`。`source_kind` 分别写成 `active_snapshot` 和 `frozen_snapshot`，指向的却是同一行。
- 保存接口只排队 preview 重建（`roster.py:447-450`）。这挡不住生产请求：`_maybe_refresh_on_drift`（`facade.py:391-393`）用解析出的目标指纹对比容器已应用指纹，不一致就 `request_rebuild`。Published 身份的目标指纹已经是刚保存的快照，所以重建的是 published 容器。
- `resolve_desired_config_fingerprint` 与 `resolve_provisioning_config`（`create_agent_app_instance_task.py:224-266`）只按 `app_id` 加载 active snapshot，重建时两个角色注入的是同一份配置。

## 影响面

- 爆炸半径：该租户内每一个已经发布过的 Agent。未发布的 Agent 生产侧仍会拒绝。
- 不跨租户。保存、发布、解析都走租户 owner chain。
- 生产配置在用户未确认发布时被替换。模型、提示词、工具和知识库绑定都会跟着进入 published 容器。
- 触发漂移的当前请求仍用旧容器，所以泄漏发生在下一次生产流量，而不是保存接口返回的那一刻。
- Preview 与 Published 的工作目录是分开的（`/data/agent-apps/{role}/{app_id}`）。本缺陷泄漏的是 Soul 配置注入，不是预览工作区里的文件。

## 对照：dify-main

`dify-main` 把可编辑配置和已发布配置分成两份数据：

- 保存写共享草稿 `AgentConfigDraft`（`draft_type=draft`），不新建快照，不移动 `active_config_snapshot_id`。见 `dify-main/api/services/agent/composer_service.py` 的 `_save_agent_composer_for_agent`。
- `active_config_is_published` 表示草稿内容是否与已发布快照一致。改草稿会把它算成 false，生产指针不动。
- 发布才把草稿冻成新的 `AgentConfigSnapshot`，移动 `active_config_snapshot_id`，并把 `draft.base_snapshot_id` 设为这一版。见同文件 `publish_agent_app_draft`。
- 生产读这个指针（`dify-main/api/services/agent/roster_service.py` 的 `get_published_agent_soul_for_app`）。预览读草稿（`dify-main/api/services/agent/runtime_config_service.py`）。
- 当前仓库已有 `AgentConfigDraft` 表，保存路径没有用它。

## 处置

按 `dify-main` 恢复两份数据的归属。漂移检查保持「本角色已应用指纹和目标指纹不一致就重建」，不要给 published 角色加跳过逻辑。

### 行为

1. **保存只写草稿。** `save_composer` 覆盖共享 `AgentConfigDraft`（`draft_type=draft`）。按草稿和 `active_config_snapshot_id` 的内容是否相同，重算 `active_config_is_published`。不新建快照，不移动指针，不改 `active_config_has_model`。只排队重建 preview 容器。
2. **发布才移动指针。** `publish_agent` 从草稿生成新快照，更新 `active_config_snapshot_id`、`active_config_has_model`、`draft.base_snapshot_id`，把 `active_config_is_published` 置为 true。只排队重建 published 容器。
3. **按角色解析目标配置。** 会话身份、目标指纹、容器环境注入走同一个函数：preview 的目标是草稿，published 的目标是 `active_config_snapshot_id`。`resolve_desired_config_fingerprint` 和 `resolve_provisioning_config` 必须带上 `runtime_role`。
4. **生产门闩用已发布快照，不用脏标记。** 有可运行的已发布快照（指针存在且 `active_config_has_model=true`）才接受生产请求。`active_config_is_published=false` 只表示「有未发布修改」，不能因此拒绝生产，否则一改草稿线上会被判成未发布。
5. **Composer 读取草稿。** `get_composer` 返回共享草稿。否则界面显示已发布快照，预览跑的是草稿。

### 时序

保存只覆盖共享草稿，已发布指针不动。

```mermaid
sequenceDiagram
    actor User as 编辑者
    participant API as save_composer
    participant Draft as AgentConfigDraft
    participant Agent as Agent
    participant Queue as 重建队列
    participant Preview as preview 容器
    participant Published as published 容器

    User->>API: 保存配置
    API->>Draft: 覆盖 draft_type=draft
    API->>Agent: 比较草稿和 active_config_snapshot_id
    Note over Agent: 内容不同则 active_config_is_published=false<br/>不新建快照，不移动指针<br/>不改 active_config_has_model
    API->>Queue: refresh(app, preview)
    Queue->>Preview: 目标配置 = 草稿，重建
    Note over Published: 目标仍是上一版快照，不入队
    API-->>User: 已保存，未发布
```

发布把草稿冻成快照，这一版才成为生产目标。

```mermaid
sequenceDiagram
    actor User as 编辑者
    participant API as publish_agent
    participant Draft as AgentConfigDraft
    participant Snap as AgentConfigSnapshot
    participant Agent as Agent
    participant Queue as 重建队列
    participant Published as published 容器

    User->>API: 发布
    API->>Draft: 读取共享草稿
    API->>API: 校验可运行（模型、凭证）
    API->>Snap: 新建不可变快照
    API->>Agent: active_config_snapshot_id = 新快照
    API->>Agent: active_config_has_model = true
    API->>Agent: active_config_is_published = true
    API->>Draft: base_snapshot_id = 新快照
    API->>Queue: refresh(app, published)
    Queue->>Published: 目标配置 = 该快照，重建
    API-->>User: 已发布版本号
```

已发布后再保存，生产请求仍用上一版快照。

```mermaid
sequenceDiagram
    actor User as 线上用户
    participant Web as Web 会话
    participant Resolver as 按角色解析
    participant Agent as Agent
    participant Snap as 已发布快照
    participant Published as published 容器

    User->>Web: 发消息
    Web->>Resolver: role = published
    Resolver->>Agent: 读 active_config_snapshot_id
    alt 没有可运行的已发布快照
        Resolver-->>Web: 拒绝（从未发布）
    else 指针指向上一版快照
        Resolver->>Snap: 目标指纹 = 快照内容
        Resolver->>Published: 已应用指纹
        Note over Resolver,Published: 两者相同，不 request_rebuild
        Resolver-->>Web: 用当前生产容器完成本次请求
    end
```

同一次保存之后，预览请求的目标是草稿。

```mermaid
sequenceDiagram
    actor User as 编辑者
    participant Console as Preview 会话
    participant Resolver as 按角色解析
    participant Draft as AgentConfigDraft
    participant Preview as preview 容器

    User->>Console: 预览里发消息
    Console->>Resolver: role = preview
    Resolver->>Draft: 目标指纹 = 草稿内容
    Resolver->>Preview: 已应用指纹
    alt 指纹不一致
        Resolver->>Preview: request_rebuild(preview)
        Note over Preview: 本次请求仍用当前容器<br/>后台重建后再用新草稿
    else 指纹一致
        Resolver-->>Console: 直接用 preview 容器
    end
```

### 已有数据

无法找回「发布之后又被保存覆盖」之前的那一版，因为指针已经被移走。迁移时：

- 已发布的 Agent：把当前 `active_config_snapshot_id` 当作已发布基线，用它种出草稿，`base_snapshot_id` 指向该快照，`active_config_is_published=true`。
- 从未发布的 Agent：同样把现有快照种进草稿，生产继续拒绝。`active_config_has_model` 在首次发布之前保持 false。

### 修复落地

已完成，提交 `a002d817`（保存草稿不再改写已发布运行时）。

- 保存写共享草稿并重算脏标记：`api/services/agent_roster_service.py` 的 `save_composer`。发布才新建快照并移动指针：同文件 `publish_agent`。
- 按角色解析：`api/services/agent_runtime_resolver.py` 的 `load_desired_config`。预览读草稿，没有草稿时回退到当前快照。生产只在 `active_config_has_model` 为真时读 `active_config_snapshot_id`。
- 容器指纹、环境注入和模型代理解析同一份目标配置，并带上 `runtime_role`：`api/tasks/create_agent_app_instance_task.py`、`api/core/agent_sdk/node/model_proxy/adapters/sql_runtime_model.py`。
- 新建 Agent 同时写入空草稿：`api/services/app_service.py`。
- 已有数据：`api/migrations/versions/2026_10_14_1800-b7d1e4a9c2f6_seed_agent_config_drafts.py`。先用当前快照种出共享草稿，再把从未发布、但 `active_config_has_model` 已为真的行改回 false。降级不删草稿、不恢复标记。
- 侧边栏列出仍在生产服务的 Agent，看 `active_config_has_model`，不看脏标记：`api/controllers/console/explore/installed_app.py`。
- Composer 响应带上 `active_config_is_published` 和 `draft`。前端发布条已经在读这两个字段。生成的前端契约未手改。

单测：`make test TARGET_TESTS=./api/tests/unit_tests/services/test_agent_roster_service.py ./api/tests/unit_tests/services/test_agent_runtime_resolver.py ./api/tests/unit_tests/core/agent_sdk/node/test_runtime_model_resolver.py ./api/tests/unit_tests/tasks/test_create_agent_app_instance_task.py ./api/tests/unit_tests/services/test_agent_app_instance_service.py`，159 项通过（含 roster controller、installed app、refresh task）。

### 验收

- 未发布 Agent：保存后生产请求仍被拒绝，preview 容器使用草稿。
- 已发布 Agent：保存后 published 容器指纹不变，下一次生产请求不触发 published 重建，线上仍是上一版。
- 再次发布后，published 容器重建为该草稿对应的新快照；`active_config_is_published` 恢复为 true。
- Composer 打开时看到的是草稿，不是已发布快照。
