# App 级一键登录态授权 PRD

> 状态: 已完成 | 日期: 2026-11-03(修订:v2 工具维度策略 + 选择式弹窗 + enabled_remote 开放,见 §12;M1-M7 已验收,M7 commit f48d0668)

## 关联文档

- 需求来源: [app-bulk-login-binding](../01-需求池/app-bulk-login-binding.md)
- 决策记录: [app-bulk-login-binding-decisions](../10-决策记录/app-bulk-login-binding-decisions.md)(7 项决策,本 PRD 的方案依据;配置独立持久化与远程开关见决策 6/7)
- 同源领域: [trigger-login-binding](./trigger-login-binding.md)、[service-api-login-binding](./service-api-login-binding.md)
- 加密与回放机制参照: [login-state-forward](./login-state-forward.md)、[login-state-exchange-lifecycle](../03-TRD/login-state-exchange-lifecycle.md)
- 信任边界前置: [agent-service-api](./agent-service-api.md)(决策 2: API Key = App 级完全信任边界)
- TRD: [app-bulk-login-binding-backend](../03-TRD/app-bulk-login-binding-backend.md) / [app-bulk-login-binding-frontend](../03-TRD/app-bulk-login-binding-frontend.md)
- 接口与数据契约: [app-bulk-login-binding](../05-接口与数据契约/app-bulk-login-binding.md)
- 交互与流程: [app-bulk-login-binding](../06-交互与流程/app-bulk-login-binding.md)
- 任务拆解: [app-bulk-login-binding](../07-任务拆解与排期/app-bulk-login-binding.md)

本文档是需求说明,不是当前代码事实。实现前以代码和测试为准。

## 1. 背景

[trigger-login-binding](./trigger-login-binding.md) 与 [service-api-login-binding](./service-api-login-binding.md) 已在两条脱机入口(trigger、Service API)各自闭环 login-state 的持久绑定、KEK 加密、状态机与运行时使用,两个面板的核心交互语义一致:**eligibility 列表 → 行级 preview → 行级 confirm → 落库**。

实际配置视角:一个典型企业级 App 有 3-5 个 trigger × 每个 trigger 关联 1-3 个声明了 `x-login-*` 的工具,再加 1 个 service_api scope。配置者需要:

1. 在 N 个 trigger 面板间来回切换;
2. 每个面板对 M 个 (工具, 域) 行逐一点「授权 → 过期策略 → 确认」;
3. 当 active 行临期时,重复同样的操作。

即使把"N + 1 个面板 × M 行"折叠成一次批量(初版本需求方向),如果**每次点批量按钮都要再选一次过期策略**,配置者的心智负担仍未真正消掉;并且**未来要做"远程赋权"时,根本没有 console UI 可以弹窗询问配置**——配置必须存在于持久层,触发动作必须能脱离 UI 完成。

**本需求的三个硬性前提:**

1. **不引入新 scope、不共享 binding**:`(tenant, scope_type, scope_id, registered_domain)` 是 bind 的最小粒度;本需求只在前面叠加批量协调器与配置持久层。`scope='app'` 是显式 Out of Scope(两个 PRD §8),本需求**不开启该范围**。
2. **配置-动作分离**:配置(过期策略 + 远程开关)独立持久化到 `app_login_binding_bulk_config` 表;按钮是纯触发动作,零弹窗。
3. **为远程赋权铺基础**:`bulk_authorize` 服务函数签名与传输解耦(不依赖 console session);`enabled_remote` 字段预留(一期默认 False),未来 Service API 加端点即可开启。

## 2. 目标

1. **一次配置 + 永久一键**:配置者在 access 页配一次过期策略,以后每次点「一键授权」直接执行,零弹窗。
2. **App 级批量协调**:一次点击完成该 App 下 service_api + 所有 trigger 的所有 (工具, 域) 的捕获;active 行总是重捕获。
3. **失败可见、可重试**:响应聚合成功/失败明细,前端失败后给出列表 + 逐行重试入口。
4. **不破坏现有语义**:两个面板的逐行交互、两个 PRD 的核心状态机/级联/回放链路**零改动**。
5. **为未来远程默认赋权铺路**:`bulk_authorize` 服务函数签名独立于 console session;`app_login_binding_bulk_config.enabled_remote` 字段就位(一期默认 False)。本需求**不**实现远程端点,但结构就位后,远程端点可低成本叠加。

