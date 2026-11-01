# Service API 登录态绑定 — 后端 TRD

> 状态: 已完成 | 日期: 2026-11-01

## 关联文档

- 需求来源: [service-api-login-binding](../01-需求池/service-api-login-binding.md)
- PRD: [service-api-login-binding](../02-PRD/service-api-login-binding.md)(FR 与验收矩阵以它为准)
- 决策记录: [service-api-login-binding-decisions](../10-决策记录/service-api-login-binding-decisions.md)(下称 ADR,决策以编号引用)
- 前端 TRD: [service-api-login-binding-frontend](./service-api-login-binding-frontend.md)(M2 的 web 侧)
- 上游 TRD: [trigger-login-binding-backend](../03-TRD/trigger-login-binding-backend.md)(被平移方的后端方案)
- 接口与数据契约: [service-api-login-binding](../05-接口与数据契约/service-api-login-binding.md)(M2 console surface 契约基线)
- 交互与流程: [service-api-login-binding](../06-交互与流程/service-api-login-binding.md)(入口/两步流/状态机/异常流)

## 概述

本文档覆盖 `api/` 侧全部改造:脱机登录态统一表迁移(`offline_login_bindings`)、KEK/AAD 泛化、crypto/service/task 的泛化改名、trigger 面板谓词护栏,以及 M2/M3 的后端前瞻(console surface 与 Service API prepare)。存量 trigger 在 M1 必须**零行为变更**。

本文档是实施方案,不是当前代码事实。实现前以代码和测试为准。**分支: `feat/service-api-login-binding`。**

## 1. 范围与里程碑映射

| 里程碑(PRD §11) | 本文档章节 | 说明 |
|---|---|---|
| M1 存储与泛化 | §2 迁移、§3 改造总览、§4 签名与数据流、§5 改名对照 | ✅ 已落地(commit `3384d0ee`);存量 trigger **零行为变更**(428 单测通过、字节向量锁定) |
| M2 Console 管理面 | §6 | ✅ 后端已落地(commit `668e7aae`);前端 Modal 待续(见前端 TRD) |
| M3 运行时链路 | §7 | ✅ 已落地(commit `e650e2b3`);E2E 实网验证通过(apm 直传 / imdada 交换 / 同 session 幂等复用)。另有配套 DSL 增强 userToken.source(commit `046b2d36`) |
| M4 验收 | §8 测试计划 + PRD §7 | ✅ 已验收:PRD §7 M/A/R/C/G 全勾,详见 [验收文档](../08-测试验收/service-api-login-binding.md)；真实 E2E 用 apm(jd.com 直传)与 imdada(dauth 交换)两链 |

各里程碑独立提交(stage commits),不 push 由用户决定。

## 2. 迁移(M1)

新 revision,`down_revision = "a7f3c1d95e82"`(2026_10_26 最新主线 head)。**采用 ADR 决策 2 的"停机窗口内原子切换"路径:单一 migration 完成全部切变,不建设双读兼容层**——表 2026-10-25 才上线、存量行极少,双读复杂度不值;若发布评审另有零停机要求,回 ADR 修订升级。

`upgrade()` 操作序列(顺序即依赖):

1. `rename_table("trigger_login_bindings", "offline_login_bindings")`;
2. `ALTER TABLE … RENAME CONSTRAINT trigger_login_bindings_pkey TO offline_login_bindings_pkey`;
3. `ADD COLUMN scope_type sa.String(16) NULL` / `ADD COLUMN scope_id StringUUID NULL`;
4. backfill:`UPDATE … SET scope_type='trigger', scope_id=trigger_id::text`(即 scope_id = trigger_id 原值);
5. `ALTER COLUMN … SET NOT NULL`(两列);
6. DROP CONSTRAINT `unique_trigger_login_binding` → 新建 `unique_offline_login_binding(tenant_id, scope_type, scope_id, registered_domain)`;
7. DROP INDEX `idx_trigger_login_binding_tenant_trigger` → 新建 `idx_offline_login_binding_tenant_scope(tenant_id, scope_type, scope_id)`;
8. 其余三索引改名(`…_account` / `…_status_expires` / `…_registered_domain` → `idx_offline_login_binding_*`);
9. `DROP COLUMN trigger_id`(在删索引、重建约束之后)。

不触碰 `wrapped_capture`、`tenant_capture_version`、任何行内容(零重加密成立性见 ADR 决策 2)。`downgrade()` 反向恢复(表名/列回填自 `scope_id`,scope_type 为 trigger 的行——若已混入 service_api 行,downgrade 前需人工清行;发布文档注明)。

## 3. 后端改造总览(M1)

