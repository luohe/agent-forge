# App 级一键登录态授权 — 任务拆解与排期

> 状态: 已完成 | 日期: 2026-11-03(v2 修订追加 M7,见文末;M1-M7 已验收;v2.1 决策 10 与远程开关 UI 隐藏随 M7 一并落地)

## 关联文档

- PRD: [app-bulk-login-binding](../02-PRD/app-bulk-login-binding.md)(§7 验收 / §11 里程碑基准)
- 后端 TRD: [app-bulk-login-binding-backend](../03-TRD/app-bulk-login-binding-backend.md)
- 前端 TRD: [app-bulk-login-binding-frontend](../03-TRD/app-bulk-login-binding-frontend.md)
- 接口契约: [app-bulk-login-binding](../05-接口与数据契约/app-bulk-login-binding.md)
- 交互与流程: [app-bulk-login-binding](../06-交互与流程/app-bulk-login-binding.md)
- 决策记录: [app-bulk-login-binding-decisions](../10-决策记录/app-bulk-login-binding-decisions.md)

**执行约定**(与项目记忆一致):

- 分支 `feat/app-bulk-login-binding`;
- **每完成一个里程碑独立 commit,不 push**(是否推送由用户决定);
- 绕过 hooks(`-n` / `--no-verify`)禁止;
- backend / frontend 的 M 完成后跑验收命令(见每项验收列)。

## 任务总览

| ID | 里程碑 | 内容 | 依赖 | 验收命令 |
|---|---|---|---|---|
| T1 | M1 | Migration + Model + BulkConfigService + 单测 | — | `uv run --project api pytest api/tests/unit_tests/services/offline_login_binding/test_bulk_config_service.py -q` |
| T2 | M2 | Console GET / PUT 配置端点 + Controller 测试 | T1 | `uv run --project api pytest api/tests/unit_tests/controllers/console/app/test_login_binding_bulk_config.py -q` + curl 手核 |
| T3 | M3 | Service `bulk_authorize` + 行分流 + 失败映射 + 单测 | T1(M2 可并行)| `uv run --project api pytest api/tests/unit_tests/services/offline_login_binding/test_bulk_authorize.py -q` |
| T4 | M4 | Console POST bulk-authorize 端点 + 错误翻译 + Controller 测试 | T2 + T3 | `uv run --project api pytest api/tests/unit_tests/controllers/console/app/test_offline_login_bindings_bulk.py -q` + curl 手核 |
| T5 | M5 | 前端 REST 层 + BulkLoginBindingArea(按钮 + 配置 Modal + 失败列表)+ i18n ×23 | T2 + T4 | `pnpm --dir web typecheck && pnpm --dir web lint && pnpm --dir web test -- bulk-login-binding` |
| T6 | M6 | 全量回归 + 契约勾对(PRD §7)+ 文档状态收口 | T1-T5 | `dev/reformat && dev/ty-check` + 后端既有 offline_login_binding 单测全量 + PRD §7 全勾 |

里程碑依赖链:`T1 → (T2 ∥ T3) → T4 → T5 → T6`。

## T1 — M1 配置表 + Model + 配置服务(后端)

**改动文件**:

- `api/migrations/versions/<new>_add_app_login_binding_bulk_config.py`(新建;`down_revision` = 当时 head)
- `api/models/app_login_binding_bulk_config.py`(新建)
- `api/models/__init__.py`(注册)
- `api/services/offline_login_binding/bulk_config_service.py`(新建)
- `api/tests/unit_tests/services/offline_login_binding/test_bulk_config_service.py`(新建)

**要点**(详§后端 TRD §2/§3):

- 表无 ForeignKey(对齐 `offline_login_bindings` 风格);
- 复用 `UserExpiresPolicy`,不新枚举;
- `upsert` 用 `SELECT ... FOR UPDATE` + INSERT/UPDATE;并发首配置由唯一约束兜底;
- policy × custom_days service 层再校验(防御 controller 绕过),不一致抛 `BulkConfigInvalidPolicyError`。

**单测必须包含**:

- 首次 upsert → INSERT;再次 upsert → UPDATE,`updated_by/updated_at` 刷新;
- `get_by_app` 无行 → None;`require` 无行 → `BulkConfigMissingError`;
- 联合校验:`custom_days=None ∧ policy=custom_days` / `custom_days=60 ∧ policy=follow_cookie` 都抛 `BulkConfigInvalidPolicyError`;
- 两个并发 upsert 同 (tenant, app) 最终只存一行(唯一约束兜底);
- migration `upgrade head` / `downgrade -1` 双向往返(CI 跑)。

**Commit**:`feat(app-bulk-login-binding): M1 配置表 + model + bulk_config_service`

## T2 — M2 Console 配置读写(后端)

