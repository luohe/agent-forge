# App 级一键登录态授权 — 设计决策记录

> 状态: 已确认 | 日期: 2026-11-02(修订:2026-11-03 枚举对齐代码 — max_cap 已 P5 下线,取值域二值化)

## 关联文档

- 需求来源: [app-bulk-login-binding](../01-需求池/app-bulk-login-binding.md)
- PRD: [app-bulk-login-binding](../02-PRD/app-bulk-login-binding.md)
- 同源领域: [trigger-login-binding-decisions](./trigger-login-binding-decisions.md)、[service-api-login-binding-decisions](./service-api-login-binding-decisions.md)
- 信任边界前置: [agent-service-api-decisions](./agent-service-api-decisions.md)(决策 2)

本文件记录 [app-bulk-login-binding](../01-需求池/app-bulk-login-binding.md) 的决策。决策按编号排列,后出决策在冲突时优先。

**修订记录(2026-11-02 二次评审):**
- **决策 4 反转**: 初版"按钮 Modal 每次询问过期策略"经反向需求(用户提供)反转为**配置-动作分离**——配置独立持久化到 `app_login_binding_bulk_config` 表,按钮纯触发零弹窗。核心理由:为**未来远程调用默认赋权铺路**(无 console UI 可弹窗时,配置必须已在持久层);同时消除配置者每次点按钮的重复决策负担。决策 6(独立表)与决策 7(`enabled_remote` 预留)随之新增。

**修订记录(2026-11-03 TRD 评审后):**
- **过期策略取值域三值 → 二值**: 初版文档照抄上游 PRD 的 `follow_cookie | custom_days | max_cap` 三值,但代码在 P5 已下线 `max_cap`(`api/models/offline_login_binding.py` 的 `UserExpiresPolicy` 只含 `follow_cookie / custom_days`;`_compute_effective_expires_at` 对未知策略直接 `ValueError`)。平台硬上限(默认 90 天)由 `TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS` env 隐含兜底,**不是用户可选策略**。决策 6 schema、`follow_cookie` 语义同步修订。
- **决策 2 "先撤后建"措辞修正**: 与代码对齐——重捕获复用既有 `recapture()` 原位 UPDATE,binding_id 不变(该表唯一约束为硬约束,"先撤后建"路径在代码中不存在)。决策 2 语义不变:active **总是**重捕获、无短路(weekly 刷新的意义在于重算 `effective_expires_at`)。
- **`bulk_config_missing` HTTP 状态统一为 404**(PRD US-3 初版写 409,与 FR-3 / 后端 BaseHTTPException 风格不一致)。

---

## 决策 1【已定稿,2026-11-02】:跨 scope 批量触发 + 每 scope 一份绑定;拒绝引入 `scope='app'`

**核心议题:** 「一键授权所有」要如何实现绑定归属?

**选项对比:**

| 方案 | 绑定存储 | 撤销粒度 | 授权人归属 | prepare 查询 | 现有 PRD §8 |
|---|---|---|---|---|---|
| A: `scope='app'` 共享级 | 一域一行,跨入口共享 | 一撤全撤 | 单一 account_id,多人协作语义模糊 | 需要"特异性查询 → 兜底共享"两层逻辑 | 显式 Out of Scope |
| B: 跨 scope 批量触发 + 每 scope 一份 | 每 (scope, 工具, 域) 一行 | 按 scope 独立撤 | 每 scope 独立 account_id | 现有等值查询不变 | 不违反,纯增量 |

**选择:B**

**理由:**

1. **`scope='app'` 在两个 PRD §8 已被显式 Out of Scope**:[service-api-login-binding-decisions](./service-api-login-binding-decisions.md) 决策 1 明确「app 共享级移出本期,列入后备需求」,并写明"后备落地的增量极小——同表同列放开 `scope='app'` 枚举 + prepare 并集分支"。本需求反向开启它会**破坏两个 PRD 已锁定的边界**,需要修订 PRD、追加反对既有决策的 ADR。

2. **撤销粒度是核心运维约束**:`scope='app'` 一份绑定意味着 trigger 想"暂停 schedule trigger 的登录态但保留 Service API 入口的"做不到——撤销会跨入口级联。

3. **account 归属的审计语义**:`scope='app'` 一份绑定只有一个 `account_id`,多人协作的 app 语义模糊;B 方案每行独立 account_id,登出级联、INACTIVE 级联天然隔离。