| 动作 | 文件 | 要点 |
|---|---|---|
| 改名 | `models/trigger_login_binding.py` → `models/offline_login_binding.py` | 类 `OfflineLoginBinding`;`TriggerLoginBindingStatus` → `OfflineLoginBindingStatus`;删 `trigger_id` 列、加 `scope_type/scope_id`;唯一约束/索引对齐 §2;docstring 改领域口径 |
| 改名 | `core/tools/utils/trigger_login_crypto.py` → `offline_login_crypto.py` | `derive_kek/build_aad(tenant, scope_id, domain, version)` 参数改名;`INFO` 前缀与 env `TRIGGER_LOGIN_KEK_INFO_PREFIX` **冻结**;修正 docstring 的 AAD 误述(附注小债务) |
| 改名+泛化 | `services/trigger/trigger_login_binding_crypto_service.py` → `services/offline_login_binding/crypto_service.py`(新包) | `prepare_for_run(*, tenant_id, scope_type, scope_id, session_id, …)`;login_state user 段由 scope 推导(§4);KEK/AAD 一律读**行内** `locked.scope_id`;trigger 态 run_binding value 逐字节不变;`cleanup_run_scoped_keys` 删除(ADR 附注:已定无调用方、TTL-only 定稿) |
| 改名+谓词 | `services/trigger/trigger_login_binding_service.py` → `services/offline_login_binding/service.py`(新包) | 类 `OfflineLoginBindingService`;`_persist_binding` INSERT 写 scope 列;`list_bindings_by_trigger` / `_find_binding_by_domain` 加 `scope_type='trigger'` 谓词;对外(trigger 面板)签名/行为不变 |
| 改名 | `tasks/trigger_login_binding_revoke_tasks.py` → `tasks/offline_login_binding_revoke_tasks.py` | task `cascade_revoke_offline_login_bindings`;WHERE 不变(天然全 scope);删 L96-101 死代码 |
| 修改 | `extensions/ext_celery.py` | import 串改 `tasks.offline_login_binding_revoke_tasks` |
| 修改 | `services/account_service.py` (logout) | 调用新 task 名 |
| 修改 | `services/system_triggered_session_service.py` | `prepare_for_run(scope_type='trigger', scope_id=trigger_id, …)` |
| 修改 | `controllers/console/app/trigger_login_bindings.py` | import 改名;`_serialize_binding` 的 `trigger_id` 输出字段改从 `scope_id` 读(**wire 契约 zero-change**);其余不动 |
| 修改 | `models/__init__.py` | 注册项改名 |
| 修改 | `services/agent_service_api_service.py` | **M1 不动**,M3 挂 prepare |
| 不动 | `core/agent_sdk/node/http_surface.py`、`login_forward_store.py`、`login_forward_lifecycle.py`、users 态 crypto | M3 才加 source 分支;lifecycle 仅 docstring 表名引用,M1 顺手改注释 |

## 4. 关键签名与数据流(M1)

```python
# core/tools/utils/offline_login_crypto.py
def derive_kek(tenant_id: str, scope_id: str, domain: str, version: int = 1) -> bytes: ...
def build_aad(tenant_id: str, scope_id: str, domain: str, version: int) -> bytes: ...

# services/offline_login_binding/crypto_service.py
ScopeType = Literal["trigger", "service_api"]

def prepare_for_run(
    *, tenant_id: str, scope_type: ScopeType, scope_id: str,
    session_id: str, session: Session | None = None, crypto: LoginForwardCrypto | None = None,
) -> PrepareResult: ...

def _run_user_id_segment(scope_type: ScopeType, scope_id: str, session_id: str) -> str:
    # trigger      → f"trigger:{scope_id}"            (与现网逐字节一致)
    # service_api  → f"service_api:{scope_id}:{session_id}"   (M3 才有写入方,M1 仅定型)
```

数据流不变式:
- **盐/AAD 推导一律用行内 `locked.scope_id`**(ADR 决策 2 迁移约束),`scope_id` 入参只用于 WHERE;
- trigger 态 `run_binding` JSON value **逐字节不变**(`source="trigger_login_binding"`、`"trigger_id": <scope_id>`);契约护栏见 ADR 决策 2;
- service_api 行不变式 `app_id == scope_id`,应用层断言(trigger 行不成立,禁止查库层 CHECK);
- `PrepareResult` / `SkippedBinding` 字段不变,仅日志 tag 字符串由 `trigger_login_binding …` 泛化为 `offline_login_binding … scope=%s`。

## 5. 机械改名对照表(M1)

| 旧 | 新 |
|---|---|
| `TriggerLoginBinding` / `TriggerLoginBindingStatus` | `OfflineLoginBinding` / `OfflineLoginBindingStatus` |
| `TriggerLoginBindingError` 族(service 内 7 个) | `OfflineLoginBindingError` 族 |
| `TriggerLoginBindingService` | `OfflineLoginBindingService` |
| `cascade_revoke_trigger_login_bindings` | `cascade_revoke_offline_login_bindings` |
| task 模块 `tasks.trigger_login_binding_revoke_tasks` | `tasks.offline_login_binding_revoke_tasks` |
| 测试目录 `tests/unit_tests/services/trigger/test_trigger_login_binding*` | `tests/unit_tests/services/offline_login_binding/test_*` |
| 测试 `tests/unit_tests/core/tools/utils/test_trigger_login_crypto.py` | `test_offline_login_crypto.py` |

不改名:**URL 路径**(trigger 面板 wire 契约)、run_binding 的 `"trigger_id"` 键与 `source="trigger_login_binding"` 字符串、env 名(`TRIGGER_LOGIN_KEK_INFO_PREFIX`、`TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS`)、console payload 字段名。

