# App 级一键登录态授权(跨 scope 批量捕获协调器 + 持久化配置)

> 状态: 进行中 | 日期: 2026-11-03(v2 修订:行级策略回源 + 选择式弹窗 + enabled_remote 开放,决策 8/9)

## 关联文档

- 前置(同源领域): [trigger-login-binding](./trigger-login-binding.md)、[service-api-login-binding](./service-api-login-binding.md)
- 前置(加密与回放机制参照): [login-state-forward](./login-state-forward.md)、[login-state-exchange-lifecycle](./login-state-exchange-lifecycle.md)
- 决策记录: [app-bulk-login-binding-decisions](../10-决策记录/app-bulk-login-binding-decisions.md)(本需求的议题收敛处;配置独立持久化与远程开关预留见决策 6/7)
- PRD: [app-bulk-login-binding](../02-PRD/app-bulk-login-binding.md)
- TRD: [app-bulk-login-binding-backend](../03-TRD/app-bulk-login-binding-backend.md) / [app-bulk-login-binding-frontend](../03-TRD/app-bulk-login-binding-frontend.md)
- 接口与数据契约: [app-bulk-login-binding](../05-接口与数据契约/app-bulk-login-binding.md)
- 交互与流程: [app-bulk-login-binding](../06-交互与流程/app-bulk-login-binding.md)
- 任务拆解: [app-bulk-login-binding](../07-任务拆解与排期/app-bulk-login-binding.md)

---

## 一句话

为已配置至少一个声明了 `x-login-*` 工具的 App 提供**配置-动作分离**的一键授权:**配置**(过期策略 + 远程开关)独立持久化到独立表,**按钮**纯触发——配置一次后每次点击零弹窗直接执行;**不引入新 scope、不共享 binding**,每行仍按所属 scope 独立落库、独立台账、独立 badge、独立过期与撤销。同时**为未来远程调用默认赋权预留基础**(`enabled_remote` 开关 + 服务层与传输解耦)。

## 优先级

**P2(操作效率 + 远程基础)**——[trigger-login-binding](./trigger-login-binding.md) 与 [service-api-login-binding](./service-api-login-binding.md) 已把"用户不在场"的登录态绑定在 trigger 与 Service API 两条入口各自闭环,但配置体验是 N+1 个面板 × M 行的重复点击。一次性批量授权把这个缩成一次;**配置-动作分离**进一步把"每次点按钮都要选过期策略"也消掉——这是为未来"远程 caller 携带 cookies 调 Service API 即默认赋权"铺路(那时根本没有 console UI 可弹窗,配置必然要在持久层)。

## 背景(实证)

### 现状:配置成本随入口膨胀且每次都得重新做决策

- Service API 面板:[service-api-access-card.tsx:99](../../../web/features/agent-v2/agent-detail/access/components/service-api-access-card.tsx) 通过 `OfflineLoginBindingModal` 打开 eligibility;每行独立授权,每次点都要重选过期策略。
- Trigger 面板:[web/app/components/app/overview/trigger-login-binding/](../../../web/app/components/app/overview/trigger-login-binding/) 每个 trigger 一个面板,同样问题。
- 后端 service 已参数化 `(scope_type, scope_id)`:[api/services/offline_login_binding/service.py:297](../../../api/services/offline_login_binding/service.py),eligibility/capture_forward/capture_exchange 全部 scope 化。

### 领域判断 1:跨 scope 批量协调 ≠ `scope='app'` 共享绑定

[service-api-login-binding-decisions](../10-决策记录/service-api-login-binding-decisions.md) 决策 1 已明确"scope = 入口专属级 `'trigger' | 'service_api'`,无 app 共享级";"app 共享级"作为**后备需求**被显式延迟。本需求**与"app 共享级"是两件不同的事**:

| | App 共享级(scope='app') | 本需求(一键批量协调器) |
|---|---|---|
| 存储 | 一域一行,跨入口共享 | 每 (scope, 工具, 域) 仍各一行 |
| 撤销粒度 | 一撤全撤 | 按 scope 独立撤销 |
| 授权人归属 | 单一 account_id,多人协作语义模糊 | 每行独立 account_id,审计清晰 |
| Prepare 查询 | 需要"特异性查询 → 兜底共享"两层逻辑 | 现有等值查询不变 |
| 与现有 PRD §8 关系 | **明确 Out of Scope** | **不违反**,纯增量协调层 |

### 领域判断 2:配置是独立领域对象,不是 App 属性

「一键授权」的**配置**(过期策略、远程开关、未来的扩展)与「一键触发动作」是两件事。配置有生命周期(创建/修改/审计)、有版本(updated_at/by)、有权限(谁能改),它**不是 App 本体的属性**。把它塞到 `apps` 表会污染 App 核心 model 的 updated_by/updated_at 语义;把它塞 JSON 列则失去类型和审计。它值得独立一张表。

### 领域判断 3:远程调用 = caller 携带 cookies 调 Service API