4. **prepare 查询复杂度**:`scope='app'` 引入后需要"两层兜底 + 同域冲突优先级"逻辑;B 方案复用现有等值查询,**回放链路零改动**。

5. **`scope='app'` 共享意味着一份绑定被多入口复用**,触发"登出级联 / 账号 INACTIVE"会跨入口干扰彼此——B 方案每入口独立绑定,天然隔离。

**后果:**

- prepare / `http_surface` / `derive_kek` / `build_aad` / `open_capture` 全部不动;
- `offline_login_bindings` 表结构零变化,scope 判别值域 `'trigger' | 'service_api'` 不扩展;
- bulk 只在"写入侧"做一次性分发,读取侧与单行授权后状态完全同构。

---

## 决策 2【已定稿,2026-11-02】:active 行总是重捕获,不给选项

**核心议题:** 一键授权是只补未授权/过期行,还是覆盖所有行?

**选项:**

- A: 一键只补缺(跳过 active)
- B: 一键总是重捕获(覆盖 active),不给开关
- C: 一键 + 勾选"同时重捕获 active"开关

**选择:B**

**理由:**

1. **真实使用场景偏向"刷新到一致"**:配置者点一键授权时,大概率是"想让这个 App 的所有入口登录态一致、都最新"。主动分类 active/临期/未授权,是配置者不该承担的认知负担。
2. **决策 6 的配置统一**:配置侧只有一次 `expires_policy` 设定——在这个前提下"跳过 active"反而会让各行不一致,背离"统一刷新"的目标。
3. **选项是复杂性**:C 方案(加开关)会让每次触发都要决策。一键授权的核心价值是"一次点击、无脑、收敛",加选项就稀释掉了。
4. **不破坏 active 数据的语义**:重捕获**与既有单行 `recapture()` 同语义——原位 UPDATE**(binding_id 不变,`wrapped_capture / effective_expires_at / status / revoked_*` 按新值刷新;对任意 status 行幂等)。修订注(2026-11-03):初版"先撤后建 / 替换为新 binding_id"的描述与代码不符——`offline_login_bindings` 的 `(tenant, scope, domain)` 唯一约束是硬约束,先撤后建会造成无限 INSERT 冲突;真实代码路径是 `recapture()` 原位更新。

**风险与缓解:** 用户误触可能让 active 行寿命被改短——缓解 = 按钮有 confirmation(且 hover 显示范围);审计日志记录每次 bulk 调用。

---

## 决策 3【已定稿,2026-11-02】:失败语义 = 尽力而为 + 行级原因码 + 失败列表提醒

**核心议题:** 任一行 capture 失败时如何处理?

**选项:**

- A: all-or-nothing(整体回滚)
- B: 尽力而为(成功行写库,失败行保留原状)

**选择:B**

**理由:**

1. **All-or-nothing 的脆弱性**:任何一行 forward 缺 cookie / exchange 目标站超时,都会让整次"配置失败"——配置者预期是"能配多少配多少,失败的再补"。
2. **失败行的可恢复性**:B 方案失败行保留原状(active 行仍在原来的状态不会被 break),与单行授权失败语义一致。
3. **行级原因码与现有错误分类同源**:`missing_cookie` / `target_rejected` / `target_unreachable` 等与单行 preview/confirm 同构,前端可复用既有错误映射。
4. **事务成本**:每行独立事务 + 独立行锁,无需跨行事务,实现与现有"单行授权"等价。

**要求**:
- 响应必须含 `succeeded[] / failed[]`,每行带 scope_type/scope_id/tool_id/registered_domain/binding_id(或 reason_code);
- 前端失败列表带「重试」按钮,走既有单行 preview + confirm。

---

## 决策 4【已收回,2026-11-03】:交互形态 = **配置-动作分离 + 按钮纯触发零弹窗**(反转初版"每次弹 Modal 选过期策略")
> 2026-11-03 v2:「按钮纯触发零弹窗」收回,改为选择式授权弹窗,见决策 8。本决策仅留档。

**初版决策(已反转,2026-11-02):**「每次点按钮弹 Modal,Modal 内选过期策略再点开始授权」。理由:单行授权的 preview→confirm 两步交互类比。

**反向需求(用户提供)反转:** 「配置和按钮分离;以后点一次按钮就可以授权了。为以后实现远程调用默认赋权作为基础」。

**修订后的选择:**