## 6. Console 管理面(M2,后端已落地 commit `668e7aae`)

- 新 Resource 文件 `controllers/console/app/offline_login_bindings.py`,前缀 `/console/api/apps/<app_id>/offline-login-bindings`:`GET /eligibility`、`GET|POST /`、`POST /<binding_id>/revoke`、两步授权(preview/confirm)、recapture 三跳(recapture / recapture-preview / recapture-confirm)——复用 service 层,scope 固定 `service_api`,scope_id=app.id;鉴权与 trigger 面板同级(App 管理权限,`@setup_required` + `@get_app_model` + CREDENTIAL 三档)。
- **调整过期收敛**:与 trigger 面板一致,改过期策略统一走 recapture 两步(preview-recapture → confirm-recapture),**无独立 PATCH** 入口(前端 eligibility-list 既有注释背书)。
- `_list_provider_declarations` 按 scope/role 参数化(service_api 侧取 **PUBLISHED**,trigger 侧 PREVIEW 不动);service 公开方法全面支持显式 `(scope_type, scope_id)` 入口,trigger 面板调用形态零变化。
- preview store 泛化:scope 路径写 `scope_type/scope_id` 键,trigger 路径 payload 逐字节不变;confirm 按 scope 分派归属校验(service_api 要求 `scope_id==app.id`),旧 `trigger_id` token 向后兼容。
- serializer:行带 `scope_type/scope_id` 键、**无** `trigger_id`;`_load_binding_or_404` 四重归属断言(tenant+app+scope_type+scope_id)全部资源隐藏为 404。
- trigger 面板前端 **零改动**(响应 `trigger_id` 回填保证);web 侧实现见前端 TRD(M2 前端待续)。

## 7. Service API 运行时(M3 前瞻)

- `AgentServiceApiService.execute()` 之前调 `prepare_for_run(scope_type='service_api', scope_id=app_id, session_id=…)`;失败仅记日志;**无 cleanup**。
- **幂等**:`run_binding` 存在且未过期且 `items_by_domain` 键集合 == 本次判活通过的域集合 → 复用 token、仅 EXPIRE 两类键 + 更新 `last_used_at`,返回 `PrepareResult(ok, idempotent=True…)`。
- `http_surface` 加 `source == "service_api_login_binding"` 分支:`effective_user_id = f"service_api:{app_id}:{session_id}"`(取自 value,不回查请求)。
- `refresh_run_binding` 调用点续 `run_binding` 时同步 EXPIRE 同命名空间全部 `login_state` 键(trigger 态同步受益)。

## 8. 测试计划

**改名迁移(5 个既有测试文件)**:整体改名 + fixture 建行写 scope 列 + import 更新;断言不动(证明 M1 零行为变更)。

**新增(M1 门禁):**
- `test_offline_login_crypto.py` 增加**字节兼容向量**:冻结切改前 `derive_kek/build_aad/seal+open` 的已知输出(固定 tenant/scope_id/domain/version/SECRET_KEY 打桩),改后断言逐字节一致——锁定"既有行零重加密";
- `crypto_service` 测试新增:**行内 scope_id 推导**(monkeypatch 行 scope_id ≠ 入参时按行内值解,或断言入参仅用于 WHERE)、scope 谓词只命中本 scope 行、app-scope 行不被 trigger prepare 命中;
- 级联 task 测试:同一 account 下 trigger + service_api 行同时被 revoke;
- `_serialize_binding` 契约测试:scope='trigger' 行响应含 `trigger_id == scope_id`。

**执行:**
```
make test TARGET_TESTS=./api/tests/unit_tests/services/offline_login_binding
make test TARGET_TESTS=./api/tests/unit_tests/core/tools/utils/test_offline_login_crypto.py
make test TARGET_TESTS=./api/tests/unit_tests/core/agent_sdk/node/test_http_surface_trigger_login_binding.py
dev/reformat && dev/ty-check
```

**CI-owned**:真实 PG 上 `alembic upgrade head` + `downgrade -1` 往返、双读窗口演练(若发布方案升级)、migration 抽行解密 E2E。

## 9. 配置变更

无新增 env。复用且**冻结**:`TRIGGER_LOGIN_KEK_INFO_PREFIX`(KEK info 前缀契约)、`TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS`(默认 90d,单 env 覆盖全部 scope)。

## 10. 风险与回滚

- 迁移失败:`downgrade -1` 回原表(列可回填);若已写入 service_api 行需先人工清行(发布文档注明)。
- 代码/迁移不同窗:模型先合后迁移会 `UndefinedColumn`——**同一发布原子执行**(§2 已选停机窗口路径)。
- SECRET_KEY 依赖、明文明细口径与 trigger 完全一致,无新增攻击面。

## 11. 本期不做

与 ADR 决策 9 全集一致(app 共享级、end_user、主动提醒、UX 合一、用户态重构、trigger 锁/命名空间改造、配额、Preview 面);另:`cleanup_run_scoped_keys` 在 M1 直接删除而非保留。
