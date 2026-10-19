# 当前登录转发出站 — 任务拆解与排期

> 状态: 已完成 | 日期: 2026-10-19

## 关联文档

- 需求来源: [当前登录转发出站](../01-需求池/login-state-forward.md)
- PRD: [当前登录转发出站](../02-PRD/login-state-forward.md)
- 后端 TRD: [当前登录转发出站 — 后端](../03-TRD/login-state-forward-backend.md)
- 接口与数据契约: [当前登录转发出站](../05-接口与数据契约/login-state-forward.md)
- 后置关联需求: [登录态平台盐可轮换](../01-需求池/login-state-salt-rotation.md)

本需求纯后端、无前端改动。按依赖顺序拆 6 个阶段，每阶段可独立提交、有明确退出标准。

---

## 阶段 1：加解密与 Redis 键模型（基础，无外部依赖）

- [ ] `login_forward_crypto.py`：平台盐 `HKDF-SHA256(ikm=SECRET_KEY, salt=None, info="login-state-salt-derive-v1")`（派生 info 与登录态密钥 info 严格不同，盐 ≠ SECRET_KEY 原值）+ `user_token_digest = HMAC-SHA256(key=userToken, msg=(tenant,user,tool))` + 密钥 `HKDF-SHA256(ikm=user_token_digest, salt=平台盐, info="login-state-salt-v0")` + AES-256-GCM + 12B 随机 Nonce + 版本头 + AAD（tenant+user+tool）。
- [ ] 键名常量 + 写入/读取封装：`login_state:{tenant}:{user}:{tool}`（TTL 取各项最早 + 工具上限，键内只存 user_token_digest 非原文）、`run_binding:{tenant}:{session}`（上限 TTL ≤15min）。
- [ ] 复用 `extensions.ext_redis.redis_client` + `serialize_redis_name_arg` 前缀。
- [ ] 单测：往返加解密、Nonce 非空且每次唯一、平台盐与 userToken 缺一不可解、AAD 跨键拘束、跨进程读取运行键、`盐 ≠ SECRET_KEY`、`盐派生 info ≠ 密钥 info`、覆盖重写跨调用 Nonce 不重复。

**退出标准**：`test_login_forward_crypto.py` 全绿；键模型单测覆盖跨进程读取。

---

## 阶段 2：schema 声明解析与白名单

- [ ] `login_forward.py`：从 schema 根读 `x-login-forward`、从操作读 `x-login-exchange`；校验 `userToken` 必填与格式、解析 `forward`/`capture`（含 `replay`）、计算允许名单（servers 主机 + 交换地址，仅 https、协议/主机/端口一致）。
- [ ] `ApiBasedToolSchemaParser` 产出 bundle 后，交换操作不进模型可见工具列表（判定放 `api_tools_manage_service` / 工具能力列表组装处，parser 保持纯粹）。
- [ ] 值清洗：CR/LF/控制字符剥离，非法项丢弃。
- [ ] 单测：`userToken` 必填校验、`capture`（set-cookie/header/body+expiresPath+replay）解析、白名单计算、exchange op 过滤。

**退出标准**：`test_login_forward_parse.py` 全绿；带声明的 schema 保存后交换 op 不出现在工具列表。

---

## 阶段 3：发消息入口写运行键（新 runtime 入口）

- [x] `console/agent/preview_sessions.py`（`PreviewSessionMessagesApi.post`，`facade.send` 前）：仅当应用含声明且 userToken 非空时，读 `request.cookies`/`headers`，写 `run_binding:{tenant}:{session}`（userToken + 同域 Cookie），设上限 TTL。
- [x] `userToken` 缺失/空 → 不写、不交换（复用 PRD §8 提示路径）。
- [x] 单测：含声明时写键、无声明/无 token 时零改动；值清洗。

> 入口已改为新 runtime（原初稿写 legacy `web/completion.py` / `console/app/completion.py`，无法与新 runtime `session_id` 关联）。

**退出标准**：`test_login_forward_entry.py` 全绿；非声明应用走既有路径零回归。

---

## 阶段 4：工具回调 actor 核对 + 上下文注入

