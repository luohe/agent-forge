> 状态: 已确认 | 日期: 2026-10-25

# 任务拆解与排期:trigger-login-binding

## 关联文档

- 需求池: [trigger-login-binding](../01-需求池/trigger-login-binding.md)
- PRD: [trigger-login-binding](../02-PRD/trigger-login-binding.md)
- 后端 TRD: [trigger-login-binding-backend](../03-TRD/trigger-login-binding-backend.md)
- 前端 TRD: [trigger-login-binding-frontend](../03-TRD/trigger-login-binding-frontend.md)
- 接口与数据契约: [trigger-login-binding](../05-接口与数据契约/trigger-login-binding.md)
- 交互与流程: [trigger-login-binding](../06-交互与流程/trigger-login-binding.md)
- 决策记录: [trigger-login-binding-decisions](../10-决策记录/trigger-login-binding-decisions.md)

---

## 总览

| Phase | 范围 | 预估工期 | 依赖 |
|---|---|---|---|
| P1 | 后端基础(PG model + migration + KEK crypto + sink 重构) | 3 个工作日 | 无 |
| P2 | 后端业务(service 8 个核心方法 + 双轨 capture + 状态机) | 3 个工作日 | P1 |
| P3 | 后端接入(8 个 Console endpoint + 3 个 task hook + logout 级联 + `_execute` 最小加法) | 2 个工作日 | P2 |
| P4 | 前端面板(trigger-card 接入 + 6 个组件 + i18n) | 2 个工作日 | P3 接口契约先稳 |
| P5 | 测试 + 验收(单测 / 集成 / 安全测试 + 手测) | 2 个工作日 | 与 P1-P4 并行,最终回归在 P4 完成后 |
| P6 | 文档收尾(TRD 状态推进 + 接口契约 spec 回归) | 0.5 个工作日 | P5 通过 |

**全期预估**: 12.5 个工作日(单人) / 约 7 个工作日(2 人并行: 后端 + 前端 1 人后入)

**关键路径**: P1 → P2 → P3 → P4 → P5 回归。前端 P4 可以在 P3 Console endpoint 契约(即 `05-接口与数据契约`)稳定后与 P3 并行启动。

**不做清单**(与决策 5 / 决策 6 / 第一期边界一致):
- 不做任何 Celery beat / 主动通知通道
- 不增加 `notified_offsets` 字段
- 不做 BillingService / 站内信 / 邮件 / Webhook 出站的过期提醒
- 不做 plugin OAuth 订阅链路改动(那是 plugin trigger 第三期才考虑的事)

---

## P1 任务清单 — 后端基础

### B1. Migration + 数据模型(1d)

- [ ] B1.1 migration `2026_10_25_xxxx-trigger_login_bindings.py`: 建表 + 4 个索引(tenant+trigger / account_id / status+effective / registered_domain)+ `UNIQUE(tenant_id, trigger_id, registered_domain)` 唯一约束
- [ ] B1.2 字段与 [后端 TRD §1](../03-TRD/trigger-login-binding-backend.md) 一致: `id / tenant_id / app_id / trigger_id / account_id / registered_domain / capture_source / wrapped_capture / tenant_capture_version / item_expires_at / user_expires_policy / custom_days / effective_expires_at / status / revoked_at / revoked_by / revoked_reason / last_used_at / created_at / updated_at`
- [ ] B1.3 **不**新增 `notified_offsets` 列(决策 5)
- [ ] B1.4 `api/models/trigger_login_binding.py` SQLAlchemy model 独立文件(不塞进 `api/models/trigger.py`),含 `CaptureSource` / `BindingStatus` / `UserExpiresPolicy` / `RevokedReason` 4 个 enum
- [ ] B1.5 migration up/down 都可执行;up 后 `\d trigger_login_bindings` 在 psql 里展示与字段表一致

**验收**: B1.4 + B1.5 通过.

### B2. KEK 派生与封套模块(0.5d)