**改动文件**:

- `api/controllers/console/app/login_binding_bulk_config.py`(新建)
- `api/controllers/console/app/__init__.py`(import 注册)
- `api/tests/unit_tests/controllers/console/app/test_login_binding_bulk_config.py`(新建)

**要点**(详§后端 TRD §4、契约 §4/§5):

- 装饰器链 5 层;GET 用 `CREDENTIAL_USE`,PUT 用 `CREDENTIAL_CREATE`;
- Pydantic payload `extra="forbid"`;未知字段 / 未知 policy / 越界 custom_days → 400 `invalid_param`(ExternalApi ValueError handler);
- 联合校验失败 → 400 `invalid_policy`;
- GET 未配置 → 404 `bulk_config_not_found`;
- 响应字段全集:id / tenant_id / app_id / policy / custom_days / enabled / enabled_remote / updated_by / created_at(ISO8601)/ updated_at。

**curl 手核清单**:

```
GET /console/api/apps/<id>/login-binding-bulk-config            → 404 bulk_config_not_found
PUT follow_cookie                                               → 200, enabled_remote=false
PUT { policy: custom_days, custom_days: 30 }                    → 200
GET                                                              → 200,字段与 PUT 一致
PUT { policy: custom_days, custom_days: null }                  → 400 invalid_policy
PUT { policy: "max_cap", custom_days: null }                    → 400 invalid_param
(PUT 无 credential.create 权限的账号)                            → 403
```

**Commit**:`feat(app-bulk-login-binding): M2 配置 GET/PUT console 端点`

## T3 — M3 服务层 bulk_authorize(后端,核心)

**改动文件**:

- `api/services/offline_login_binding/service.py`(新增静态方法,不动既有方法)
- `api/services/offline_login_binding/bulk_types.py`**或**直接放 `service.py` 内 —— `_BulkRowInput / BulkRowSuccess / BulkRowFailure / BulkAuthorizeResult` dataclass(实施时按现有分层习惯定)
- `api/tests/unit_tests/services/offline_login_binding/test_bulk_authorize.py`(新建)

**要点**(详§后端 TRD §5):

- 签名 `bulk_authorize(*, app, tenant_id, account, cookies: Mapping[str,str], session, desired_config_loader=None) -> BulkAuthorizeResult`;
- **串行**,Session 由 caller 注入,函数内不 commit,`begin_nested()` 行级 SAVEPOINT;
- `_list_eligibility_all_scopes`:先 service_api(`runtime_role=PUBLISHED`)再循环 `AppTrigger`(直查,`runtime_role=None`);
- `_capture_row_in_txn` 分流:`current_binding` 为 None → `capture_forward/exchange`;否则 `recapture()`(先 `load_declaration`,exchange 还要 `load_exchange_url`);
- 决策 2:无短路、无选项,一律 recapture;
- 失败映射:`MissingCookieError / ToolSSRFError / ToolInvokeError(msg substr)/ OfflineLoginBindingError / Exception` → `missing_cookie / ssrf_blocked / target_rejected|target_unreachable / internal_error`;
- `IntegrityError` 安全网:`retry_after_conflict=True` 重查 binding → recapture;
- 审计 `logger.info("bulk_authorize tenant=%s app=%s total=%d succeeded=%d failed=%d duration_ms=%d")`。

**单测必须包含**(每条都是验收项):

- forward-only ×3(service_api + 2 trigger)全成功,断言 `OfflineLoginBinding` 落库 + 行 scope 正确;
- exchange-only ×2(`perform_exchange_fn` mock)全成功;
- 混合:1 forward OK + 1 forward `MissingCookieError` + 1 exchange `ToolInvokeError("状态码: 401")` → 1 succeeded + 2 failed,reason_code 精确;
- `ToolSSRFError` → `ssrf_blocked`;
- active 行一律 recapture:`binding.id` 不变,`effective_expires_at` 重算;
- revoked 行 → recapture 重置 status=active,清 revoked_*;
- 单行失败 SAVEPOINT:失败行 rollback,**其他行 flush 保留**(commit 后其他行仍在库);
- 未配置 → `BulkConfigMissingError`;`enabled=False` → `BulkDisabledError`;
- 审计日志 `caplog` 断言:**无** cookies dict 出现在 logger 调用参数;
- 异常路径:某行飞 `DeclarationNotFoundError` → 只该行 `internal_error`,其他行照常。

**Commit**:`feat(app-bulk-login-binding): M3 服务层 bulk_authorize 协调器`

## T4 — M4 Console bulk-authorize 端点(后端)

**改动文件**:

- `api/controllers/console/app/offline_login_bindings.py`(追加 `OfflineLoginBindingBulkAuthorizeResource` + `BulkConfigMissingHTTPError` + `BulkDisabledHTTPError`)
- `api/tests/unit_tests/controllers/console/app/test_offline_login_bindings_bulk.py`(新建)