- **配置独立持久化**(详见决策 6):过期策略 + 远程开关等保存到 `app_login_binding_bulk_config` 表;首次未配置时点按钮会引导打开配置 Modal。
- **按钮 = 纯触发动作**:点按钮 → 读取已保存配置 → 调 bulk-authorize → toast/失败列表反馈。**无配置弹窗**。
- **配置入口与按钮分离**:按钮侧边独立「设置」icon 打开配置 Modal,允许随时修改 policy/custom_days(enabled_remote 一期只读)。
- **后端批量执行仍合并 capture+confirm 两步**:不让前端走"先批量 preview 再批量 confirm"的两步;服务端一次性 capture+落库(与初版决策 4 的"后端合并"部分保留)。

**反转理由(契合 user 提案):**

1. **远程调用默认赋权的结构性前提**:如果未来 Service API 要做"远程 caller 携带 cookies 调 → 自动批量授权",那时**根本没有 console UI 可以弹窗询问过期策略**。配置必须存在于持久层,bulk_authorize 服务函数必须与传输解耦。一期不开远程端点,但结构要先就位。
2. **消除每次重复决策**:配置者的过期策略语义通常是"我对这个 App 用 30 天 / 90 天 / 跟随 cookie"这种**一次性**决定,不该每次点按钮都要重选。
3. **弹窗是成本不是价值**:单行场景下 preview 让配置者看到"即将授权什么";批量场景下这个信息在 modal 里是冗余的(决策 4 初版已理)。既然冗余,就干脆从触发路径上移除。
4. **按钮的语义要清晰**:"点按钮 = 执行已配置的策略"。配置 = 编辑策略。两件事 UIX 上要分离。

**修订后的要求:**

- 按钮点击流程:
  - `GET bulk-config` → 有配置 → 直接调 `POST bulk-authorize`(body 只带 trace 信息,不带 policy)
  - 无配置 → 弹配置 Modal 引导先保存
- 配置 Modal 独立可访问(按钮侧边设置 icon),修改 policy / custom_days;enabled_remote 一期只读(无 UI 写入口,仅 schema 预留);
- bulk-authorize 端点 **body 不再传** `user_expires_policy / custom_days`(改由服务侧从配置读)。

---

## 决策 5【已定稿,2026-11-02】:入口位置 = access 页顶部 App 级总按钮(配置分离后形态:按钮 + 独立设置 icon)

**核心议题:** 「一键授权」按钮放在哪?

**选项:**

- A: access 页顶部,在 `ServiceApiAccessCard` / `TriggerAccessCards` 上方
- B: 在 `ServiceApiAccessCard` 的「登录态管理」面板里加一个"批量授权"按钮
- C: 在 Agent 详情页头部操作区加一个菜单项

**选择:A**

**理由:**

1. **语义对齐**:「一键授权所有入口」是 App 级概念,应在 Access Card(一个入口一个 Card)的**上层**,与"一键覆盖整个 App 的 scope"的视觉语义一致。
2. **不与 Card 级管理冲突**:`ServiceApiAccessCard` / Trigger 面板的入口保留,负责"管理这一个 scope";A 方案新按钮只负责"批量跨 scope 一次性分发"。
3. **C 方案(详情页头部)过远**:与"App 的访问面配置"不在同层。
4. **B 方案语义错位**:挂在 ServiceApiAccessCard 里会暗示"只管 service_api scope",与"跨所有 scope 一键"冲突。

**配置-动作分离后的 UI 形态(决策 4 修订的下游):**

```
┌─ access 页顶部 ───────────────────────────────────┐
│                                                   │
│  [🔑 一键授权所有登录态]  [⚙ 配置]                  │
│   ↑ 主按钮(纯触发)         ↑ 独立设置入口          │
│   点击 = 读配置 + 调 bulk    点击 = 打开配置 Modal │
│                                                   │
│  ──── ServiceApiAccessCard ──────────────────    │
│  ──── TriggerAccessCard #1 ──────────────────    │
│  ...                                              │
└───────────────────────────────────────────────────┘
```

**配套要求:**

- 按钮的可见权限 = `credential.create`(与单行授权一致);
- 配置 Modal 的写入权限 = `credential.create`(与配置语义一致);
- access 页 header 区域若没有现成位置,可在该页 header 区加一个 section。

---

## 决策 6【已部分收回,2026-11-03】:配置持久化 = 独立表 `app_login_binding_bulk_config`
> 2026-11-03 v2:`default_expires_policy/custom_days/enabled` 三字段冻结停用(策略回源行级 binding,决策 8);表保留,唯一活字段 `enabled_remote`(决策 9)。