- [x] `node_dify_tool_invoker.py` payload 增 `session_id`（non-breaking 可选字段，**由服务端随机生成，不可由模型或工具参数指定**）。
- [x] `http_surface._attach_login_forward_context`：接 `_session_actor` 用 `body["session_id"]` 反查操作者；核对失败零变异（不解密、不转发）。核对通过后构造 `LoginForwardContext`（见 TRD D1）。
- [x] 运行键读取做归属比对：从可信 run 状态重建，**不信任回调 body 的 session_id** 伪造跨会话读取（B2）。
- [x] 上下文挂 `self._login_forward_ctx`（D1：直接挂到 `get_agent_tool_runtime` 解析出的同一实例，不扩 `ToolRuntime`、无 fork），`do_http_request` 读取；`user_id` 语义不被污染。
- [x] 单测：带/不带 `session_id` 的核对分支；伪造 payload 不信任；归属比对拒绝跨会话读取；上下文传递到 `do_http_request`。

**退出标准**：`test_login_forward_actor.py` 全绿；未带 `session_id` 的登录工具显式 `unknown_session_actor`。

---

## 阶段 5：出站注入 + SSRF + 受控跳转 + 重试

- [x] `do_http_request` 登录工具分支（委托 `login_forward_outbound.perform_login_forward_request`）：注入 capture cookie/header；去本站会话 cookie（4.1 清单）与禁转发头；`forward: all` 时 header 白名单；`forward` 透传值出站前统一 sanitize CR/LF。
- [x] SSRF：出站仍走 `ssrf_proxy`，出站前核对目标在允许名单且 https，名单外不发请求（`login_forward_denied`）。**交换地址不进业务名单**（交换地址仅交换阶段可用、单独 SSRF 检查）；`is_ssrf_proxy_configured()` 为假时登录工具一律拒绝、不退直连（B3/B4）。
- [x] 受控跳转：登录工具 `follow_redirects=False`，逐跳核对名单 + 按来源主机沉淀 Set-Cookie；非登录工具保持 `follow_redirects=True`（TRD D2）。
- [x] 重试：仅 401/403 + 传输层失败，用本次运行 userToken 重交换覆盖 Redis，默认最多 3 次；其余不重试。
- [x] 单测：注入、去会话 cookie、名单拒绝、交换地址拒绝进入业务请求、Squid 未配置拒绝、受控跳转停在名单外、重试计数、非登录工具零回归。

**退出标准**：`test_login_forward_outbound.py` 全绿；非登录工具 `follow_redirects=True` 行为不变（验收第 9 条）。

---

## 阶段 6：运行键生命周期删除 + 提示文案收尾

- [x] 每次 login tool-call 结束时由回调进程主动 DEL `run_binding:{tenant}:{session}`（`http_surface._execute` 的 `finally`，`_delete_login_run_binding` 再次 `_session_actor` 核对归属、不信任 body）；success/failed/aborted 皆到 `finally`；进程崩溃靠上限 TTL 兜底（runner `_finish_run` 无 tenant context，本期不做跨进程端到端删除，D3）。
- [x] 失败提示按 PRD §8 表（`_login_forward_error_text` 映射 SSRF/名单拒绝/重试耗尽/通用重新进入），不作为 stack trace；登录态值/userToken/Nonce/平台盐不入模型可见参数、不写日志；`session_id` 服务端随机、不可被模型/工具参数指定。
- [x] 验收标准 14 条（含触发路径隔离）逐条 mapping 复核；补全关联文档链接与状态（见 [08-测试验收](../08-测试验收/login-state-forward.md)）。
- [x] 安全 review：日志路径不脱敏敏感值；租户/用户/工具 AAD 三元组不跨键；运行键归属比对杜绝跨会话读取；触发路径（定时/Webhook）不触登录态或运行键。

**退出标准**：运行结束删键可验证；崩溃场景 TTL 兜底可验证；PRD 12 条验收全 mapping；安全 review 通过。

---

## 提交节奏

每阶段验收后执行独立 `git commit`（不 `-n`、不 push，见仓库 hook 约定）：

1. 加解密与 Redis 键模型。
2. schema 声明解析与白名单。
3. 发消息入口写运行键。
4. 回调 actor 核对 + 上下文注入。
5. 出站注入 + SSRF + 受控跳转 + 重试。
6. 运行键删除 + 提示 + 验收收尾。

---

## 依赖与风险

| 依赖/风险 | 说明 |
|---|---|
| `_finish_run` 删键路径 | 运行终态在 runner 进程内，删键动作需跨到 Redis，阶段 6 前确认接缝（契约 §4.2 已标注）。 |
| `session_id` 旧容器兼容 | 新增可选字段 non-breaking；旧容器不接时登录工具显式 `unknown_session_actor`。 |
| 后端 integration 常规 CI-only | 阶段退出标准以 targeted 单测为准，不要求本地长服务。 |