## 3. 用户故事

**US-1 首次配置(配置一次)**

作为 App 持有者,我在 Agent 详情 → access 页顶部看到「一键授权所有登录态」按钮 + 旁边「⚙ 设置」icon。我点设置,弹配置 Modal:

- 过期策略二选一(默认「跟随 cookie 寿命」/「自定义天数」;**平台硬上限 90 天由系统隐含兜底**,不是可选值)
- 自定义天数(policy=custom_days 时必填,1-90)
- 提示:`enabled_remote` 当前关闭,如需远程调用该 App 的一键授权请联系管理员(一期不开放 UI 修改)

我保存配置,toast 提示「配置已保存」。

**验收**:`PUT /console/api/apps/<app_id>/login-binding-bulk-config` 持久化到 `app_login_binding_bulk_config` 表;`updated_by = 我` / `updated_at = 现在`;`enabled_remote` 默认 False。

**US-2 日常一键授权(纯点按钮)**

配置过之后,我回到 access 页顶,点「一键授权所有登录态」按钮。**无任何弹窗**。按钮变为 loading,后端立即按已保存配置批量捕获所有行。完成后 toast 显示「授权完成:成功 X / 失败 Y」+ 失败详情列表(如有)。

**验收**:点击 → 直接调 `POST bulk-authorize`(body 不含 policy),后端从 `app_login_binding_bulk_config` 读 `default_expires_policy/custom_days`;各行 `scope_type / scope_id / account_id` 正确。

**US-3 首次未配置直接点按钮**

我没配置过,直接点了按钮。前端 `POST bulk-authorize` 后端返回 `bulk_config_missing`(404),前端立即打开配置 Modal 引导先保存。

**验收**:无配置不执行任何落库;前端 UX 引导路径明确。

**US-4 批量已配置 App active 行刷新**

我每周点一次按钮"刷新一下"。所有行(含 active)按当前已保存的过期策略重捕获,`effective_expires_at` 重算。

**验收**:重捕获与既有单行 `recapture()` 同语义——**原位 UPDATE**(binding_id 不变,无 INSERT 堆积);一律重算 `effective_expires_at`,无短路跳过。

**US-5 部分失败,逐步重试**

bulk 调用后 10 行成功 2 行失败:

- forward 类型行缺 console cookie → `missing_cookie`
- exchange 类型目标站 401 → `target_rejected`

我在失败列表上逐行点「重试」,走既有单行 `preview → confirm` 路径。

**验收**:失败行保留原状;单行重试与正常单行授权语义一致。

**US-6 多次重复点击**

我不小心连续点了两次按钮。两次请求并发到后端;对同一行 (scope, domain) 触发唯一约束或行锁,无崩溃、无重复 binding。

**验收**:并发安全;无 token_mismatch;前端按钮在请求完成前已是 loading 状态。

**US-7 RBAC 与登出级联不破坏**

- 前端按钮始终渲染(web 侧无权限 hook,与既有 Service API / trigger 面板行为一致);后端 `credential.create` 是唯一权威边界,无权限用户点击得到 403 + 错误提示;
- 登出级联 / 账号 INACTIVE 级联继续工作(覆盖所有 scope,天然包含 bulk 创建的行)。

**验收**:与单行授权同语义。

## 4. 功能需求(Function Requirements)

### FR-1 配置存储(独立表)
> 2026-11-03 v2 修订:`default_expires_policy/custom_days/enabled` 冻结停用,表缩容,见 §12。