「远程默认赋权」的真实可实现形态是:**外部 caller 显式携带用户 cookies 字符串调用 Service API,服务侧用 App 已保存的默认配置受托执行 bulk 授权,cookies 仅在内存存活,不持久化**。这要求:

- bulk_authorize 服务函数与传输层解耦(不依赖 console session,可由任何 caller 携带凭证触发)
- 配置必须独立持久化,且 caller 端可读
- App 持有人有显式开关决定是否允许远程触发(`enabled_remote`,默认关闭、保守)

## 范围

**在范围内:**

- **配置层**:新建独立表 `app_login_binding_bulk_config`(主键 = `(tenant_id, app_id)`),字段 `default_expires_policy / custom_days / enabled / enabled_remote(预留, 默认 False) / updated_by / created_at / updated_at`。`default_expires_policy` 取值只两种:`follow_cookie` / `custom_days`;**平台硬上限(默认 90 天)由 `TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS` env 隐含兜底**,不是用户可选策略(`UserExpiresPolicy` 代码枚举已不含 `max_cap`,P5 下线)
- **配置读写 console API**:`GET/PUT /console/api/apps/<app_id>/login-binding-bulk-config`,RBAC `credential.create`(与单行授权一致)
- **触发动作 console API**:`POST /console/api/apps/<app_id>/offline-login-bindings/bulk-authorize`,**body 不再传 policy/custom_days**,服务侧从已保存配置读取
- **服务层**:`OfflineLoginBindingService.bulk_authorize(app, tenant, account, cookies)` 与传输解耦;cookies 由 caller 显式传入
- **Console UI**:access 页顶部「一键授权」按钮 + 旁边独立「设置」icon 打开配置 Modal;按钮点击 = 读配置 + 调 bulk
- **首次未配置时的引导**:点按钮发现无配置时直接展开配置 Modal 提示先保存配置
- **尽力而为语义**:任一行失败不阻塞其他行;失败行保留原状,行级原因码附上,失败列表可单独重试
- **接入既有段点**:RBAC 仍走 `credential.create`;登出级联/账号 INACTIVE 级联语义不变
- **active 行总是重捕获**:行为语义最单纯;重捕获与既有单行 `recapture()` 同语义(原位 UPDATE,binding_id 不变)
- **远程调用预留**:服务层 `bulk_authorize` 签名不依赖 console session;`enabled_remote` 字段就位(默认 False);未来 Service API 加端点时只需配上身

**不在范围内:**

- **app 共享级 `scope='app'` 绑定**——两个 PRD §8 已显式 Out of Scope,本需求不开启该范围
- **主动到期提醒**(邮件/站内/Celery beat)——仍由 console badge 兜底
- **end_user 级绑定**——与 API Key 信任边界一致,不虚构安全边界
- **绕过 RBAC**——批量操作的鉴权仍走 `credential.create`
- **跨 App 一键**(本需求只针对单 App)
- **改写现有两个面板的逐行交互**
- **远程赋权 Service API 端点的实现**——本需求只铺基础(配置独立化 + `enabled_remote` 占位),端点实现是后续需求
- **配置 versioning / history**——一期仅 latest,`updated_by/updated_at` 提供最新变更审计
- **远程 caller 列表/凭证管理**(`allowed_remote_callers` 等)——后续需求按需扩展表

## 动机与边界

**动机 1(操作效率)**:企业级 App 的入口数量与工具声明数量都在膨胀,"N+1 个面板 × M 行"的重复点击是实际配置痛点;一键化将"是否配置过全部入口"从"运维自己记忆"变成"产品显式给出答案"。

**动机 2(为未来远程赋权铺路)**:如果未来要做"Service API caller 携带 cookies → 自动批量授权",前提是配置不能每次靠 UI 弹窗获得。配置独立持久化 + 服务函数与传输解耦 + `enabled_remote` 开关就位后,后续只需新增一个 Service API 端点:"读取该 App 的 bulk 配置 → 校验 enabled_remote → bulk_authorize(app, cookies)"——这是本需求的核心结构性价值。

**边界**:

1. **不开 `scope='app'`**,不加 prepare union 分支,不改回放链路。
2. **明文边界仍守 trigger / service-api 决策 8**:cookies(无论 forward 还是 exchange)仅在 API worker 内存存活,不落日志、不进 Celery、不经 API 返回;bulk 响应只带元数据。
3. **每 scope 独立语义不变**:台账 / badge / 过期策略 / 撤销仍按 `(tenant, scope_type, scope_id, domain)` 独立,任何一行的状态机不受其他行影响。
4. **失败行保持原状**,不与成功行互相覆盖。
5. **配置变更不视作 App 发布**:`app_login_binding_bulk_config` 是运维配置,不进入 App 版本快照;App 的 publish 状态与本配置独立。
6. **`enabled_remote=False` 时**本功能与"仅 console 手动触发"完全等价,远程路径不存在;`enabled_remote=True` 时仍要求 caller 显式携带 cookies,cookies 不会被持久化。

## 关键设计点(决策详情见 ADR)

