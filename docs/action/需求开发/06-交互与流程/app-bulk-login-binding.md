# App 级一键登录态授权 — 交互与流程

> 状态: 已完成 | 日期: 2026-11-03(M5/M6 实现并验收)

## 关联文档

- PRD: [app-bulk-login-binding](../02-PRD/app-bulk-login-binding.md)
- 决策记录: [app-bulk-login-binding-decisions](../10-决策记录/app-bulk-login-binding-decisions.md)
- 后端 TRD: [app-bulk-login-binding-backend](../03-TRD/app-bulk-login-binding-backend.md)(§5/§6 实现结构与数据流)
- 前端 TRD: [app-bulk-login-binding-frontend](../03-TRD/app-bulk-login-binding-frontend.md)(§1 状态机 / 组件)
- 接口契约: [app-bulk-login-binding](../05-接口与数据契约/app-bulk-login-binding.md)(请求/响应/错误 shape)

本文档只沉淀**运行时序列**与**异常流**;模块结构、表结构、组件代码等以 TRD 为准。

## 1. 流程总览(4 条主序列)

```
A. 首次配置(US-1)
B. 已配置一键授权(US-2,主流程)
C. 未配置一键授权(US-3,引导)
D. 部分失败 + 单行重试(US-5)
```

四条序列共用同三个端点(见接口契约 §4),只是前置状态不同。

## 2. 时序图

### 2.1 A — 首次配置

```
[Browser access 页]                [Console API]                [PG]
      │ 点 ⚙ 设置 icon                │                            │
      │── GET /login-binding-bulk-config ─►│                       │
      │                                  │── SELECT app_login_binding_bulk_config ──►│
      │                                  │◄── (无行) ──│
      │◄── 404 bulk_config_not_found ──│                          │
      │ 打开配置 Modal(空白表单,默认 follow_cookie)                │
      │ 用户选策略 + 填 custom_days,点 [保存]                       │
      │── PUT { policy, custom_days? } ──►│                        │
      │                                  (Pydantic + 联合校验)
      │                                  │── SELECT ... FOR UPDATE │
      │                                  │── INSERT(首次)─►│
      │◄── 200 { 当前配置 } ──────────────│                          │
      │ toast「配置已保存」+ invalidate  │                            │
      │   bulkLoginBindingConfigKey       │                            │
```

### 2.2 B — 已配置一键授权

```
[Browser access 页]                [Console API]                [Service]                [PG]
      │ 点 [🔑 一键授权所有登录态]      │                          │                        │
      │ (按钮 loading, disabled)       │                          │                        │
      │── POST bulk-authorize, body={} ─►│                         │                       │
      │   (装饰器链 5 层,             │                          │                        │
      │    CREDENTIAL_CREATE)         │                          │                        │
      │                              │  cookies ← request.cookies(dict 全量)             │
      │                              │  session ← Session(db.engine)                     │
      │                              │── bulk_authorize(app, tenant, account, cookies, ──►│
      │                              │                    session)│                        │
      │                              │                          │── SELECT bulk_config ──►│
      │                              │                          │── 枚举 service_api 行 ──►│
      │                              │                          │   (runtime_role=PUBLISHED)
      │                              │                          │── SELECT AppTrigger WHERE ─►│
      │                              │                          │   tenant_id, app_id       │
      │                              │                          │── for each trigger:     │
      │                              │                          │     枚举 trigger 行     │
      │                              │                          │   (runtime_role=PREVIEW)│
      │                              │                          │                         │
      │                              │                          │── for each row(串行): │
      │                              │                          │     ┌ SAVEPOINT ───────┐│
      │                              │                          │     │ recapture()      ││
      │                              │                          │     │  或 capture_*()  ││ (flush-only)
      │                              │                          │     └ RELEASE / ROLLBACK┘│
      │                              │                          │   行失败 → failed[]      │
      │                              │                          │   行成功 → succeeded[]   │
      │                              │                          │── 审计 logger.info ────  │
      │                              │◄── BulkAuthorizeResult ──│                          │
      │                              │── session.commit() ────────────────────────────────►│
      │◄── 200 { summary, succeeded[], failed[] } ──│                                         │
      │                                            │                                          │
      │ 全成功 → toast.success(成功 N 行)                                                      │
      │ 部分失败 → toast.warning(成功 X / 失败 Y) + bulk-result-summary Modal                  │
      │ 全失败 → toast.error                                                                  │
      │ invalidateQueries:                                                                    │
      │   ['offline-login-binding-eligibility']  (前缀)                                       │
      │   ['trigger-login-binding-eligibility']  (前缀)                                       │
```