新建 model + migration:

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
default_expires_policy: EnumText('follow_cookie'|'custom_days'), NOT NULL
custom_days: Integer, NULL  # 仅 policy='custom_days' 时有值;否则必须 NULL
enabled: Boolean, NOT NULL, DEFAULT TRUE            # console 一键触发总闸(占位, 一期无 UI 改它的入口)
enabled_remote: Boolean, NOT NULL, DEFAULT FALSE    # 决策 7: 远程调用预留,一期关闭
updated_by: StringUUID, NULL                         # 最近修改人
created_at: DateTime, NOT NULL
updated_at: DateTime, NOT NULL
```

**约束**:
- `default_expires_policy` 取值域 = `{'follow_cookie', 'custom_days'}`,**与既有 `UserExpiresPolicy` 代码枚举对齐**(`api/models/offline_login_binding.py:59-68`,`max_cap` 已在 P5 下线,数学等价 `follow_cookie`)
- **平台硬上限默认 90 天**由 `TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS` env 兜底,不是用户可选策略;`custom_days` 也不得超过 90
- `policy != 'custom_days'` 时 `custom_days` 必须为 NULL;`policy='custom_days'` 时必须为 `1..90` 整数
- `enabled_remote=True` 一期不开放 UI/写路径;由 schema 默认值承担 False
- `enabled` 一期默认 True;预留后续 App 暂停一键授权的总闸
- 该表**不**进 App publish/draft 快照;是运维配置,独立于 App 版本

### FR-2 配置读写 console API
> 2026-11-03 v2 修订:端点缩容为 `enabled_remote` 单字段,见 §12。

```
GET /console/api/apps/<uuid:app_id>/login-binding-bulk-config
    → 200 { id, tenant_id, app_id, default_expires_policy, custom_days, enabled, enabled_remote, updated_by, updated_at }
    → 404 bulk_config_not_found(未配置)

PUT /console/api/apps/<uuid:app_id>/login-binding-bulk-config
    Request: { default_expires_policy, custom_days? }
    → 200 { ...同 GET 响应... }
    → 400 invalid_input(策略与 custom_days 不配套)
    → 403 RBAC 不足
```

**鉴权**:`credential.create`(与单行授权一致);tenant 从 session 推。

**读写语义**:PUT 是 upsert(存在更新,不存在创建);GET 未配置返回 404(不隐式默认)。

### FR-3 一键授权触发 console API
> 2026-11-03 v2 修订:payload 改为显式 items、不再读 app 级策略,`bulk_config_missing` 下线,见 §12。

```
POST /console/api/apps/<uuid:app_id>/offline-login-bindings/bulk-authorize
    Request(body): {}   // 空 body,所有参数从配置读
    → 200 {
        summary: { total_rows, succeeded, failed, duration_ms },
        succeeded: [{ scope_type, scope_id, tool_id, tool_title, registered_domain, binding_id, effective_expires_at }],
        failed:    [{ scope_type, scope_id, tool_id, tool_title, registered_domain, reason_code, message }]
      }
    → 404 bulk_config_missing(未配置,前端需引导配置)
    → 403 RBAC 不足
    → 400 bulk_disabled(config.enabled=False)
```

**鉴权**:`credential.create`。

**传输解耦**(决策 6/7):controller 仅做 (a) 鉴权 (b) `cookies = 从 request.cookies 提取所有 forward 类型所需的 cookie_name → value 映射` (c) 调 service。所有领域逻辑在 service。

### FR-4 服务层批量协调器

在 `api/services/offline_login_binding/service.py` 新增:

```python
def bulk_authorize(
    self,
    *,
    app: App,
    tenant_id: str,
    account_id: str,
    cookies: Mapping[str, str],  # caller 显式携带,决定 forward 行能否捕获
    max_concurrency: int = 5,
) -> BulkAuthorizeResult: ...
```

**实现要点**:

1. **配置读取**:`SELECT * FROM app_login_binding_bulk_config WHERE tenant_id AND app_id`,未配置 → 抛 `BulkConfigMissing`;`enabled=False` → 抛 `BulkDisabled`。
2. **策略取值**:从配置行读 `default_expires_policy / custom_days`(不调 console session 或 Flask request)。
3. **枚举**:调 `_list_provider_declarations(app, role=PUBLISHED)`(service_api scope)+ 遍历全部 trigger 调 `_list_provider_declarations(trigger, role=PREVIEW)`(trigger scope),合集 = 全部 (scope, 工具, 域) 行。
4. **分流**:按 `declaration_type` 调既有 `capture_forward` / `capture_exchange`(已 scope 参数化)。
5. **并发控制**:`asyncio.Semaphore(5)` 或线程池 ≤ 5;每行独立事务 + 行锁。
6. **行隔离**:任一行抛异常,捕获 → 归入 `failed` 列表;**不**整体回滚。
7. **cookies 寿命**:仅在函数堆栈内存,**不**写入 `OfflineLoginBinding`(明文只被封到 `wrapped_capture`);**不**落日志。

**signature 备注**:

- **不**接受 `policy / custom_days` 参数(配置在内部读);
- **不**接受 flask request / session 对象(cookies 已抽象成 Mapping);
- **不**触发远程调用(本期无远程入口)。

### FR-5 前端 UI

#### 5.1 access 页顶部主区块

```tsx
// features/agent-v2/agent-detail/access/page.tsx 上方新增