**核心议题:** 「一键授权」的配置(过期策略 / 远程开关 / 未来扩展)存到哪里?

**选项:**

| 方案 | 字段形式 | 对 App 主 model 影响 | 扩展性 | 审计 |
|---|---|---|---|---|
| A: `apps` 表加 2-3 列 | `login_binding_bulk_policy / custom_days / enabled` 平铺 | 污染 App 核心(updated_by/updated_at 误报) | 后续加字段需持续动 apps 表 | 混在 App 的 updated_* 里,不准 |
| B: 独立表 `app_login_binding_bulk_config` | 一表,主键 `(tenant_id, app_id)` 唯一 | 完全不动 | 演化零成本 | 独立 updated_by/updated_at |
| C: `apps` 表 JSON 列 | JSON blob | 需新增通用 JSON 列 | 无类型约束 | 几乎无 |

**选择:B**

**理由:**

1. **领域归属清晰**:bulk 配置是 `offline_login_bindings` **同级的兄弟领域对象**,不是 App 核心属性。App 是"是什么",bulk 配置是"如何批量授权"——两件事。
2. **App 主 model 的 updated_* 不可污染**:bulk 配置改动会改 App 的 updated_at,会让"App 最近被修改了"的查询(列表排序、缓存失效、审计)误导。
3. **`enabled_remote`(决策 7)和未来扩展**:远程调用开启后还会出现 `allowed_remote_callers / last_remote_trigger_at` 等。独立表演化零成本;塞 apps 表会持续堆积。
4. **类型化 vs JSON**:JSON 列无类型、无约束、审计差,比独立表更差。
5. **面向未来远程调用的访问模式**:远程 caller 读配置时,期望"独立读一张小表"而不是"读整个 App 行再挑字段"。独立表对读路径友好。

**Schema 骨架(TRD 详化):**

```python
__tablename__ = "app_login_binding_bulk_config"
__table_args__ = (
    sa.PrimaryKeyConstraint("id"),
    sa.UniqueConstraint("tenant_id", "app_id", name="uq_app_login_binding_bulk_config"),
    sa.Index("idx_app_login_binding_bulk_config_app", "tenant_id", "app_id"),
)

id: StringUUID (PK)
tenant_id: StringUUID, FK → tenants.id, NOT NULL
app_id: StringUUID, FK → apps.id, NOT NULL
default_expires_policy: EnumText('follow_cookie'|'custom_days'), NOT NULL  # 与 UserExpiresPolicy 代码枚举对齐;max_cap 已 P5 下线
custom_days: Integer, NULL  # 仅 policy='custom_days' 时有值
enabled: Boolean, NOT NULL, DEFAULT TRUE       # 是否允许 console 一键触发(保留一个总闸)
enabled_remote: Boolean, NOT NULL, DEFAULT FALSE  # 决策 7: 远程调用预留,一期关闭
updated_by: StringUUID, NULL                    # 最近修改人
created_at / updated_at: DateTime, NOT NULL
```

**读取规则:**

- `GET` 未配置时返回 404,前端弹配置 Modal 引导;
- `POST bulk-authorize` 未配置时返回 404 / `bulk_config_missing`,同样引导前端弹配置 Modal;
- 不存在行 ≠ 默认配置——必须显式 `PUT` 创建。

**写入规则:**

- `PUT` 是 upsert(存在更新,不存在创建);
- RBAC = `credential.create`(与授权一致;改配置即改授权策略,视为同权级);
- 每次 `PUT` 记录 updated_by/updated_at 审计。

---

## 决策 7【已部分收回,2026-11-03】:预留 `enabled_remote` 开关,一期默认关闭;`bulk_authorize` 服务函数与传输解耦
> 2026-11-03 v2:`enabled_remote` 放开为 UI 可编辑(决策 9,仍无远程通路);传输解耦结构不变。

**核心议题:** 「为以后实现远程调用默认赋权作为基础」如何体现在当前需求里?

**远程默认赋权的真实形态(与用户确认):**

> 外部 caller(非 console session)显式携带用户 cookies 字符串调用 Service API → 服务端用 App 已保存的 bulk 配置执行 bulk_authorize → cookies 仅在内存存活,不持久化。

**当前需求范围内的最小动作:**

1. **`enabled_remote` 字段现在加入**(默认 `False`,保守):一期 console 不暴露此字段的修改入口(仅 schema 预留);一期不实现任何远程路径。
2. **`bulk_authorize` 服务函数签名与传输解耦**:

```python
def bulk_authorize(
    self,
    *,
    app: App,
    tenant_id: str,
    account_id: str,           # 调用者(可能是 console session user 或远程 API caller)
    cookies: Mapping[str, str]  # caller 显式携带,用于 forward 类型捕获
) -> BulkAuthorizeResult: ...
```

**不**接收 `policy / custom_days`;**不**取 Flask `session` / `request.cookies`(配置在内部读;cookies 由 caller 显式传入)。

3. **Controller 层**:Console controller(`/offline-login-bindings/bulk-authorize`)负责 `cookies = extract_forward_cookies_from_request(request)`,然后调 service——这是当前唯一的 caller 实现。
4. **未来远程 caller**(新 Service API 端点):复用同一 service,只是 cookies 来源从 console request 换成 caller 显式 HTTP body 字段。**实现时另立 ADR 决策远程路径的鉴权/API key/cookies 字段协议,不在本需求范围内。**

**理由:**

1. **结构先就位,后续低成本接入**:远程赋权落地时不用重构 service 签名,不用迁移表,不用改 console controller——只新增 Service API endpoint 即可。
2. **`enabled_remote` 一期默认 False = 保守默认**:不给运维误开的机会;真正启用远程路径时再配套审计、限流、API key 模型(否则就是一个半开放的隐式授权通道)。
3. **cookies 不持久化的红线继续成立**:caller 显式携带的 cookies 只在 worker 内存存活,不落日志/不落 DB,与既有明文边界一致(决策 3 and trigger/service-api 决策 8 同源)。

**后果:**

- 一期 console 一键授权 = 配置-动作分离 + enabled_remote 无关;
- 未来远程赋权 = 加 Service API endpoint(读配置 → 校验 enabled_remote → 调同一 service 函数);
- `bulk_authorize` 服务函数成为唯一入口,任何 caller 通道都复用它。

---

## 决策 8【已定稿,2026-11-03,v2 修订】:过期策略回源行级 binding;选择式授权弹窗替代「配置-动作分离」

**背景**:M6 验收通过后用户确认二期修订方向——

1. app 级一张配置表(`default_expires_policy/custom_days`)统一下发所有行的过期策略,「配置感觉不准确」;trigger 侧每行 binding 早已持久化自己的 `user_expires_policy/custom_days`,应按工具维度配置;
2. 「可以有选择的简单点」——授权入口直接弹出工具行列表,每行独立选择过期策略(无法跟随自然寿命的行置灰),而不是先去 ⚙ 配置 Modal 存一份全局策略再触发。

**决策**:

1. **过期策略回源行级 binding**:bulk 重捕获不再读取/下发 app 级 `default_expires_policy/custom_days`;每行的 `(user_expires_policy, custom_days)` 在授权弹窗内逐行编辑,随请求 items 携带,recapture 原位持久化在该行 binding 上(与单行授权完全同语义,决策 2 不变)。从未授权过的新行默认 `follow_cookie`(不可选时 custom_days 30)。
2. **`app_login_binding_bulk_config` 缩容冻结**:`default_expires_policy/custom_days/enabled` 三个字段停用(不再读写;DDL 不动,存量数据保留,后续清理另立任务),`bulk_config_missing` 404 引导路径随之下线——bulk 不再依赖预配置。

> **销账(2026-11-06)**:三个字段随 `AppLoginBindingBulkConfig` model / 两个 bulk_config migration(v3.5 时从未推送,生产从未建表)/ controller / `bulk_config_service` 一并由 commit `3604d938` 全量删除,**无 DDL 或存量数据需要清理**。详见 [login-binding-cookie-is-session-removal](../01-需求池/login-binding-cookie-is-session-removal.md)。
3. **交互形态**:收回决策 4 的「按钮纯触发零弹窗」,改为「按钮 → 选择式授权弹窗」:弹窗列出 App 全部 scope × 工具 × 域名行(eligibility 聚合),默认全选、可逐行去勾,每行独立 (policy, custom_days);⚙ 独立配置 Modal 删除。决策 5 的入口位置(access 页顶部 App 级总按钮)不变。
4. **置灰规则(批量清单免 preview 的保守口径)**:`follow_cookie` 可选 ⇔ `declaration_type='forward' ∧ cookie_natural_ttl_seconds != null`;其余情形(exchange 行、forward 但浏览器侧拿不到自然寿命)置灰,行配置 auto-reset 到 `custom_days`。与 capture-dialog 的 preview 判定同语义,批量清单不做逐行 preview 探测。
5. **payload v2**:`POST .../offline-login-bindings/bulk-authorize` body = `{items:[{scope_type, scope_id, tool_id, registered_domain, declaration_type, user_expires_policy, custom_days?}]}`,空 items → 200 total=0;每行 policy 在 service 层对 binding 行的保存语义上再校验一次(防御 controller 绕过)。