- [ ] B2.1 新建 `api/core/tools/utils/trigger_login_crypto.py`
- [ ] B2.2 实现 `derive_kek / seal_capture / open_capture / build_aad` 4 个公开函数(签名见 [后端 TRD §2](../03-TRD/trigger-login-binding-backend.md))
- [ ] B2.3 info 常量 `_KEK_INFO_PREFIX = "trigger-login-kek-v"` 可从 env 覆盖(默认 v1),用于轮换
- [ ] B2.4 单测: 4 类不变量(相同入参同 KEK / 任一维度不同 KEK 不同 / 同 items 不同密文 / AAD 改一字节 → InvalidTag)

**验收**: B2.4 单测全绿.

### B3. `login_forward_lifecycle` sink 重构(1d)

- [ ] B3.1 把 `persist_exchange_captures`([login_forward_lifecycle.py:276-350](../../../api/core/tools/utils/login_forward_lifecycle.py))拆为:
  - `compute_captures(response, declaration) -> ComputeResult`(纯函数,含 SSRF / HTTPS only / `_parse_captures` / `_resolve_item_expires_at` 计算)
  - `write_captures_to_login_state(ctx, captures) -> None`(默认 sink,等同于既有行为)
- [ ] B3.2 `perform_login_exchange(ctx, sink=write_captures_to_login_state)` 入参兼容,缺省走既有路径([login_forward_lifecycle.py:474](../../../api/core/tools/utils/login_forward_lifecycle.py))
- [ ] B3.3 单测: 缺省 sink 行为与原 `perform_login_exchange` 完全一致(回归现有测试)
- [ ] B3.4 单测: 自定义 sink 被调用,原有 `login_state` 写入路径不再触发

**验收**: 既有 login-state-forward e2e 全绿 + 新增 sink 单测全绿. **是关键回归点,不破既有行为**.

### B4. 配置项(0.5d)

- [ ] B4.1 `api/configs/feature/__init__.py` 新增 `TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS: int = 7_776_000`(90 d)
- [ ] B4.2 不新增任何 beat / notify / offset 类 env(决策 5)

---

## P2 任务清单 — 后端业务

### B5. 授权资格聚合 `list_eligibility`(0.5d)

- [ ] B5.1 service 方法 `TriggerLoginBindingService.list_eligibility(tenant, app, trigger) -> list[EligibilityRow]`
- [ ] B5.2 schema 拉取 + `parse_login_forward` 解析(支持 `x-login-forward` / `x-login-exchange` 双声明)
- [ ] B5.3 一个 trigger 声明多域 → 多行;同一域被多工具声明 → 域粒度去重(取 schema 顺序第一个工具)
- [ ] B5.4 LEFT JOIN `trigger_login_bindings` 按 `(tenant, trigger_id, registered_domain)` 拼 current_binding
- [ ] B5.5 单 schema parse failure 行级 tolerate(整接口不 500)
- [ ] B5.6 状态修正(读路径不写 DB): `active AND effective_expires_at <= now` → 响应 status 改 `expired`,**不**回写
- [ ] B5.7 单测: 单域 / 多域 / 域去重 / 缺声明 / schema 解析失败 / binding 已 expired 视图调整

**验收**: B5.7 单测全绿; 接口延迟 < 200ms(tools ≤ 5).

### B6. forward 类型 capture(0.5d)

- [ ] B6.1 `capture_forward(payload, request) -> TriggerLoginBinding`
- [ ] B6.2 从 `request.cookies` 按 declaration 的 `cookie_name` 取出值;缺失 → `MissingCookieError(cookie_name=...)`
- [ ] B6.3 `item_expires_at` 解析四档优先级: Set-Cookie Expires/Max-Age → `expiresPath` → JWT exp → `default_ttl_seconds` → 兜底 3600s
- [ ] B6.4 走 `_persist_binding(capture_source="forward", ...)` 落库
- [ ] B6.5 单测: cookie 命中/缺失、JWT exp 解析、`item_expires_at` 各档优先级、lifetime > 90d 时被 cap 削顶
- [ ] B6.6 延迟 **< 100ms**(不调外站)

**验收**: 单测全绿 + 单次调用计时 < 100ms.

### B7. exchange 类型 capture(0.5d)