<section data-testid="bulk-login-binding-area" className="flex gap-2">
  <Button
    variant="primary"
    onClick={handleBulkAuthorize}
    disabled={bulkMutation.isPending}
    loading={bulkMutation.isPending}
  >
    🔑 一键授权所有登录态
  </Button>
  <Button
    variant="ghost"
    size="small"
    aria-label="bulk 配置"
    onClick={() => setConfigModalOpen(true)}
  >
    <span className="i-ri-settings-3-line size-4" />
  </Button>
</section>
```

> 前端**不做**权限可见性控制(web 侧无权限 hook,与既有面板一致);后端 `credential.create` 为唯一边界,403 时错误提示。
```

**hover 提示**(减少误触):
- 若已配置:`将按 ${policyLabel} 重捕获 ${N} 个工具/域(${K} 个 trigger + Service API)`
- 若未配置:`尚未配置,点击配置`

**点击行为**:
1. `GET /apps/<id>/login-binding-bulk-config`;
2. 404 → 打开配置 Modal 引导保存;
3. 200 → 直接 `POST /apps/<id>/offline-login-bindings/bulk-authorize` body={};
4. 结果 → toast 摘要 + 失败列表(若有)。

#### 5.2 配置 Modal(独立弹窗)

```
┌─ 一键授权配置 ─────────────────────────────────┐
│                                                │
│ 过期策略:                                       │
│   (●) 跟随 cookie 寿命                          │
│   ( ) 自定义天数 [30] 天 (1-90)                  │
│                                                │
│ 说明:                                           │
│ • 每次点「一键授权」按钮将按此策略批量捕获         │
│   当前 App 下所有脱机入口的登录态                │
│ • 所有行(含 active)都会被重新捕获               │
│ • 当前已配置 X 行                                 │
│ • 远程调用暂未开放(enabled_remote=False)        │
│                                                │
│              [ 取消 ]  [ 保存 ]                 │
└────────────────────────────────────────────────┘
```

**保存后**:
- PUT /apps/<id>/login-binding-bulk-config
- toast.success("配置已保存")
- 下次点主按钮直接生效

#### 5.3 授权结果反馈

- 全成功:`toast.success("授权完成:成功 N 行")`
- 部分失败:`toast.warning("授权完成:成功 X / 失败 Y")` + 失败列表
- 全失败:`toast.error("授权失败:全部 0 行成功")` + 失败列表

**失败详情**(带逐行重试按钮):

```
失败明细:
  ▸ [service_api] 达达业务开放平台 · example.com
    原因:当前会话缺少 thor,请先在目标站登录后再重试  [重试]
  ▸ [trigger: schedule 每天抓数] 达达其他工具 · api.example.com
    原因:目标站拒绝 (401)                       [重试]
```

单行「重试」调既有单行 preview/confirm 接口。

#### 5.4 自动刷新

bulk 完成后 `queryClient.invalidateQueries(['offlineLoginBindings'])` 与 `['triggerLoginBindings'])`,所有 badge 立即新。

i18n:全部文案入 `web/i18n/en-US/agentV2.json`,同步 zh-Hans / zh-Hant / ja-JP。

### FR-6 与服务/回放链路的关系

- **不改** `run_binding` / `login_state` 写入;
- **不改** `http_surface._attach_login_forward_context` 的 source 分流;
- **不改** prepare 查询谓词;
- **不改**任何回放链路。

## 5. 端到端时序

**配置保存(US-1)**:

```
[Browser] 点 ⚙ 设置,改过期策略,点保存
  → PUT /console/api/apps/<id>/login-binding-bulk-config
[Console Controller] RBAC credential.create + payload 校验
  → service.upsert_bulk_config(app, tenant, account, policy, custom_days)
[Service] INSERT or UPDATE app_login_binding_bulk_config
  → 当前配置情况返回
[Browser] toast.success("配置已保存")
```

**一键授权(US-2)**:

```
[Browser] 点「一键授权所有登录态」
  → GET /console/api/apps/<id>/login-binding-bulk-config
   ✓ 200 → POST /console/api/apps/<id>/offline-login-bindings/bulk-authorize, body={}
   ✗ 404 → 打开配置 Modal(本流程退出)
[Console Controller /bulk-authorize]
  → RBAC credential.create
  → cookies = 从 request.cookies 提取 forward 类型所需 cookie 映射
  → service.bulk_authorize(app, tenant, account, cookies)
[Service bulk_authorize]
  → SELECT app_login_binding_bulk_config
     未配置 → 抛 BulkConfigMissing → Controller 翻成 404 bulk_config_missing
  → N 个行 (_list_provider_declarations 枚举)
  → 每行(并发 ≤ 5, 独立事务, 独立行锁):
       capture_forward 或 capture_exchange
       → INSERT offline_login_bindings(scope, domain, ...)
       → 成功归入 succeeded[] / 异常归入 failed[]
  → 返回 BulkAuthorizeResult
[Console Controller] 聚合 → 200 响应
[Browser]
  → toast 摘要(X 成功 Y 失败)
  → 失败列表 + 每行重试
  → invalidateQueries([offlineLoginBindings, triggerLoginBindings])
```

**运行时(prepare / replay,零变化)**:bulk 授权只是把 PG 里的 active 行变多,运行时按既有的"查 scope → 判活 → 解 KEK → 写 run-scoped"逻辑照常读取。

## 6. 非功能需求

- **安全**:
  - cookies 仅在 API worker 内存;bulk 响应**不含** cookie 明文;
  - SSRF allowlist、cookie 域匹配、平台盐派生 KEK 全部不变;
  - 配置 GET 响应**不含** enabled_remote 内部注释或敏感信息(字段返回是 OK 的);
  - 批量调用走既有 console session 鉴权 + CSRF;
  - **不**引入新的 Celery task(同请求内同步执行,与单行授权一致);
  - `enabled_remote=False` 时**禁止**任何远程调用路径走通(service 函数无远程 caller 适配)。
- **性能**:
  - 配置 GET ≤ 50ms(单行查询);
  - bulk-authorize N 行典型 ≤ 30s(N ≤ 20,并发 ≤ 5);
  - eligibility 枚举复用既有 `_list_provider_declarations` 缓存。
- **可用性**:
  - 任一行失败不影响其他行;失败行可单独重试;
  - 配置缺失时 bulk 返回 404,引导前端弹配置 Modal;不静默使用默认值。
- **兼容性**:
  - 单行授权 / 撤销 / 调整过期 API 签名不动;
  - 配置表与 offline_login_bindings 无外键级联,App 删除时配置随行( ON DELETE CASCADE via FK);
  - 现有两个面板全部保留。
- **审计**:
  - `app_login_binding_bulk_config.updated_by/updated_at` 记录配置最近变更;
  - bulk 调用单次写一条结构化日志:`bulk_authorize app=<id> total=N succeeded=X failed=Y duration_ms=...`;
  - 行级失败原因走既有结构化错误日志(无明文)。
- **多租户**:所有查询带 `tenant_id`;配置表与 offline_login_bindings 同 tenant 隔离;没有任何跨租户读路径。

## 7. 验收标准

**配置面:**
- [ ] PUT 配置成功保存;GET 返回一致;`enabled_remote` 默认 False;
- [ ] PUT 更新已有配置,`updated_by/updated_at` 正确刷新;
- [ ] `policy='custom_days'` 但 custom_days=NULL或越界 → 400 invalid_input;
- [ ] `policy != 'custom_days'` 但传了 custom_days → 400 invalid_input;
- [ ] 无 `credential.create` 权限 → 403;
- [ ] GET 未配置 → 404 bulk_config_not_found。