### 2.3 C — 未配置一键授权

```
[Browser] 点按钮
      │── POST bulk-authorize ──►
      │                          │── bulk_authorize
      │                          │      └── AppLoginBindingBulkConfigService.require
      │                          │            → 无行 → raise BulkConfigMissingError
      │◄── 404 { code: "bulk_config_missing" } ──
      │ setConfigModalOpen(true) + toast「请先完成一键授权配置」
      │
      └──(后续同 A 流程:打开配置 Modal → 保存)
```

### 2.4 D — 部分失败 + 单行重试

```
[bulk 返回 200, failed[] 非空]
      │
      ▼
[bulk-result-summary Modal]
      │ 列每行: [scope_type] tool_title · domain, reason_code 翻译文案
      │
      │ 点某行 [重试]
      │
      ├─ scope_type='service_api':
      │    usePreviewOfflineLoginBinding ─► POST /offline-login-bindings/preview
      │    useConfirmOfflineLoginBinding ─► POST /offline-login-bindings/confirm
      │
      ├─ scope_type='trigger':
      │    usePreviewTriggerLoginBinding ─► POST /triggers/{id}/login-bindings/preview
      │    useConfirmTriggerLoginBinding ─► POST /triggers/{id}/login-bindings/confirm
      │
      │ 成功 → 该行从失败列表移除(本地 state)
      │        + invalidateQueries eligibility 前缀
      │ 失败 → 该行保留,失败文案更新为新的 preview 错误
      │
      │ 清空失败列表 → 自动关闭 Modal
```

## 3. 状态流转

### 3.1 前端按钮状态机

```
   ┌─────────────────────────────────────────────────┐
   │                     idle                        │
   │  (enabled=True, tooltip 随配置数据变化)         │
   └──────────┬──────────────────────────────────────┘
              │ 点击
              ▼
   ┌─────────────────────────────────────────────────┐
   │                 authorizing                     │
   │  (loading spinner, disabled;POST 进行中)      │
   │                                                 │
   │  onSuccess 200      ──► result-shown            │
   │  onError 404        ──► modal-open(引导)      │
   │  onError 400/403/5xx ──► idle + toast.error     │
   └─────────────────────────────────────────────────┘

   ┌─────────────────────────────────────────────────┐
   │                 result-shown                    │
   │  (toast 摘要;failed>0 时自动开失败列表 Modal)   │
   │                                                 │
   │  单行重试           ──► retrying-row(回到此)  │
   │  关闭失败列表       ──► idle                    │
   └─────────────────────────────────────────────────┘

   ┌─────────────────────────────────────────────────┐
   │              modal-open / modal-empty           │
   │                                                 │
   │  点 [保存]  ──► upserting ──► 200 ──► modal 关闭│
   │  点 [取消]  ──► idle                            │
   └─────────────────────────────────────────────────┘
```

前端记忆体最小化:配置弹窗只依赖 `useBulkLoginBindingConfig`,失败列表只依赖本次 `bulkMutation.data`,**不**引入全局 store。

### 3.2 后端配置行生命周期

```
        无行
          │ PUT(upsert)
          ▼
   ┌───────────────┐    PUT(upsert;更新 policy / custom_days)
   │  配置存在     │ ────────────────────────────────┐
   │  enabled=T    │ ◄───────────────────────────────┘
   │  enabled_     │
   │  remote=F     │
   └───────────────┘
        │
        │ 仅 `enabled` / `enabled_remote` 由 schema 默认值承担;
        │ 一期**无** UI 写这两个字段的入口
```

