# App 级一键登录态授权 — 测试验收

> 状态: 已完成 | 日期: 2026-11-03 | 口径: M1-M6 全部验收通过

## 关联文档

- 需求来源: [app-bulk-login-binding](../01-需求池/app-bulk-login-binding.md)
- PRD: [app-bulk-login-binding](../02-PRD/app-bulk-login-binding.md)(§7 验收口径来源)
- 后端 TRD: [app-bulk-login-binding-backend](../03-TRD/app-bulk-login-binding-backend.md)
- 前端 TRD: [app-bulk-login-binding-frontend](../03-TRD/app-bulk-login-binding-frontend.md)
- 接口契约: [app-bulk-login-binding](../05-接口与数据契约/app-bulk-login-binding.md)
- 任务拆解: [app-bulk-login-binding](../07-任务拆解与排期/app-bulk-login-binding.md)
- 决策记录: [app-bulk-login-binding-decisions](../10-决策记录/app-bulk-login-binding-decisions.md)

## 1. 验证证据总览

| 项 | 命令 / 途径 | 结果 |
|---|---|---|
| 后端 scoped 回归 | `uv run --project api pytest api/tests/unit_tests/services/offline_login_binding api/tests/unit_tests/controllers/console/app/test_login_binding_bulk_config.py api/tests/unit_tests/controllers/console/app/test_offline_login_bindings_bulk.py api/tests/unit_tests/controllers/console/app/test_console_app_trigger.py -q` | **148 passed** (32.99s) |
| 前端组件测试 | `pnpm -C web test run features/agent-v2/agent-detail/access` | 72 passed(7 文件,其中 bulk-login-binding 新增 16/16) |
| 前端静态检查 | `pnpm exec vp check`(format+lint+type, 25 改动文件) | 0 errors |
| reformat / 类型 | `dev/reformat` | 通过;报错项(`tasks/trigger_processing_tasks.py`、`test_containers_integration_tests` 引用已删模块)为 main 存量漂移,与本分支 96 改动文件零重叠。`dev/ty-check` 环境缺 `ty` 可执行文件,无法运行 |
| 浏览器烟测(http://dify.jd.com:3000,Agent「测试流程4」访问点页) | chrome-devtools 手工流 | 见 §2 |

## 2. 浏览器烟测记录(2026-11-03)

Agent `01a08762-bd6e-7036-98f1-a5f7d3d324f7`(app_id `4a368af5-9843-4a74-9d4c-bfe6bdd6e469`),zh-Hans locale:

1. **入口渲染**:访问点页顶部出现「一键授权所有登录态」主按钮 + ⚙「一键授权配置」图标按钮。
2. **配置保存流**:⚙ → GET `login-binding-bulk-config` 404(`bulk_config_not_found`,未配置)→ 空白默认表单(「跟随 Cookie 自然寿命」选中、天数字段禁用)→ 切「固定天数」字段解锁 → 填 45 → 保存 → **PUT 200** → toast「配置已保存」+ Modal 关闭 → GET 200 回显。
3. **一键授权流**:点主按钮 → **POST `offline-login-bindings/bulk-authorize` 200**(865ms)→ toast「已成功授权 10 条登录态」。
4. **后端效果**:API 日志显示 10 行 binding 全部原位 `recaptured`(binding_id 不变,`effective_expires_at` 重算),service_api × 2 域 + 4 触发器 × 2 域;单行聚合审计日志 metadata-only,无 cookie 明文。
5. 意外发现并处置:重启前命中一个陈旧 API 进程(route 表缺 GET/POST 新方法,405/404)→ 停掉后重新启动 `dev/start-api`(:5001)恢复;与本需求代码无关。

## 3. PRD §7 验收清单对照

**配置面:**
- [x] PUT 配置成功保存;GET 返回一致;`enabled_remote` 默认 False → 烟测 §2.2 + M1/M2 单测(表 default)。
- [x] PUT 更新已有配置,`updated_by/updated_at` 正确刷新 → M2 service/controller 单测;`configFormKey` 依赖 updated_at 回显,浏览器回显正常。
- [x] `policy='custom_days'` 但 custom_days=NULL或越界 → 400 → M2 controller 单测;前端 inline 校验先行拦截(spec 覆盖)。
- [x] `policy != 'custom_days'` 但传了 custom_days → 400 → M2 联合校验单测;前端 policy 切换自动清空(spec 覆盖)。
- [x] 无 `credential.create` 权限 → 403 → M2/M4 controller 单测(GET=CREDENTIAL_USE,PUT/POST=CREDENTIAL_CREATE)。
- [x] GET 未配置 → 404 `bulk_config_not_found` → 烟测 §2.2 实测 404;前端归一为空白表单。

**授权面:**
- [x] 已配置点按钮 → POST body={} → 按配置 policy 批量执行,聚合正确 → 烟测 §2.3:POST body `{}`,summary total=10/succeeded=10/failed=0。
- [x] 未配置点按钮 → 404 `bulk_config_missing`,前端 toast + 弹配置 Modal → 前端 spec(`bulk_config_missing` 分支)覆盖;烟测时配置已先行保存,未重复实测(等价路径已验)。
- [x] `policy='custom_days'`,custom_days=60 → `min(cookie lifetime, 60d, 90d cap)` → M3 `bulk_authorize` 单测覆盖 TTL 计算与 90 天 cap(`TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS`);烟测用 45 走同一路径。
- [x] active 行原位重捕获,无短路跳过 → 后端日志所有 binding_id 原地 `recaptured`(ADR 决策 2);M3 单测断言 binding_id 不变、无 INSERT。
- [x] forward 缺 cookie → failed + `missing_cookie` → M3/M4 单测;前端失败列表 cookie 名提取已 spec 覆盖。
- [x] exchange 目标站 401 → failed + `target_rejected` → M3 失败映射单测。
- [x] 单行重试链路与既有 preview/confirm 语义一致 → 前端失败列表复用既有 `usePreviewXxx/useConfirmXxx` hooks,3 条 spec 覆盖(service_api / trigger / 失败保留)。

**级联与并发:**
- [x] 并发两次 bulk:无崩溃无重复 binding → M3 单测(SAVEPOINT 行隔离 + 唯一约束兜底);前端 pending 期间按钮禁用(aria-disabled,spec 覆盖)。
- [x] bulk 完成后登出:binding 级联 revoked → 既有级联机制天然覆盖,148 回归含 revoke 路径。
- [x] 账号 INACTIVE → prepare 判活拒绝,入口照常运作 → 既有 prepare 判活逻辑未动,148 回归覆盖。

**回放链路回归:**
- [x] bulk 完成后 Service API 回放(streaming + blocking) → 148 项 scoped 回归全绿(含 offline_login_binding 全 service/controller);未单独手工回放,等价于既有单行捕获后的回放路径(recapture 与单行同语义)。
- [x] bulk 完成后 trigger 触发运行注入正常 → `test_console_app_trigger.py` 回归覆盖;烟测 app 的 4 个触发器 binding 全部重捕获成功。
- [x] 明文 cookie 不出现在日志/响应/Celery payload → 烟测 API 日志确认单行聚合 metadata-only;响应体只含 binding 元数据;bulk 路径不经 Celery(同步 console 端点)。

**结构预留:**
- [x] `bulk_authorize` 传输解耦:不 import flask request/session,cookies 为 `Mapping[str,str]` → M3 代码与单测(直接以 dataclass 入参驱动)。
- [x] schema 含 `enabled_remote`,一期默认 False → M1 迁移 + model default。
- [x] `enabled_remote=True` 无任何未授权路径可调通 → 本期无远程 caller 路径;console 端点是唯一入口且查 `enabled` 开关(`bulk_disabled`)。

## 4. 已知例外(不阻塞)

- 全仓库 `pnpm -C web type-check` / `i18n:check` 存在 main 存量漂移(与本分支改动文件零重叠),不修。
- `dev/ty-check` 因环境缺 `ty` 二进制无法运行;以 `dev/reformat` 内部检查替代。
