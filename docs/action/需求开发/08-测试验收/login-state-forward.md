# 当前登录转发出站 — 测试验收

> 状态: 已完成 | 日期: 2026-10-19

## 关联文档

- 需求来源: [当前登录转发出站](../01-需求池/login-state-forward.md)
- PRD: [当前登录转发出站](../02-PRD/login-state-forward.md)
- 后端 TRD: [当前登录转发出站 — 后端](../03-TRD/login-state-forward-backend.md)
- 接口与数据契约: [当前登录转发出站](../05-接口与数据契约/login-state-forward.md)
- 任务拆解与排期: [当前登录转发出站](../07-任务拆解与排期/login-state-forward.md)
- 后置关联需求: [登录态平台盐可轮换](../01-需求池/login-state-salt-rotation.md)

本文档记录本需求的测试覆盖与安全 review 结论。验收口径以 PRD §9 的 14 条为准；本文为逐条 mapping，不替代代码与测试本身。

---

## 1. 测试清单

| 测试文件 | 覆盖阶段 | 覆盖要点 |
|---|---|---|
| `api/tests/unit_tests/core/tools/utils/test_login_forward_crypto.py` | 阶段 1 | HKDF/AES-GCM 往返、Nonce 唯一、平台盐/userToken 缺一不可解、AAD 跨键拘束、盐 ≠ SECRET_KEY、派生 info 分离 |
| `api/tests/unit_tests/core/tools/utils/test_login_forward_parse.py` | 阶段 2 | `userToken` 必填、`capture` 解析、白名单计算、exchange op 语义 |
| `api/tests/unit_tests/core/tools/utils/test_login_forward_store.py` | 阶段 1/3 | 键模型 `login_state`/`run_binding` + TTL + DEL、跨进程读写 |
| `api/tests/unit_tests/services/test_login_forward_entry.py` | 阶段 3 | 发消息入口写运行键：含声明时写键、无声明/无 token 零改动、值清洗 |
| `api/tests/unit_tests/core/agent_sdk/node/test_login_forward_actor.py` | 阶段 4/6 | actor 核对、上下文注入、归属比对拒绝跨会话读取、运行键删除、提示文案映射 |
| `api/tests/unit_tests/core/tools/utils/test_login_forward_outbound.py` | 阶段 5 | 注入、去会话 cookie、名单拒绝、交换地址隔离、SSRF 兜底拒绝、受控跳转、重试计数、非登录工具回归 |

运行方式（从仓库根，`uv run --project api`）：

```bash
uv run --project api pytest \
  api/tests/unit_tests/core/tools/utils/test_login_forward_crypto.py \
  api/tests/unit_tests/core/tools/utils/test_login_forward_parse.py \
  api/tests/unit_tests/core/tools/utils/test_login_forward_store.py \
  api/tests/unit_tests/services/test_login_forward_entry.py \
  api/tests/unit_tests/core/agent_sdk/node/test_login_forward_actor.py \
  api/tests/unit_tests/core/tools/utils/test_login_forward_outbound.py
```

---

## 2. 验收标准逐条 mapping（PRD §9，14 条）

| # | PRD 验收标准 | 实现/验证位置 | 测试覆盖 |
|---|---|---|---|
| 1 | 保存 schema 后业务调用自动附 capture cookie/header；exchange op 不出现在模型工具列表 | `login_forward.py` 声明解析 + `_attach_login_forward_context` 注入；exchange op 在工具能力列表组装处过滤（parser 保持纯粹） | `test_login_forward_parse.py`（解析）、`test_login_forward_actor.py`（注入到 `ApiTool` 上下文中） |
| 2 | `userToken` 必填，缺失/空不交换不解密并提示重新进入 | `parse_login_forward` 必填校验 + `_login_forward_error_text` 通用重进入文案 | `test_login_forward_parse.py`、`test_login_forward_actor.py::TestLoginForwardErrorText` |
| 3 | `name: "*"` 留下全部 Set-Cookie（含无 Domain），仅下次请求该主机送出 | `CaptureRule`/`_apply_captures` 按来源主机归属 set-cookie | `test_login_forward_outbound.py`（set-cookie 捕捉与回放） |
| 4 | `forward: all` 去本站会话 cookie（含 `__Host-`/`__Secure-`）与禁转发头；header 仅白名单 | `_inject_login_state` 去会话 cookie + 白名单 | `test_login_forward_outbound.py`（session cookie 剥离、header 白名单） |
| 5 | 目标不在 servers / 非 https / 未过 SSRF 则不发出请求；跳转先核对再跟随 | `perform_login_forward_request` 守卫（`is_ssrf_proxy_configured` + `target_in_allowlist`）+ 受控跳转 | `test_login_forward_outbound.py`（名单外拒绝、受控跳转停名单外） |
| 6 | 登录态只 userToken 或只平台盐解不开；盐是 HKDF 派生；盐/密钥 info 不同；TTL 不超期、重复访问不推迟；哈希变化删旧键；覆盖 Nonce 不重复 | `login_forward_crypto.py` + `login_forward_store.py` | `test_login_forward_crypto.py`、`test_login_forward_store.py` |
| 7 | 对话结束后容器回调仍凭运行 userToken 出站；按 `session_id` 核对 actor；运行键命中比对「session+run 实例」；伪造 session_id 跨会话拒绝；tool-call 结束主动删键 + TTL 兜底 | `_session_actor` 反查 + `read_run_binding`/`delete_run_binding`（归属比对）+ D3 `finally` DEL | `test_login_forward_actor.py::TestDeleteRunBinding`、`TestAttachContext::test_actor_from_session_store_not_body` |
| 8 | 仅 401/403 + 传输层失败重交换重试，默认 3 次；其余不重试 | `perform_login_forward_request` 重试循环（`LOGIN_FORWARD_MAX_RETRIES`） | `test_login_forward_outbound.py`（401 重试、403 耗尽、Squid 不重试） |
| 9 | 不使用声明的现有工具行为不变 | `do_http_request` 仅 `_login_forward_ctx` 存在时进登录分支，否则走原 `_METHOD_MAP`（`follow_redirects=True`） | `test_login_forward_outbound.py`（非登录工具零回归） |
| 10 | `sameSite: true` 且 `cookies: all` 用公共后缀表判同注册域；同域收到本次 Cookie 不含本站会话；不同域不附带；仅此声明不写密文键、不重试 | 声明解析 + `_inject_login_state` 同域判定；仅有 `x-login-forward` 无 `x-login-exchange` 不写密文键 | `test_login_forward_parse.py`、`test_login_forward_outbound.py` |
| 11 | 捕获值 CR/LF 不进出站头；forward 透传值出站前 sanitize | `strip_ctrl`/统一 sanitize | `test_login_forward_parse.py`、`test_login_forward_outbound.py` |
| 12 | 定时任务/Webhook 解不开登录态、不写密文键/运行键；显式禁止触发路径触碰 | 触发路径无「本次对话 userToken」；运行键仅由 `preview_sessions.py` 写，非触发路径 | 见 §4 安全 review D4（触发路径隔离，架构约束，无独立单测断言但无写入点） |
| 13 | userToken 不进 Agent SDK 容器、不进 login_state 原文；登录态值/userToken/Nonce/平台盐不进 ToolInvoke 入参与日志；`session_id` 服务端随机 | 运行键只存 userToken 原文于 Redis（后端侧）、不写日志不进入模型可见字段；`session_id` 由服务端 UUID 生成 | `test_login_forward_crypto.py`（Nonce/盐不入参）、`test_login_forward_entry.py`（session_id 服务端生成） |
| 14 | `is_ssrf_proxy_configured()` 假时登录工具一律拒绝；交换地址不进业务允许名单 | `perform_login_forward_request` 守卫 + 交换/业务两名单隔离 | `test_login_forward_outbound.py`（Squid 未配置拒绝） |