**理由**:行级策略本就持久化在 binding 上(决策 2 原位 UPDATE),app 级统一下发与 trigger 单行管理语义割裂;选择式弹窗一步完成「选范围 + 配策略 + 触发」,比「先配置后触发」链路更短,符合「简单点」。

**后果**:GET/PUT 配置端点缩容为 `enabled_remote` 单字段读写(决策 9);前端删 `BulkConfigModal`,新增 `BulkAuthorizeModal`;契约 §4.1/§4.2、PRD §4 FR-1~FR-3、两份 TRD、任务拆解按 v2 同步修订。

---

## 决策 9【已定稿,2026-11-03,v2 修订】:开放 `enabled_remote` 编辑(只放开开关,无远程通路)

**背景**:用户明确「远程渠道直接打开,只放开开关」——一期把 `enabled_remote` 锁死 False 的保守默认(决策 7)放开为可编辑,但远程调用端点仍不在本需求范围。

**决策**:

1. 配置端点缩容:`PUT /apps/<app_id>/login-binding-bulk-config` payload 仅接受 `{enabled_remote: boolean}`(`extra="forbid"`,传旧字段 → 400 `invalid_param`);GET 响应保留全部字段向后兼容,冻结字段返回存量值。
2. 授权弹窗内提供「启用远程渠道」开关,默认 False,任意可写 console 用户可直接打开——不再有「联系平台管理员」门槛。
3. **本期无任何远程 caller 通路**:console 一键授权不读 `enabled_remote`(本地触发不受闸),Service API 远程端点落地时才回读该闸;鉴权/API key/cookies 字段协议届时另立 ADR(决策 7 的解耦结构不变,`bulk_authorize` 仍是唯一 service 入口)。

**理由**:开关纯释放零新通路;占位开关先可写,避免远程端点落地时再补一轮配置面改动。

**后果**:PRD §8 边界同步更新(「开关可编辑,端点仍后续」);前端配置 UI 从只读 note 改为可写开关。

**同日补充(2026-11-03,需求方要求)**:授权弹窗内的「启用远程渠道」开关 UI 暂时隐藏——远程通路未落地,占位开关先不暴露;`GET/PUT login-binding-bulk-config` 端点与前端 service hook 保留不变,恢复时从 git 历史找回即可。本决策的端点开放语义不受影响。

---

## 决策 10【已定稿,2026-11-03,v2.1 修订;同日 v2.1.1 兜底天数 30 天 → 1 天(用户确认)】:exchange 行 follow_cookie 乐观放开 —— 捕获时无法判定自然寿命则降级天数,不置灰、不判行失败

**背景**:v2 决策 8.4 的置灰规则(`follow_cookie` 可选 ⇔ `declaration_type='forward' ∧ 自然寿命已知`)把 exchange 行一律置灰——批量清单不做逐行 preview,exchange 的 Cookie 自然寿命在授权前无从得知。生产核实发现两条不对称事实:

1. 捕获层 `_parse_captures`(`login_forward_lifecycle.py`)对无 Expires/Max-Age 的 session cookie **本就兜底** `now + default_ttl_seconds`;但单行端点与 bulk 从未接线 `default_ttl_seconds`(恒 0)→ 兜底值恒为 `_EXCHANGE_DEFAULT_TTL_SECONDS`(**1 小时**),`custom_days` 行同样会被这 1h 地板截断;
2. service 层 preview 的 `cookie_is_session` 判定(trigger-login-binding 决策 4 P5)因此成为 dead code——sink 拿到的 items 已在捕获层被降级,`expires_at ≤ 0` 恒不成立,单行弹窗对 exchange 也从未真正置灰。

用户对 exchange 工具的合理预期:follow_cookie 不应置灰;capture 时拿不到自然寿命就降级到一个合理天数,而不是行失败。**兜底天数用户拍板为 1 天**(「如果获取不到,则默认一天」)——保守短绑定,用户需要更长寿命时显式选 `custom_days`。