**授权面:**
- [ ] 已配置时:点击按钮 → POST body={} → 后端按配置 policy 批量执行;succeeded/failed 正确聚合;
- [ ] 未配置时点按钮:返回 404 bulk_config_missing;前端弹配置 Modal;
- [ ] `policy='custom_days'`,custom_days=60 → `effective_expires_at - item_expires_at = min(cookie lifetime, 60d, 90d)`;
- [ ] active 行再次点按钮:行被原位重捕获(binding_id 不变,effective_expires_at 按当前时间与配置策略重算),无短路跳过;
- [ ] forward 缺 cookie:该行入 failed,reason_code=`missing_cookie`;
- [ ] exchange 目标站 401:该行入 failed,reason_code=`target_rejected`;
- [ ] 单行重试链路:调既有 preview/confirm,语义一致。

**级联与并发:**
- [ ] 并发两次 bulk:唯一约束/行锁结构化处理,无崩溃无重复 binding;
- [ ] bulk 完成后登出:本次创建的所有 binding 级联 revoked(既有级联机制天然覆盖);
- [ ] bulk 完成后账号 INACTIVE:prepare 判活拒绝,入口照常运作。

**回放链路回归:**
- [ ] bulk 完成后 Service API 调用 `POST /v1/chat-messages` 工具回放成功(streaming + blocking);
- [ ] bulk 完成后 trigger 触发运行,登录态注入正常;
- [ ] 明文 cookie 不出现在任何日志/响应/Celery payload。

**结构预留:**
- [ ] `bulk_authorize` 服务函数依赖注入清晰:不 import flask request/session;cookies 参数为 Mapping;
- [ ] schema 包含 `enabled_remote` 字段,一期默认 False;
- [ ] `enabled_remote=True` 时,系统无任何路径可以未授权调通(本期无远程 caller 路径,仅 schema 就位)。

## 8. 边界(Out of Scope)

与 [app-bulk-login-binding-decisions](../10-决策记录/app-bulk-login-binding-decisions.md) 决策 1/7 一一对应:

- **`scope='app'` 共享级绑定**——两个 PRD §8 已显式 Out of Scope
- **远程调用的 Service API 端点 / API key 模型 / cookies 字段协议**——本需求只铺基础(配置独立化 + `enabled_remote` 占位 + service 函数传输解耦);端点实现是后续需求
- **`allowed_remote_callers` / `last_remote_trigger_at` 等远程扩展字段**——后续需求按需扩展表
- **end_user 级绑定/隔离**——不虚构与 API Key 信任边界冲突的安全边界
- **主动到期提醒**(邮件/站内/Celery beat)——badge 仍是唯一感知手段
- **跨 App 一键**——本需求只覆盖单 App
- **可配置的 active 行处理选项**(仅补缺/仅刷新)——决策 2 明确不给选项,总是重捕获
- **回滚快照 / 撤销 bulk**——尽力而为,失败行保留原状
- **独立重试 API**——单行重试直接走既有 preview + confirm
- **改写 trigger / service-api 面板的单行交互**——全部保留
- **配置 versioning / history**——一期仅最新,`updated_at/updated_by` 提供审计

## 9. 依赖与前置

| 依赖项 | 状态 | 说明 |
|---|---|---|
| [trigger-login-binding](./trigger-login-binding.md) 全套机制 | 已完成 | eligibility/capture_forward/capture_exchange/sink 已 scope 参数化 |
| [service-api-login-binding](./service-api-login-binding.md) | 已完成 | 同上 |
| RBAC `credential.create` | 已实现 | 与单行授权同权限点 |
| 既有 `_list_provider_declarations` | 已实现 | 服务层枚举器 |
| Console session 鉴权 + CSRF | 已实现 | 复用 |
| Alembic migration 基础设施 | 已实现 | 新表,无外键到 apps 之外的复杂关系 |

## 10. 风险