- [ ] B7.1 `capture_exchange(payload) -> TriggerLoginBinding`
- [ ] B7.2 构造 `LoginForwardContext`,userToken 用平台层机制(参照 login-state-forward web 路径)
- [ ] B7.3 调 `perform_login_exchange(ctx, sink=write_captures_to_trigger_binding)`(B3 已落地的 sink 参数)
- [ ] B7.4 `sink = write_captures_to_trigger_binding(ctx, captures, binding_meta) -> None` 把 captures 经 `_persist_binding(capture_source="exchange", ...)` 写 PG binding
- [ ] B7.5 目标站错误归因(401 / 4xx / 网络失败 / 超时)按 login-state-forward 既有错误形态抛出
- [ ] B7.6 单测: mock `perform_login_exchange` 返回 items;断言 sink 被调 + binding 字段;各错误形态映射

**验收**: B7.6 单测全绿.

### B8. 统一持久化 `_persist_binding`(0.5d)

- [ ] B8.1 双轨共用;统一计算:
  - `wrapped_capture = seal_capture(kek, items, aad)`
  - `effective_expires_at = min(item_expires_at, user_expires_at, now + TTL_CAP)`
  - `status = "expired"` if `effective <= now` else `"active"`
  - `revoked_reason = "cap_floor"` if shrunk to expired
- [ ] B8.2 行锁 + COMMIT 序列;`tenant_capture_version` 默认 1(B 列后期 KEK 轮换 +1)
- [ ] B8.3 logger 在所有路径都不带 `items / cookie_value / wrapped_capture / kek`(决策 8 测试)
- [ ] B8.4 单测: 三层 min 边界 / `effective <= now` 转 expired / 字段不变量(`id`, `tenant_id` 等创建后不可变)

**验收**: 单测全绿 + 日志 grep 断言: 调用栈内 logger 不出现 items / cookie_value 关键词.

### B9. CRUD + 状态机 + 撤销(0.5d)

- [ ] B9.1 service 方法: `list_bindings_by_trigger / get_binding / patch_expiry / revoke / delete_binding`
- [ ] B9.2 `recapture(binding_id, payload) -> TriggerLoginBinding`: 按既有 binding 的 `capture_source` 走 forward / exchange 分支,覆写 `wrapped_capture` / 重算 `item_expires_at` / 重置 `status="active"` / 清空 `revoked_at` / `revoked_by` / `revoked_reason`
- [ ] B9.3 `patch_expiry`: 同时要求 `user_expires_policy + custom_days`(整组调),重算 `effective_expires_at`,`<= now` 立即转 `expired`(`revoked_reason="policy_shrink"`)
- [ ] B9.4 `revoke`: 幂等;`status="revoked"` + `revoked_at/by/reason="manual"`
- [ ] B9.5 接口收敛到状态机单向: `active → revoked / expired`,**不允许**复活,只允许 recapture
- [ ] B9.6 单测: revoke 幂等(已是 revoked 也 200) / patch 缩小 / patch 到过去 → expired / recapture 重置

**验收**: 单测全绿.

### B10. 运行时取用 `prepare_for_run`(0.5d)

- [ ] B10.1 service 方法 `prepare_for_run(app, trigger_id, session_id) -> PrepareResult` 签名见 PRD FR-6
- [ ] B10.2 校验 `status=active AND effective_expires_at > now AND account.status=active`(JOIN `Account`)
- [ ] B10.3 PG `SELECT ... FOR UPDATE` 短事务内解 KEK → 得 items
- [ ] B10.4 生成 `run_user_token = secrets.token_urlsafe(32)`
- [ ] B10.5 写 Redis:
  - `run_binding:{tenant}:{session}` value 含 `source="trigger_login_binding"` + `binding_id` + `trigger_id`,TTL=`min(15*60, effective - now)`
  - `trigger_login_state:{tenant}:{trigger_id}:{domain}` AES-GCM(HKDF(run_user_token, 平台盐), AAD=`tenant\0trigger:{trigger_id}\0{domain}`) 加密后的 items,TTL 同上(决策 7)