**要点**(详§后端 TRD §7、契约 §4.3/§5.3/§6):

- 装饰器链 5 层,`CREDENTIAL_CREATE`;
- controller 持 Session(`Session(db.engine, expire_on_commit=False)`),成功后 `session.commit()`,异常 `session.rollback()`,`finally session.close()`;
- 错误翻译:`BulkConfigMissingError` → 404 `bulk_config_missing`;`BulkDisabledError` → 400 `bulk_disabled`;
- 响应 `summary.duration_ms` int;succeeded/failed 全字段;
- 禁止在响应或日志中出现 cookie 明文。

**Commit**:`feat(app-bulk-login-binding): M4 bulk-authorize console 端点`

## T5 — M5 前端按钮 + 配置 Modal + 失败列表

**改动文件**(详§前端 TRD §模块结构):

- `web/service/bulk-login-binding.ts`(新建)
- `web/features/agent-v2/agent-detail/access/page.tsx`(插入 `<BulkLoginBindingArea appId={appId} />`)
- `web/features/agent-v2/agent-detail/access/components/bulk-login-binding/`(4 组件 + 3 测试)
- `web/i18n/{23 个 locale}/agent-v-2.json`(扁平 dot key)

**要点**:

- 按钮**始终渲染**;禁用态只来自 `bulkMutation.isPending`;
- 点击只发一次 POST(无 GET 预检);404 → 打开配置 Modal;
- 配置 Modal 二选一 RadioGroup;`custom_days` 联合校验 inline;
- 失败列表 reason_code 文案见前端 TRD §4;
- 单行重试复用 `usePreview/ConfirmOfflineLoginBinding` / `usePreview/ConfirmTriggerLoginBinding`;
- invalidate 前缀 `['offline-login-binding-eligibility']` 与 `['trigger-login-binding-eligibility']`,**不**失效配置 key;
- i18n 23 locale 全量,非主要 locale 以 en-US 文案打底。

**验收命令**:

```
pnpm --dir web typecheck
pnpm --dir web lint
pnpm --dir web test -- bulk-login-binding
```

**手测清单**(前端 TRD §验证方式,全部跑通才能勾 M5):

1. 首次未配置 → 点按钮 → 打开配置 Modal → 保存 → 再点 → toast 成功
2. 已配置 → 点按钮 → 单次 POST → toast 摘要
3. forward 缺 cookie → 失败列表 missing_cookie → 单行 [重试] 成功
4. 改配置(custom_days → follow_cookie)→ 再点 → badge 时间按新策略
5. 无权限账号 → 点按钮 → 403 toast

**Commit**:`feat(app-bulk-login-binding): M5 前端一键授权面板`

## T6 — M6 验收回归

**全量命令**:

```
uv run --project api pytest api/tests/unit_tests/services/offline_login_binding -q
uv run --project api pytest api/tests/unit_tests/controllers/console/app -q
pnpm --dir web typecheck && pnpm --dir web lint && pnpm --dir web test -- bulk-login-binding
dev/reformat && dev/ty-check
```

**PRD §7 验收清单逐项勾**:

- 配置面 6 条 / 授权面 7 条 / 级联与并发 3 条 / 回放链路回归 3 条 / 结构预留 3 条;
- 任何一条未过 → 不勾、不 commit M6,先回炉。

**回放链路回归(PRD §7 关键项)必须人工跑通**:

- bulk 后用 Service API 调一个声明 `x-login-forward` 的工具(streaming + blocking 双模);
- bulk 后让一个 trigger 触发一次运行,登录态注入正常;
- 抓任意一条 `bulk_authorize` 日志,逐字断言无明文。

**状态收口**:

- 三份文档(`02-PRD` / `03-TRD backend&frontend` / `05-契约` / `06-交互与流程` / `07-任务拆解`)/ `10-决策记录` 头部状态改为 `已完成`,日期更新。

**Commit**:`docs(app-bulk-login-binding): M6 验收勾对 + 状态收口`

## 时间预算(仅供参考,不作承诺)

- T1 ≈ 0.5 天(model + service 薄)
- T2 ≈ 0.5 天(controller 薄;读 RBAC / wraps 习惯)
- T3 ≈ 1.5 天(核心复杂度所在:SAVEPOINT / recapture 复用 / 失败映射)
- T4 ≈ 0.5 天
- T5 ≈ 1.5 天(组件 + i18n ×23 + 测试)
- T6 ≈ 0.5 天(回归 + 勾对 + 收口)

合计 ≈ 5 个工作日。

## 不做(与 PRD §8 / §11 一致)