| 风险 | 等级 | 缓解 |
|---|---|---|
| 一次点击触发数十次 SSRF 调用,目标站被压垮/限流 | 中 | 并发 ≤ 5;exchange 行超时控制;失败行原因码返回 |
| 配置-动作分离后弹窗消失,误触成本变低 | **中** | 按钮 hover 显示"将按 X 策略授权 N 行";审计日志记录每次 bulk 调用 |
| 配置误改下次按钮行为偏离预期 | 中 | `updated_by/updated_at` 审计;配置 Modal 显示当前配置 |
| `enabled_remote=False` 但未来实现远程端点时引入凭证/审计漏洞 | **高(未来)** | 本需求已钉死:远程路径实现时另立 ADR,远程实现的鉴权/API key/cookies 字段协议均独立决策 |
| 多 exchange 行并发调目标站 | 中 | 并发 ≤ 5,超时控制,失败行隔离 |
| 长批量请求 console 前端等待过长 | 中 | 后端 N 行耗时可控;前端 loading 明确;失败列表允许后台 refetch |
| 大量行并发写 PG → 行锁堆积 | 低 | 行锁粒度已在单行路径验证 |
| 明文经任何跨进程通道传递 | 禁止 | 明文仅 worker 内存;响应不含明文 |
| 配置者离职 INACTIVE 后 bulk 创建的 binding 残留 | 中 | 登出级联 / 账号 INACTIVE 级联跨 scope 生效,沿用既有机制 |

## 11. 里程碑

| 里程碑 | 内容 | 出口 |
|---|---|---|
| M1 | `app_login_binding_bulk_config` 表 + model + migration + 服务层 upsert/get | schema 单测 + 服务层单测过 |
| M2 | Console 配置读写 API(`GET`/`PUT`) | curl 走通 upsert/get;权限/校验正确 |
| M3 | 服务层 `bulk_authorize` + 行隔离 + 失败聚合 | 服务层单测覆盖 forward / exchange / 部分失败 / 唯一冲突 |
| M4 | Console bulk 端点 + cookies 提取 | curl 走通两种策略 + 未配置 404 |
| M5 | 前端按钮 + 配置 Modal + 失败列表 + 自动刷新 | E2E 走通;hover / 引导 UX |
| M6 | 全部 AC + 现有 trigger / service-api 回归 | §7 全绿 |

里程碑间为依赖链(M1 → M2/M3 并行 → M4 → M5 → M6),不给绝对日期。

## 12. v2 修订(2026-11-03,已过 M6 验收后用户确认)

M1-M6 已验收收口(见 [08-测试验收](../08-测试验收/app-bulk-login-binding.md))。本轮为用户确认的二期修订,方案依据 = [ADR 决策 8/9](../10-决策记录/app-bulk-login-binding-decisions.md)。

### 12.1 收回项

| 原设计 | 收回内容 |
|---|---|
| 决策 4 按钮纯触发零弹窗 + ⚙ 独立配置 Modal | 改为「按钮 → 选择式授权弹窗」一步完成选范围/配策略/触发 |
| 决策 6 app 级 `default_expires_policy/custom_days` 统一下发 | 过期策略回源行级 binding;`default_expires_policy/custom_days/enabled` 三字段冻结停用(DDL 不动,后续清理) |
| `bulk_config_missing` 404 引导流 | bulk 不再依赖预配置,该错误路径与前端 catch 分支删除 |
| 决策 7 `enabled_remote` 只读锁死 | 放开为 UI 可编辑开关(只放开开关;远程端点仍后续,§8 边界不变) |

### 12.2 新增行为

1. **选择式授权弹窗(替代 ⚙ 配置 Modal)**:点「一键授权所有登录态」→ 弹窗列出 App 全部 scope × 工具 × 域名行(service_api + 各 trigger 的 eligibility 聚合);默认全选可逐行去勾;每行独立 `(user_expires_policy, custom_days)`,初始值回源行级 binding(无 binding 默认 follow_cookie,不可选时 custom_days 30);弹窗内含「启用远程渠道」开关(GET/PUT 配置端点读写,仅 `enabled_remote` 单字段)。
2. **每行过期策略随 items 提交**:recapture 后原位持久化在该行 binding 上(与单行授权同语义);service 层对每行 policy 再校验一次。
3. **置灰规则**:`follow_cookie` 可选 ⇔ `declaration_type='forward' ∧ cookie_natural_ttl_seconds != null`;其余置灰并 auto-reset `custom_days`。批量清单不做逐行 preview。
4. **payload v2**:`POST bulk-authorize` body = `{items:[{scope_type, scope_id, tool_id, registered_domain, declaration_type, user_expires_policy, custom_days?}]}`;空 items → 200 total=0;`bulk_config_missing` 下线;`bulk_disabled`(`enabled` 冻结后)不再有意义,随 `enabled` 停用一并下线。