- [ ] B10.6 更新 `last_used_at = now`,COMMIT
- [ ] B10.7 多 binding(同 trigger 多 domain)循环;单个失败不阻断其他;全部失败 → `rejected("no active domain")`
- [ ] B10.8 单测: 多 binding 部分失效 / FOR UPDATE 死锁防护 / Redis TTL 精确性 / 撤销后 run 拒绝

**验收**: 单测全绿 + 单 binding 取用 P99 < 50ms,3 domain 场景 < 150ms.

---

## P3 任务清单 — 后端接入

### C1. Console 8 endpoint(1d)

- [ ] C1.1 新建 `api/controllers/console/app/trigger_login_bindings.py`,挂载 `@console_ns`
- [ ] C1.2 8 个 endpoint:
  - `GET /apps/{app_id}/triggers/{trigger_id}/login-binding-eligibility`
  - `GET /apps/{app_id}/triggers/{trigger_id}/login-bindings`
  - `GET /apps/{app_id}/trigger-login-bindings/{binding_id}`
  - `POST /apps/{app_id}/triggers/{trigger_id}/login-bindings`
  - `POST /apps/{app_id}/trigger-login-bindings/{binding_id}/recapture`
  - `PATCH /apps/{app_id}/trigger-login-bindings/{binding_id}`
  - `POST /apps/{app_id}/trigger-login-bindings/{binding_id}/revoke`
  - `DELETE /apps/{app_id}/trigger-login-bindings/{binding_id}`
- [ ] C1.3 RBAC: USE 读 / CREATE 写 / MANAGE 撤销与删除
- [ ] C1.4 Pydantic schema 全注册进 `_console_ns_models_registry`,全部 `extra='forbid'`(契约 §4.1)
- [ ] C1.5 资源隐藏: tenant 不一致 / 不存在 → 404,**不**返 403
- [ ] C1.6 错误 code 与契约 §4 表完全对齐:`invalid_input / missing_cookie / no_user_token / target_login_failed / target_login_transport_failed / unauthorized / forbidden / not_found / already_exists / provider_invoke_error`
- [ ] C1.7 集成测试: 8 endpoint × RBAC 3 档 × 主路径 + 错误路径(见契约 §10)

**验收**: 集成测试全绿.

### C2. worker 入口接入(0.5d)

- [ ] C2.1 `api/tasks/webhook_tasks.py` / `workflow_schedule_tasks.py` / `trigger_processing_tasks.py`: 在调 `SystemTriggeredSessionService.run()` 前插 `prepare_for_run` 调用
- [ ] C2.2 `rejected(reason)` → 写 `workflow_trigger_logs.status=failed, error=reason`,不上抛
- [ ] C2.3 run 结束后 `finally` 清理 run-scoped Redis 键(沿用既有 `run_binding` 清理路径)
- [ ] C2.4 集成测试: 模拟 celery 任务调 `prepare_for_run`,断言 Redis 键存在 + TTL 范围 + finally 清理

**验收**: 集成测试全绿.

### C3. `http_surface._execute` 最小加法(0.5d)

- [ ] C3.1 `api/core/agent_sdk/node/http_surface.py` `_execute` 入口在拿到 `run_binding` 后:
  ```python
  if run_binding.get("source") == "trigger_login_binding":
      namespace_prefix = "trigger_login_state"
      aad_user_part = f"trigger:{run_binding['trigger_id']}"
  else:
      namespace_prefix = "login_state"
      aad_user_part = f"user:{user_id}"  # 既有
  ```
- [ ] C3.2 后续 `load_playback` 调用使用相应命名空间 + AAD
- [ ] C3.3 默认路径(web 用户,session 无 source 字段)行为完全不变
- [ ] C3.4 单测: 三种 case(web 用户 / trigger 态 / `source=None` 兼容性)

**验收**: 单测全绿,既有 login-state-forward 回放 e2e 不回归.

### C4. logout 级联 revoke(0.5d)