| 议题 | 选择 | 理由 |
|---|---|---|
| 绑定粒度 | **跨 scope 批量触发,每 scope 一份**(不引入 `scope='app'`) | 撤销粒度、account 归属、prepare 查询复杂度三重优势;现有 PRD §8 不破 |
| active 行处理 | **总是重捕获**(不给选项) | 配置者真正意图大多是"刷新一遍到一致状态",单次操作语义最单纯 |
| 失败语义 | **尽力而为**:成功行写库,失败行保留原状 | 任一 forward 缺 cookie / exchange 目标站超时都不应阻塞其他行 |
| 交互形态 | **配置-动作分离**:配置独立持久化到独立表,按钮纯触发,零弹窗 | 每次弹窗问过期策略是冗余心智负担;为未来远程调用铺路(那时根本没有 UI) |
| 过期策略取值 | **`follow_cookie` / `custom_days` 二选一**;90 天硬上限由 TTL_CAP env 兜底,不是 policy | 与既有 `UserExpiresPolicy` 代码枚举对齐,`max_cap` 已 P5 下线(数学等价 follow_cookie) |
| 配置存储 | **独立表 `app_login_binding_bulk_config`** | 不污染 App 主 model 的 updated_by/updated_at;字段演化零成本;独立审计 |
| 远程调用铺垫 | **服务层与传输解耦 + `enabled_remote` 字段预留**(默认 False) | 本需求内不开远程路径,但结构上不留债 |
| 按钮入口 | **access 页顶部**(独立于各 Card)+ 独立「设置」icon | 与"App 级"语义对齐;配置与动作入口分离 |
| 后端批量执行 | **后端合并 capture+confirm 两步**;服务函数统一协调 | 逐行 preview 在批量场景失效;减少 N 次 HTTP 往返 |

## 依赖

| 依赖项 | 状态 | 说明 |
|---|---|---|
| [trigger-login-binding](./trigger-login-binding.md) 全套机制(eligibility / capture_forward / capture_exchange / sink) | 已完成 | 服务层已 `(scope_type, scope_id)` 参数化 |
| [service-api-login-binding](./service-api-login-binding.md) | 已完成 | 同上 |
| RBAC `credential.create` | 已实现 | 复用现有权限点 |
| Console 鉴权链(`/console/api`) | 已实现 | 复用 |
| Alembic migration 基础设施 | 已实现 | 新建一表(无外键到 apps cascade 之外的复杂关系) |

## 风险(TRD 阶段逐项回表)

| 风险 | 等级 | 缓解 |
|---|---|---|
| 误触按钮导致大批量重捕获(配置-动作分离后弹窗消失,确认成本变低) | **中** | 按钮点击必须有 confirmation(或显式 count);审计日志记录每次 bulk 调用;Modal/Toast 显式列出范围(若需要可加一个 hover tooltip "将授权 N 行、覆盖 K 个 trigger") |
| forward 类型的 cookie 不在 console 请求头 → 整行失败 | 中 | 行级错误码 `missing_cookie`,失败列表逐行展示,支持单独重试 |
| 多 exchange 行并发调目标站 → 目标站限流或超时 | 中 | 服务层并发有界(建议 ≤ 5),任一失败不影响其他行 |
| 长批量请求 console 前端超时 | 中 | 后端逐行落库;响应返回前已完成;失败列表给出具体行,前端可让 eligibility refetch |
| 配置误改导致下次按钮触发行为偏离操作者预期 | 中 | `updated_by/updated_at` 审计;配置 Modal 显示当前配置,改动需显式保存 |
| 未来远程调用开启后,远程 caller 携带 cookies 直接持久化 | **禁止** | 本需求已钉死:cookies 仅用于本次调用,只在 worker 内存存活,不落任何持久层/日志;Service API 端点实现时再单独立 ADR |
| `enabled_remote=True` 但远程 credentials 模型未建好 | 低 | 一期禁止远程路径(默认 False);远程 Service API 端点实现时配套 permissions / API key 模型 |
| 与单行授权并发执行 → 行级竞争 | 低 | `(tenant, scope_type, scope_id, registered_domain)` 唯一约束 + 行锁,场景收敛 |
| 明文经任何跨进程通道传递 | 禁止 | 明文仅在 API worker 内存;响应不含 cookie 明文 |

---

## v2 追加诉求(2026-11-03,M6 验收后用户确认)

1. **远程渠道直接打开**(只放开开关):`enabled_remote` 从只读锁死放开为 UI 可编辑;远程调用端点仍后续需求。
2. **授权配置按工具维度**(与 trigger 单行管理一致):收回 app 级单配置统一下发;过期策略回源行级 binding,授权入口改为选择式弹窗——每行(scope × 工具 × 域名)独立编辑过期策略、可勾选范围;无法跟随自然寿命的行置灰(auto-reset custom_days)。

收敛处:[ADR 决策 8/9](../10-决策记录/app-bulk-login-binding-decisions.md);[PRD §12](../02-PRD/app-bulk-login-binding.md);[任务拆解 T7](../07-任务拆解与排期/app-bulk-login-binding.md)。