### 3.3 后端 bulk 单行状态流转(永不 INSERT 新行 for active)

```
            行 = (tenant, scope_type, scope_id, tool, domain)
                          │
        ┌─────────────────┼─────────────────┐
        ▼                                   ▼
   current_binding = null              current_binding != null
        │                                   │
        │ capture_forward /                 │ recapture()
        │ capture_exchange                  │ (原位 UPDATE,同 binding_id)
        │ (INSERT 新行)                     │  · 重置 wrapped_capture
        ▼                                   │  · 重置 effective_expires_at
   active(或立即 expired)                 │  · 重置 status=active
                                          │  · 清 revoked_*
                                          ▼
                                        active
```

## 4. 异常流

| 异常节点 | 触发 | 后端行为 | 前端行为 |
|---|---|---|---|
| 未配置 | `require()` → `BulkConfigMissingError` | 404 `bulk_config_missing` | 打开配置 Modal + toast 提示 |
| 暂停 | `config.enabled=false` | 400 `bulk_disabled` | toast 错误 |
| RBAC | 无 `CREDENTIAL_CREATE` | 403 console 标准 | toast 错误(按钮仍渲染)|
| Config payload 校验 | 未知 policy / custom_days 越界 | 400 `invalid_param` | inline 校验先拦;后端兜底 |
| Config 联合校验 | policy × custom_days 不配套 | 400 `invalid_policy` | inline 校验先拦;后端兜底 |
| forward 行缺 cookie | `MissingCookieError` | 行失败 → `failed[].reason_code=missing_cookie`(含 cookie_name)| 失败列表按 cookie_name 提示 |
| exchange 目标站 401/403 | `ToolInvokeError`(message 含 401/403)| 行失败 → `target_rejected` | 文案"目标站拒绝" |
| exchange 目标站不可达/超时 | `ToolInvokeError`(其他 message)| 行失败 → `target_unreachable` | 文案"目标站不可达" |
| SSRF 拦截 | `ToolSSRFError` | 行失败 → `ssrf_blocked` | 文案"安全策略拦截" |
| 并发同 (scope, domain) | `IntegrityError` | SAVEPOINT 内 `retry_after_conflict=True` 重查 + recapture;仍失败 → `internal_error` | 该行失败列表出现时建议再点一次 |
| 配置工具 schema 漂移 | `load_declaration` → None | 行失败 → `internal_error` | 文案提示工具声明已改 |
| 审计日志 | 每次 bulk 结束 | `logger.info("bulk_authorize tenant=%s app=%s total=%d succeeded=%d failed=%d duration_ms=%d")` | — |

**明文红线审核点**(每条都在测试断言):

- `failed[].message` 只含 cookie_name / 目标站 HTTP 状态 / 异常类名 substring,**绝无** cookie 值;
- 行级失败 `logger.warning/exception` 字段仅 scope/domain/tool_id;
- 审计 `logger.info` 无 cookies dict;
- Controller 只在 `request.cookies` 的内存 dict 里把 cookies 传给 service,**不**打 `app.logger.debug(...cookies...)`。

## 5. 与其他流程的关系

- **登出 → 账号级联**(`AccountService.logout` → `RevokedReason.LOGOUT`):bulk 创建/重捕获的行**天然包含**在该级联,零增量;
- **账号停用 → `ACCOUNT_INACTIVE` 级联**:同上;
- **单行 recapture / revoke**:与 bulk 共用同一实体和同一 `recapture()` 实现,流水线完全一致;
- **运行时回放(`http_surface._attach_login_forward_context` / prepare)**:bulk 只是让 active 行变多,查询谓词零改动,回放链路零感知;
- **trigger / service-api 面板的 edit / list / revoke / delete**:零改动。