- [ ] C4.1 新建 `api/tasks/trigger_login_binding_revoke_tasks.py`:`cascade_revoke_trigger_login_bindings(account_id: str)`,走 `dataset` 队列
- [ ] C4.2 实现: 单 SQL `UPDATE trigger_login_bindings SET status='revoked', revoked_at=NOW(), revoked_reason='logout' WHERE account_id=... AND status='active'`
- [ ] C4.3 `api/services/account_service.py::AccountService.logout` 末尾追加 `cascade_revoke_trigger_login_bindings.delay(account_id=str(current_user.id))`
- [ ] C4.4 task payload 白名单: 仅 `account_id: str`,**禁**带任何 credentials(契约 §7.3)
- [ ] C4.5 集成测试: 调 logout 后,该 account 名下 active binding 全部 revoked;其他 tenant 不影响

**验收**: 集成测试全绿.

### C5. 配置审计字段(0.25d)

- [ ] C5.1 `workflow_trigger_logs.metadata` JSON 列在 worker 入口记录 `login_binding_id`(数组,多个 domain 同时记录)
- [ ] C5.2 不动既有列结构,只在写入路径补字段

---

## P4 任务清单 — 前端

### F1. trigger-card 「登录态」tab 接入(0.5d)

- [ ] F1.1 改 `web/app/components/app/overview/trigger-card.tsx` 添加「登录态」tab,条件渲染
- [ ] F1.2 入口权限: 持有 `credential.use` 才渲染入口

### F2. 6 个组件(1d)

- [ ] F2.1 `web/app/components/app/overview/trigger-login-binding/index.tsx` — `LoginBindingPanel` 容器
- [ ] F2.2 `eligibility-list.tsx` — 资格列表容器
- [ ] F2.3 `eligibility-row.tsx` — 单行(状态 badge / 工具名 / 域 / credential_hint / 剩余时间 / 操作菜单)
- [ ] F2.4 `capture-dialog.tsx` — 授权对话框(分发 forward / exchange 文案,`forwardWarn` 必填渲染)
- [ ] F2.5 `expiry-config-form.tsx` — 过期策略表单(follow_cookie / custom_days / max_cap 三选)
- [ ] F2.6 `hooks/use-login-bindings.ts` — useQuery + 4 个 useMutation(create / recapture / patch / revoke / delete),invalidate 策略
- [ ] F2.7 `types.ts` — re-export 客户端类型,**不**手写 schema 类型(契约 §4 / 9)

### F3. i18n(0.25d)

- [ ] F3.1 `web/i18n/en-US/app-overview.json` 添加 `trigger.loginBinding.*` 16 keys
- [ ] F3.2 `web/i18n/zh-Hans/app-overview.json` 同步翻译
- [ ] F3.3 `web/i18n/ja-JP/app-overview.json` 同步翻译
- [ ] F3.4 其他 locale 兜底 fallback 到 en-US

### F4. badge 渲染(0.25d)

- [ ] F4.1 5 态 badge 渲染规则:>24h 绿 / ≤24h 黄 / ≤3h 橙 / expired 红 / revoked 灰
- [ ] F4.2 前端按 `effective_expires_at - now` 实时计算;**不**依赖后端推送
- [ ] F4.3 每分钟 `setInterval` 重渲染(纯客户端,无后端调用)

### F5. 前端测试(0.5d)

- [ ] F5.1 vitest + RTL: `eligibility-row.spec.tsx` 5 态 badge 阈值(24h / 3h / 0)正确;`capture-dialog.spec.tsx` forward / exchange 文案分流;`use-login-bindings.spec.ts` mutation invalidate 行为
- [ ] F5.2 typecheck `tsc --noEmit` 通过

**验收**: F5 全绿;UI 手测覆盖 4.1 / 4.2 / 4.3 / 4.4 / 4.5 / 4.6 列出的 6 个契约 endpoint 渲染正常.

---

## P5 任务清单 — 测试 + 验收

详见 [08-测试验收/trigger-login-binding.md](../08-测试验收/trigger-login-binding.md).此处只列里程碑:

- [ ] P5.1 单测覆盖率(本需求新增/修改的 service / crypto / controller / sink 路径): 行覆盖 ≥ 85%
- [ ] P5.2 集成测试: 契约 §10 验证矩阵 11 个维度全过
- [ ] P5.3 安全测试: 决策 7 命名空间隔离 / 决策 8 加密边界 / SECRET_KEY 隔离 / 日志无敏感字段全过
- [ ] P5.4 手测脚本: 用真实 cookie + staging 目标站,forward / exchange 双轨各跑通 1 次 + revoke 后下个 run 拒绝
- [ ] P5.5 既有回归: login-state-forward / login-state-exchange-lifecycle / trigger / system_triggered_session_service e2e 全部不回归

---

## P6 任务清单 — 文档收尾

- [ ] P6.1 03-TRD / 05-契约 / 06-流程 状态从 `已确认` 推进到 `进行中`(编码开始)→ `已完成`(验收通过)
- [ ] P6.2 08-测试验收/trigger-login-binding.md 状态推进到 `已完成`
- [ ] P6.3 09-发布运维/trigger-login-binding.md(新建)记录:
  - env 变更:`TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS=7_776_000`
  - DB migration 顺序
  - 回滚预案(回滚 migration + revert controller 路由 + 关停 worker 钩子)
  - 灰度计划:内部租户 1 周 → 50% 租户 1 周 → 全量
- [ ] P6.4 关联文档链接反向补齐(决策记录里添加「实现」「测试」链接)

---

## 排期甘特(单人模式)

```
W1:  [B1][B2][B3  █    ][B4]
W2:  [B5][B6][B7  █    ][B8]
W3:  [B9][B10][C1  █   ]
W4:  [C2][C3][C4  █ ][C5]            ← 后端完毕,接口冻结
W5:  [F1][F2  █  ][F3][F4]           ← 前端 P4 与 P5 单测并行
W6:  [F5][P5.1][P5.2][P5.3][P5.4]    ← 验收
W7:  [P5.5][P6]                       ← 回归 + 文档收尾
```

## 排期甘特(2 人并行: A=后端, B=前端 + QA)

```
W1:  A: [B1][B2][B3  █    ][B4]
W2:  A: [B5][B6][B7  █    ][B8]      B: 等待(可同步写 F1 / types.ts 骨架)
W3:  A: [B9][B10][C1  █   ]           B: [F1][F2 骨架]
W4:  A: [C2][C3][C4  █ ][C5]          B: [F2][F3][F4](并行,契约已定)
W5:  A: [P5.1 后端单测 + C1 集成][P5.5 回归]  B: [F5][P5.2][P5.3][P5.4]
W6:  A+B: [P5.5 联合回归] + [P6]
```

---

## 风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| B3 sink 重构破坏既有 login-state-forward 行为 | 高 | B3.4 双重锁定(缺省 sink 回归 + 自定义 sink 新增);既有 e2e 必跑 |
| B10 prepare_for_run 与 web 写入 login_state 并发 | 中 | 决策 7 命名空间隔离;单测覆盖互不影响断言 |
| C1 RBAC 配置与 console ACL 不一致 | 中 | 契约 §3 表 + 集成测试 4 组 RBAC(同 tenant 异用户 / 跨 tenant / 无 token / 过期 token) |
| F2 前端组件复杂度高估 | 低 | 若超过 1d,`capture-dialog` 内 forward / exchange 表单拆为两个子组件 |
| 前端 i18n 漏翻 | 低 | 提交 PR 前跑 lint-i18n;文案责任人 = 前端开发本人 |
| 手测(P5.4)依赖真实 cookie + staging 目标站,占用环境 | 中 | 提前 1 天联络 QA / SRE 申请 staging 测试账号 |

---

## 验收 Definition of Done

1. **代码** — 修改清单 13 + 10 项全部落位;lint / typecheck 全绿
2. **测试** — 08-测试验收 §1 / §2 / §3 全过
3. **文档** — 7 份文档全部 `已完成`;09-发布运维落位
4. **回归** — login-state-forward / login-state-exchange-lifecycle e2e 不回归
5. **手测** — staging 双轨(forward + exchange)各跑通 ≥1 次,revoke 后下个 run 拒绝(workflow_trigger_logs 有 `error="revoked"` 行)
6. **不发** — 任何 Celery beat / 主动通知通道