### 12.3 v2 验收(追加到 §7)

- [ ] 弹窗行聚合 = service_api + 全部 trigger 的 eligibility;默认全选,去勾行不执行;
- [ ] 每行策略初始值 = 行级 binding 现有值;编辑后仅影响所选行;recapture 后行 `user_expires_policy/custom_days` 持久化为所选值;
- [ ] forward 且无自然寿命 / exchange 行:`follow_cookie` 置灰,行配置 auto-reset custom_days;
- [ ] payload items 逐行独立策略,service 层非法组合(policy/custom_days 不一致)→ 400 invalid_policy;
- [ ] 空 items → 200 total_rows=0;POST 不再返回 `bulk_config_missing`;
- [ ] 「启用远程渠道」开关 PUT 持久化,GET 回读一致;console 一键授权不读该闸。

## 13. v2.2 修订(2026-11-03,用户提出「设置按钮与直接授权分离」)

M7(v2/v2.1)已验收。用户反馈:每次授权都要开弹窗,高频场景过重——「在按钮上左边弄一个设置按钮,只有点击设置的时候才弹窗;直接点击按钮就用设置的值直接授权」。方案依据 = [ADR 决策 11](../10-决策记录/app-bulk-login-binding-decisions.md)。

### 13.1 收回项

| 原设计 | 收回内容 |
|---|---|
| 决策 8.3「点主按钮 → 选择式授权弹窗」 | 入口拆分:⚙ 设置按钮(始终开弹窗)+ 主按钮(按已保存设置直接授权);弹窗从"授权动作本体"降级为"授权设置的编辑器" |

### 13.2 新增行为

1. **⚙ 设置 + 主按钮直达**:主按钮按"上次弹窗提交时保存的行级选择(勾选 × 过期策略)"直接发 POST;⚙ 打开选择式弹窗修改并保存设置。
2. **行级设置持久化浏览器 localStorage**(含去勾项,提交成功才落盘,整体失败不落盘);这是纯客户端便利态——权威策略仍在各行 binding(决策 8 不变);丢失设置仅退化为打开弹窗重选。
3. **直达门禁**:无设置 / 全部去勾 / 天数非法 / 取数失败 → 回退打开设置弹窗;取数在途(刚进页面的首击)→ 按钮 loading 挂起,查询就绪后自动按设置执行,不再被弹窗打断。
4. **弹窗回灌**:打开弹窗时勾选与策略以已保存设置为准,无设置行维持回源 binding 默认。

### 13.3 v2.2 验收(追加到 §7)

- [x] 有已保存设置时点主按钮:不弹窗,直接 POST,items = 保存的勾选 × 行级策略(去勾行不发);
- [x] 无设置 → 点主按钮回退打开设置弹窗;任一选中行天数非法、设置全部去勾 → 同样回退;
- [x] 提交成功(含部分失败)→ 全量行草稿落 localStorage;关闭再开弹窗,勾选与策略按保存值回灌;
- [x] 取数未就绪时首击 → 按钮 loading,查询就绪后自动执行(冷缓存烟测:零弹窗 POST 10/10);
- [x] 保存的 follow_cookie 在授权时已不可选 → 收敛 custom_days 执行,不静默失败。

## 相关决策

- [ADR: App 级一键授权(本需求 11 项决策)](../10-决策记录/app-bulk-login-binding-decisions.md)
- [ADR: Service API 登录态绑定(9 项决策,机制平移基准)](../10-决策记录/service-api-login-binding-decisions.md)
- [ADR: trigger-login-binding 决策(机制本源)](../10-决策记录/trigger-login-binding-decisions.md)
- [ADR: agent-service-api 决策 2(API Key 信任边界)](../10-决策记录/agent-service-api-decisions.md)