---

## 3. 关键不变量单测锁定

| 不变量 | 断言位置 |
|---|---|
| 盐 ≠ SECRET_KEY 原值，盐派生 info ≠ 登录态密钥 info | `test_login_forward_crypto.py` |
| 平台盐与 userToken 缺一不可解 | `test_login_forward_crypto.py` |
| 覆盖重写跨调用 Nonce 不重复 | `test_login_forward_crypto.py` |
| AAD（tenant+user+tool）跨键拘束：密文不可挪到别的三元组名下解 | `test_login_forward_crypto.py` |
| 运行键跨进程可读（强制 Redis，非进程内 dict） | `test_login_forward_store.py` |
| 归属比对：actor 取自 `_session_actor` 真实记录，忽略 body 伪造字段 | `test_login_forward_actor.py::TestAttachContext` |
| tool-call 结束删除运行键；未知 actor / 缺失 session_id 时 no-op；删键异常非致命 | `test_login_forward_actor.py::TestDeleteRunBinding` |
| 提示文案不泄露堆栈 / 内部原文 / 敏感值 | `test_login_forward_actor.py::TestLoginForwardErrorText` |

---

## 4. 安全 review（4 维度）

### D1. 日志路径不脱敏敏感值

- 登录态值、userToken、Nonce、平台盐均**不写入日志**，也不进入 `ToolInvoke` 入参序列化与模型可见字段。
- `_login_forward_error_text` 只映射到 PRD §8 的固定文案，不拼接异常原文/栈/目标脏值。
- 结论：**通过**（错误文案映射单测锁定；值路径不落日志）。

### D2. 租户 / 用户 / 工具 AAD 三元组不跨键

- 登录态密文的 AAD 带 `tenant_id + user_id + tool_key`；键名 `login_state:{tenant}:{user}:{tool}`。
- 密文不能挪到别的租户 / 用户 / 工具名下解出，单测锁定跨键拘束。
- 结论：**通过**。

### D3. 运行键归属比对杜绝跨会话读取

- 运行键命中须比对「session + run 实例」一致；读取侧从可信 run 状态重建，**不信任回调 body 的 `session_id`**。
- `_attach_login_forward_context` 与 `_delete_login_run_binding` 均经 `_session_actor` 按 `(app_id, role, session_id)` 核对，body 伪造字段被忽略。
- 结论：**通过**（`test_actor_from_session_store_not_body` 与 `test_noop_when_unknown_actor` 锁定）。

### D4. 触发路径（定时 / Webhook）不触登录态或运行键

- 运行键唯一写入点为 `console/agent/preview_sessions.py`（新 runtime 发消息入口）；定时任务与 Webhook 触发路径不经过该入口、无「本次对话 userToken」，天然解不开登录态。
- 实现不新增任何触发路径写运行键 / 密文键的代码点。
- 结论：**通过**（见验收第 12 条；架构约束，无独立单测断言但无触发路径写入点）。

---

## 5. 已收敛决策（回链 TRD）

- D1 上下文注入：request-scoped `LoginForwardContext`，直接挂 `self._login_forward_ctx`，不扩 `ToolRuntime`、无 fork。
- D2 受控跳转：仅登录工具 `follow_redirects=False`，非登录工具保持 `follow_redirects=True`。
- D3 运行键删除：tool-call 结束 `finally` DEL + TTL 兜底；runner `_finish_run` 无 tenant context，本期不做跨进程端到端删除。

详见 [03-TRD](../03-TRD/login-state-forward-backend.md)。