# Agent 会话复用：CLI session_id/resume 未区分

> 状态: 已完成 | 日期: 2026-08-30

## 修复结论（2026-08-30）

采用**方案 A**：探测下沉到 adapter 的 `open()`。

- 改动文件：`api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py`
  - `open()` 前新增 `_resolve_create_or_resume(session_id, options)`：用 `get_session_info(session_id, directory=options.cwd)`（`asyncio.to_thread` 包，避免阻塞 event loop）探测本地 `claude/` 转录是否已有该会话。
  - 已存在 → `dataclasses.replace(options, session_id=None, resume=session_id)`（恢复）。
  - 不存在 → `dataclasses.replace(options, session_id=session_id, resume=None)`（创建）。
  - `build_options` / `options_factory` / `RuntimeLaunchRequest` / `session_registry` / `session_actor` 均未改动，create/resume 决策收敛在 adapter 一层。
- 回归测试：`api/tests/unit_tests/core/agent_sdk/adapters/test_claude_agent_sdk_runtime.py` 新增 3 例（不存在走 create、已存在走 resume、探测目录取 `cwd`），adapter 单测 20 passed；ruff format/check、类型检查通过。
- 真实 E2E 验证：agent-node 重启（内存 registry 清空）后，浏览器复用重启前创建的会话 `bb36fe86`（转录 5 行 → 25 行，多轮 append），容器日志 `already in use` / `ProcessError` 均为 0，历史上下文正确恢复。

以下为原始需求记录，保留备查。

---

## 关联文档

- 总体规划: [roadmap](../00-总体规划/roadmap.md)
- PRD（旧方案已废弃归档）: [agent-sdk-mvp](../99-归档/agent-sdk-mvp-legacy/02-PRD-agent-sdk-mvp.md)

在浏览器真实 E2E 中定位到的一个真实架构缺陷（未修复）。Preview 会话首条消息可正常触发 Claude 流式返回，但会话记录一旦在容器侧持久化、随后 Runner 重启（agent-node 重启 / 容器重建）后，再向同一会话发消息即失败。

---

## P0：SessionActor 打开 SDK 会话时未区分「创建」与「恢复」

**问题现象：**

- 容器内 Claude CLI 子进程启动即退出（exit 1），报 `Error: Session ID <平台 session_id> is already in use.`。
- 表现在前端：assistant 气泡出现但内容为空 / 停在运行态，或返回 API 错误；SSE 流只发 `message_accepted` 后无 `message`/`message_end`。

**根因：**

- `RuntimeLaunchRequest` 无条件把**平台 session_id** 作为 Claude CLI 的 `--session-id`（创建新会话）传入，`resume` 恒为 `None`。
  - `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py`：`build_options` 里 `session_id=request.session_id`，`resume=request.resume`（永远 None）。
  - `api/entrypoints/agent_runner.py`：`build_registry` 的 `options_factory` 只传 `session_id`，从不设 `resume`。
- Claude CLI 的 `--session-id` 要求全新未使用的 id；同一 id 二次创建即冲突。
- 正常路径下一个平台 session 只 `open` 一次（`SessionActor` 常驻、`SessionRegistry` 缓存），但：
  - CLI 会话记录持久化在 bind-mount 的 `claude/` 目录（`CLAUDE_CONFIG_DIR`）；
  - 内存里的 `SessionRegistry` 在 Runner 进程重启 / 容器重建后清空；
  - 于是「CLI 侧已存在该会话，但内存 actor 没了」→ 下一条消息 `get_or_create` 重新 `open` → 再次 `--session-id <同一 id>` → `already in use`。

**正确语义：**

- 该会话的 CLI 记录**不存在** → 用 `session_id=` 创建。
- **已存在** → 用 `resume=<session_id>` 恢复，不再传 `session_id`。

**候选方案（待评审，未决策）：**

- 方案 A（倾向根治）：`open`/`build_options` 前探测 `claude/` 是否已有该 session（复用现成的 `ClaudeSdkSessionReader.list_sessions()`）；存在则构造带 `resume`、不带 `session_id` 的 options。语义正确，且贴合会话持久化设计方向。
- 方案 B（权宜）：捕获 `already in use` 特定错误后退回用 `resume` 重试一次。改动小但把探测逻辑藏进错误处理，不够干净。

**退出条件：**

- 同一平台 session 在 Runner 重启 / 容器重建后仍可继续多轮对话（恢复历史、不报 `already in use`）。
- 覆盖回归测试：首条消息创建、重启后续消息走 resume、真实 E2E 多轮。

**涉及文件：**

- `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py`（`build_options` / `open` / `ClaudeSdkSessionReader`）
- `api/entrypoints/agent_runner.py`（`build_registry` 的 `options_factory`）
- `api/core/agent_sdk/application/runner/session_registry.py`、`session_actor.py`（生命周期理解，可能无需改）

**备注：**

- 本缺陷是在浏览器 E2E 收尾阶段定位的；同批次暴露的其它接线/环境/权限问题已在当次修复并补回归测试，不在此需求池条目范围内。
- 与会话持久化的降级设计相关（session_store → PG 兜底），修复时一并对齐。