- 远程 Service API 入口(v2 已开放 `enabled_remote` UI 写入口,仅开关)
- 异步化 bulk(Celery);scan 超预算另立需求
- `scope='app'`;主动到期提醒;跨 App 一键;配置 versioning


## T7 — M7 v2:行级策略 + 选择式授权弹窗 + enabled_remote 开放(2026-11-03)

**依据**:ADR 决策 8/9;PRD §12;契约 §12;两份 TRD v2 修订节。

**后端**:
- `bulk_authorize` 改 items 驱动(service.py);`BulkAuthorizeItem` dataclass + 联合校验 + 去重;
- controller payload v2(`items` Pydantic,extra=forbid);`bulk_config_missing`/`bulk_disabled` 下线;
- 配置端点缩容 `{enabled_remote}`;bulk_config_service 缩容;
- 单测:items 校验(联合/去重/空)、行级策略独立持久化、配置端点 v2(400/200/True 持久化)、既有失败映射回归。

**前端**:
- 删 `BulkConfigModal`,新增 `BulkAuthorizeModal`(eligibility 聚合 + 行 checkbox/策略编辑/置灰/远程开关 + 提交 items);
- service 层 payload 缩容与 items body;失败列表沿用 M5,重试策略 = 行内所选;
- i18n ×23 增量 key(弹窗标题/列/远程开关/置灰原因/空态);
- spec:行聚合与默认值、去勾不提交、置灰 auto-reset、items payload、远程开关 PUT、失败列表沿用。

**验收命令**:后端 scoped pytest 全量 + `pnpm exec vp check <改动路径>` + 前端 access 套件;浏览器烟测(弹窗行数 = 10、置灰行、部分选择、远程开关)。

**Commit**:`feat(app-bulk-login-binding): M7 v2 行级策略 + 选择式授权弹窗`

## T8 — M8 v2.2:⚙ 设置入口外置 + 主按钮按已保存设置直接执行(2026-11-03)

**依据**:ADR 决策 11;PRD §13;TRD frontend §10。

**前端**(纯前端里程碑,零 API 变更):
- `BulkAuthorizeButton` 重构:⚙ 设置按钮(始终开弹窗)+ 主按钮直达;props 收敛为 `{appId, onOpenSettings, onSubmitted}`;
- 新增 `settings-store.ts`(foxact localStorage 边界,条目级校验)、`authorizable-rows.ts`(共享取数/draft)、`use-bulk-authorize-runner.ts`(POST+toast 收敛);
- 弹窗:打开按已保存设置回灌;提交成功全量草稿(含去勾)落盘,整体失败不落盘;
- 直达门禁 + pendingRun 首击竞态挂起(就绪自动跑/失败回退弹窗);
- i18n ×23 增量 `settingsButton.label/tooltip`;
- spec:button 9 例 + settings-store 6 例 + modal +3 例。

**验收命令**:`npx vitest run features/agent-v2/agent-detail/access/components/bulk-login-binding`(31/31)+ `npx vp check <dir>`(0 errors);浏览器烟测:保存设置 → 冷缓存首击主按钮 → 挂起自动 POST 10/10 零弹窗;⚙ → 弹窗按保存值回灌。

**Commit**:`feat(app-bulk-login-binding): M8 v2.2 ⚙ 设置入口外置 + 主按钮按已保存设置直接执行`

## 完成记录

| 里程碑 | 提交 | 结果 |
|---|---|---|
| M1 | `78b4939f` | 配置表 + model + bulk_config_service,单测通过 |
| M2 | `35b7ec5a` | 配置 GET/PUT console 端点,controller 测试通过 |
| M3 | `8f6cccbf` | bulk_authorize 行分流/失败映射/SAVEPOINT 行隔离,单测通过 |
| M4 | `6db2d4bc` | 一键授权 console 端点,错误翻译 + controller 测试通过 |
| M5 | `70225221` | 前端入口 + 配置 Modal + 失败明细重试,i18n ×23,vp check 0 errors |
| M6 | `0c627815` | 回归 148/148 + 浏览器烟测全链路 + PRD §7 全勾 |
| M7 | `f48d0668` | v2 行级策略 + 选择式授权弹窗 + 配置端点缩容;v2.1 exchange 乐观放开(1 天兜底);远程开关 UI 隐藏。后端 146 + 前端 71 测试全绿;浏览器烟测 POST 10/10 成功、行级策略独立、APM 行精确 +3d、exchange 行真实寿命胜出 |
| M8 | `f2771578` | v2.2 ⚙ 设置入口外置 + 主按钮按保存设置直达;localStorage 行级设置(纯客户端便利态,配置表冻结不动);首击竞态挂起自动执行。前端 31 测试全绿,vp check 0 errors;冷缓存烟测主按钮直达 POST 10/10 零弹窗 |