**决策**:

1. **exchange 行 follow_cookie 乐观放开**:v2.1 起 bulk 弹窗置灰规则收窄为「仅 forward 且浏览器侧无法解析 Cookie 自然寿命」置灰;exchange 行可选 follow_cookie,无 binding 时默认选中(与 forward 行同默认)。
2. **降级语义(捕获层,仅 bulk 路径)**:`_capture_row_in_txn` 对 exchange 行接线 `default_ttl_seconds`——`follow_cookie` → **1 天兜底**(用户确认,保守默认);`custom_days=N` → **以用户天数 N 为兜底**(用户显式指定的期望寿命不被 1h 地板截断)。目标站返回真实 Expires 时捕获层优先级 1 不变,真实寿命胜出;分流 A(recapture)/分流 B(首捕获)同语义;三层 min `_compute_effective_expires_at` 不动。
3. **行内透明化**:选中 follow_cookie 的 exchange 行下方出 caption:「该应用的 Cookie 有效期需在授权时确定;若目标站未提供有效期,将自动按 1 天设置」;选中 custom_days 或置灰行不显示。
4. **单行路径不动**:单行授权弹窗端点行为保持不变(其 `default_ttl_seconds` 缺省 0 → 1h 兜底、`cookie_is_session` dead code 属单行链路存量缺陷,清理另行评估,不在本需求扩散)。

> **销账(2026-11-06,范围 C)**:`cookie_is_session` 已确认恒 `False`(捕获层 session cookie 兜底 `now+3600` + 单行恒不传 `default_ttl_seconds`)并完成删除(后端计算/透传、前端死分支、契约),删除零行为变化;`default_ttl_seconds` 1h 地板截断缺陷保留,已立档 [login-binding-single-path-exchange-ttl-floor](../11-系统缺陷/login-binding-single-path-exchange-ttl-floor.md) 待单独评审修复(用户拍板"先 C 后 A")。
>
> **二次销账(2026-11-06,范围 A,已修复)**:单行链路 1h 地板截断已对本条 v2.1 兜底语义完成对齐——单步 `capture_exchange`/`recapture` exchange 分支按 policy 接线 `_exchange_session_fallback_ttl`(原 `_bulk_exchange_fallback_ttl` 改名共用);两步 preview 不兜底暂存原始项(`expires_at=0`,`natural=null`),confirm 按选定 policy 兜底重写;单行弹窗 `natural=null` 统一禁用 follow_cookie(forward/exchange 同信号,用户拍板"界面上拿不到自然寿命则只允许自定义天数"),API 层直发 follow_cookie 宽松兜底 1 天。缺陷文档已结单。

**理由**:「置灰」把"不知道"转嫁给用户(被迫猜天数),而捕获层的 session cookie 兜底证明系统本可自决;乐观放开 + 文案显式预告降级天数,比置灰更友好;兜底取 1 天是保守默认——降级场景本就少见(目标站不给 Expires),给短绑定让用户尽快显式决策,而不是沉默地给一份长绑定;`custom_days` 行顺带修复被 1h 地板截断的存量缺陷。

**后果**:TRD 前端 §9、后端 TRD §5.5、契约 §12.2 按 v2.1 修订;前端新增 i18n key `authorizeModal.followCookieDegradedHint`;后端 `_capture_row_in_txn` 两个 exchange 调用点接线 `_bulk_exchange_fallback_ttl`(分流 A/B 同规则)。

---

## 决策 11【已定稿,2026-11-03,v2.2 修订】:⚙ 设置入口外置 + 主按钮按已保存行级设置直接执行;行级设置持久化浏览器 localStorage(纯客户端便利态)

**背景**:v2 选择式弹窗(决策 8.3)让每次授权都必须经历「打开弹窗 → 核对/调整 → 提交」三步。用户明确提出:「现在每次都需要打开弹窗,能否在按钮上左边弄一个设置按钮,只有点击设置的时候再弹窗;如果直接点击按钮,就用设置的值直接授权」——高频授权场景要求一步直达,弹窗退化为修改设置时才出现。

**决策**:

1. **入口形态**:access 页入口拆为「⚙ 设置按钮 + 一键授权主按钮」。⚙ 始终打开选择式弹窗(行勾选/行级策略只在弹窗内修改,行为与决策 8.3 一致);主按钮按"上次弹窗提交时保存的行级设置"直接发 POST,不再弹窗。**收回决策 8.3 的「按钮 → 选择式授权弹窗」单一形态**,弹窗语义从「授权动作本体」改为「授权设置的编辑器」。
2. **行级设置持久化浏览器 localStorage**:`bulk-login-binding:authorize-settings` 单 key、按 App 分层,值 = 全量行草稿(`rowKey → {selected, policy, customDays}`,rowKey = `scope_type:scope_id:tool_id:registered_domain`);foxact `createLocalStorageState` 为唯一读写边界(oxlint 禁裸 `window.localStorage`),读侧条目级形状校验(policy ∈ {follow_cookie, custom_days},customDays 整数 1..90,损坏条目丢弃,全部损坏视同"从未设置")。**这是纯客户端便利态,不是权威配置**——权威行级策略仍在各行 binding 上(决策 8.1 不变);localStorage 丢失/换浏览器/清缓存仅退化为打开设置弹窗重新选择,无正确性风险。`app_login_binding_bulk_config` 表保持决策 8.2 的冻结状态,**不为行级设置回表**。
3. **写入时机**:弹窗提交成功(含部分失败)后,把全量行草稿(**含去勾项**)一次性覆盖写入该 App 命名空间;整体失败不落盘(失败尝试不污染下次直达行为)。弹窗打开时以已保存设置回灌(勾选与策略以设置为准,无设置行维持 binding 回源默认)。
4. **直达门禁(全部本地判定,不通过则回退打开设置弹窗)**:无设置、全部去勾、选中行天数非法、eligibility 取数失败。取数在途(进入页面后的首击常撞上 eligibility 查询未完成)**不是失败信号**——挂起本次执行(按钮 loading),查询就绪后自动按设置执行,失败即时回退弹窗,避免首击总被弹窗打断。
5. **saved 与行当前数据冲突的收敛**:saved `follow_cookie` 在授权时失去可选性(如 forward 行自然寿命变不可得)→ 收敛 `custom_days`;`custom_days` 无可用天数 → 回退默认值 30;弹窗与主按钮共用同一 `resolveRowDraft` 规则(authorizable-rows.ts),保证两处行为一致。

**理由**:行级设置的"权威"与"便利"分离——权威在 binding(决策 8.1),便利在 localStorage;弹窗提交即持久化,Durable storage 上的缺失不构成任何服务面/数据面风险,同时避免了为纯前端便利态扩 app 级配置表(决策 8.2 冻结边界不破)。直达门禁确保任何"用户没确认过的行集合"都不会静默发出 —— 这与决策 8.3 引入弹窗的初衷(让用户看见行、显式选择)不冲突,因为直达时跑的行集合恰是用户上一次在弹窗里显式提交过的。

**后果**:TRD 前端 §10、任务拆解 T8 按 v2.2 修订;契约/后端不变(零 API 变更);i18n ×23 增 `settingsButton.label/tooltip`。localStorage Schema version=1,未来如增字段(如行排序、备注)以新 ADR 演进版本号。

---

## 与其他 ADR 的关系

- 决策 1 **呼应** [service-api-login-binding-decisions](./service-api-login-binding-decisions.md) 决策 1/决策 9 的边界,不开 `scope='app'`;
- 决策 1 同时也 **呼应** [trigger-login-binding-decisions](./trigger-login-binding-decisions.md) 的对应条目;
- 决策 4(修订后)、决策 6、决策 7 是本需求的**增量决策**,不反向修订任何既有 ADR;
- 决策 8 收回决策 4 的「按钮纯触发零弹窗」与决策 6 的 app 级过期策略字段(policy 回源行级 binding),决策 9 放开决策 7 的 `enabled_remote` 只读限制;两条同属 2026-11-03 v2 用户确认修订;
- 决策 10 收窄决策 8.4 的置灰口径(exchange 行乐观放开 follow_cookie),降级语义依赖 trigger-login-binding / service-api-login-binding 共用的捕获层 `_parse_captures` 既有兜底机制,不反向修订两者 ADR;
- 决策 11 收回决策 8.3 的「按钮 → 选择式授权弹窗」单一形态(弹窗降级为设置编辑器,主按钮按保存设置直达),并引入 localStorage 行级设置这一纯客户端便利态;不影响决策 8.1(策略权威仍在行 binding)与决策 8.2(配置表冻结);
- 未来远程赋权 Service API 端点落地时,另立 ADR 协商"远程鉴权 / API key / cookies 字段协议",本 ADR 不展开。
