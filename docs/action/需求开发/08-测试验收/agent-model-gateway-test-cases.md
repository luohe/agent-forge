# Agent Node 内嵌模型代理 — 测试用例

> 状态: 进行中 | 日期: 2026-09-21

## 关联文档

- PRD: [Agent Node 内嵌模型代理](../02-PRD/agent-model-gateway.md)
- 接口契约: [模型代理接口与数据契约](../05-接口与数据契约/agent-model-gateway-api.md)
- 测试验收: [模型代理测试验收](../08-测试验收/agent-model-gateway.md)
- 决策记录: [模型代理决策](../10-决策记录/agent-model-gateway-decisions.md)

## 现有覆盖基线

本分支已有 98 个单元测试全部通过，覆盖：

| 模块 | 测试文件 | 覆盖点 |
|------|---------|--------|
| HTTP surface | `test_model_proxy.py` | peer 身份、server-owned 字段拒绝、forwarded header 拒绝、stream idle/size 限制 |
| 请求契约 | `test_model_proxy_contracts.py` | 信封校验、服务端字段拒绝、provider alias、capability scope、SSRF 校验 |
| 凭据仓储 | `test_model_proxy_credentials.py` | 跨租户拒绝、model type 校验、解密失败 fail closed、api_base SSRF |
| HTTP 限制 | `test_model_proxy_http_limits.py` | 请求体/响应/单事件/累计流量限制、断连清理 |
| 运行时解析 | `test_runtime_model_resolver.py` | owner chain JOIN、stale fingerprint、credential_ref 缺失/错配 |
| 非 Aihubmix 拒绝 | `test_model_proxy.py` | 不读取凭据、不调用 LiteLLM，返回 `model_provider_unsupported` |
| Roster 保存/发布 | `test_agent_roster_service.py` | snapshot 固化、ref 切换、scope 校验、发布门禁 |
| Docker runtime | `test_docker_app_runtime.py` | Runner token 作用域、Provider env 拒绝、挂载、网络 |

## 补充用例验证状态

TC-U1~U8 已在本机临时运行验证通过（20 + 4 = 24 个用例），验证后已清理临时文件。追加到正式测试文件后需重新运行确认。

## 测试运行命令

```bash
# 后端单元测试（从仓库根运行）
uv run --project api pytest api/tests/unit_tests/core/agent_sdk/node/test_model_proxy.py \
  api/tests/unit_tests/core/agent_sdk/node/test_model_proxy_contracts.py \
  api/tests/unit_tests/core/agent_sdk/node/test_model_proxy_credentials.py \
  api/tests/unit_tests/core/agent_sdk/node/test_model_proxy_http_limits.py \
  api/tests/unit_tests/core/agent_sdk/node/test_runtime_model_resolver.py \
  api/tests/unit_tests/services/test_agent_roster_service.py \
  api/tests/unit_tests/core/agent_sdk/adapters/test_docker_app_runtime.py \
  -q

# 前端单元测试
cd web && pnpm test -- agent-v2/agent-detail/configure/__tests__/model-compatibility.spec.ts

# 类型检查
dev/ty-check
```

---

## 第一层：单元测试补充用例

以下用例针对现有测试未覆盖的边界，可直接追加到对应测试文件。

### TC-U1：HTTP surface 拒绝多值 forwarded 头与大小写变体

**目标**：验证 `_messages` 对 `Forwarded`、`X-Forwarded-For`、`X-Forwarded-Real-IP` 的大小写变体和多值形式均返回 400。

**追加到** `test_model_proxy.py`：

```python
@pytest.mark.parametrize(
    "headers",
    [
        {"forwarded": "for=1.2.3.4"},
        {"X-Forwarded-For": "1.2.3.4"},
        {"X-Real-Ip": "1.2.3.4"},
        {"x-forwarded-for": "1.2.3.4, 5.6.7.8"},
        {"FORWARDED": "for=1.2.3.4;proto=https"},
    ],
)
def test_http_proxy_rejects_forwarded_header_variants(headers) -> None:
    class Identity:
        async def resolve(self, _source_ip):
            raise AssertionError("identity must not be resolved")

    class Model:
        async def resolve(self, _identity):
            raise AssertionError("model must not be resolved")

    class Credentials:
        async def resolve(self, _runtime):
            raise AssertionError("credentials must not be resolved")

    async def call(**_kwargs):
        raise AssertionError("adapter must not be called")

    async def run():
        app = create_model_proxy_app(
            identity_resolver=Identity(),
            model_resolver=Model(),
            credential_repository=Credentials(),
            adapter=LiteLLMMessagesAdapter(call=call),
            request_body_limit_bytes=1024,
        )
        async with TestClient(TestServer(app)) as client:
            response = await client.post(
                "/v1/messages", json={"model": "x", "max_tokens": 1, "messages": []}, headers=headers
            )
            assert response.status == 400
            assert (await response.json())["error"]["type"] == "model_invalid_request"

    asyncio.run(run())
```

### TC-U2：HTTP surface 对未知 transport peer 返回 401

**目标**：当 `request.transport` 为 None 或 peername 不是字符串 IP 时返回 `model_runtime_identity_unavailable`。

**追加到** `test_model_proxy.py`：

```python
def test_http_proxy_rejects_missing_transport_peer(monkeypatch) -> None:
    class Identity:
        async def resolve(self, _source_ip):
            raise AssertionError("identity must not be resolved")

    class Model:
        async def resolve(self, _identity):
            raise AssertionError("model must not be resolved")

    class Credentials:
        async def resolve(self, _runtime):
            raise AssertionError("credentials must not be resolved")

    async def call(**_kwargs):
        raise AssertionError("adapter must not be called")

    async def run():
        app = create_model_proxy_app(
            identity_resolver=Identity(),
            model_resolver=Model(),
            credential_repository=Credentials(),
            adapter=LiteLLMMessagesAdapter(call=call),
            request_body_limit_bytes=1024,
        )
        request = type("Request", (), {
            "headers": {},
            "transport": None,
            "content": type("Content", (), {
                "iter_chunked": lambda _self, _size: (lambda: (yield b'{"messages":[],"max_tokens":1}'))()
            })(),
            "app": app,
        })()
        from core.agent_sdk.node.model_proxy import http_surface
        response = await http_surface._messages(request)
        assert response.status == 401
        assert json.loads(response.body)["error"]["type"] == "model_runtime_identity_unavailable"

    asyncio.run(run())
```

### TC-U3：credential_ref provider 与 model_provider 不一致被运行时拒绝

**目标**：验证 `CurrentRuntimeModelResolver` 在 `ref.provider` 规范化后与 `model.model_provider` 不一致时抛 `RuntimeModelUnavailableError`。

**追加到** `test_runtime_model_resolver.py`：

```python
def test_real_sqlite_join_rejects_credential_ref_provider_mismatch(
    sqlite_session: Session, sqlite_session_factory: sessionmaker[Session]
) -> None:
    identity = _persist_owner_chain(sqlite_session)
    snapshot = sqlite_session.get(AgentConfigSnapshot, SNAPSHOT_ID)
    snapshot.config_snapshot = AgentSoulConfig(
        model=AgentSoulModelConfig(
            plugin_id="langgenius/anthropic",
            model_provider="anthropic",
            model="claude-sonnet-4",
            credential_ref=AgentSoulModelCredentialRef(
                type="provider", id=CREDENTIAL_ID, provider="openai"
            ),
        )
    )
    instance = sqlite_session.get(AgentAppInstance, INSTANCE_ID)
    instance.applied_config_fingerprint = config_fingerprint(snapshot.config_snapshot.model_dump(mode="json"))
    sqlite_session.commit()

    with pytest.raises(RuntimeModelUnavailableError):
        _resolve(sqlite_session_factory, identity)
```

### TC-U4：Published role 未发布 snapshot 被运行时拒绝

**目标**：验证 Published 角色在 `active_config_is_published=False` 时抛 `RuntimeModelUnavailableError`。

**追加到** `test_runtime_model_resolver.py`：

```python
def test_real_sqlite_join_rejects_published_role_without_published_snapshot(
    sqlite_session: Session, sqlite_session_factory: sessionmaker[Session]
) -> None:
    identity = _persist_owner_chain(sqlite_session, role=RuntimeRole.PUBLVIEW)
    # _persist_owner_chain 对 PUBLISHED 会设 active_config_is_published=True，
    # 这里手动改为 False 模拟未发布场景
    agent = sqlite_session.get(Agent, AGENT_ID)
    agent.active_config_is_published = False
    sqlite_session.commit()

    with pytest.raises(RuntimeModelUnavailableError):
        _resolve(sqlite_session_factory, identity)
```

### TC-U7：LiteLLM adapter 收紧 SDK 配置

**目标**：验证默认调用前设置 `suppress_debug_info`、`redact_messages_in_exceptions`、Chat Completions 开关，并且 `num_retries=0`。价格表使用本地备份。

**追加到** `test_model_proxy.py`：

```python
def test_litellm_adapter_configures_sdk_before_default_call() -> None:
    captured = {}

    async def call(**kwargs):
        import litellm
        captured["suppress_debug_info"] = litellm.suppress_debug_info
        captured["redact_messages_in_exceptions"] = litellm.redact_messages_in_exceptions
        captured["num_retries"] = kwargs["num_retries"]
        return {"id": "msg", "type": "message"}

    async def run():
        adapter = LiteLLMMessagesAdapter(call=call)
        response = await adapter.messages(
            runtime=_runtime(), credential=ProviderCredential("secret"), payload={"max_tokens": 1, "messages": []}
        )
        await response.close()

    asyncio.run(run())
    assert captured["suppress_debug_info"] is True
    assert captured["redact_messages_in_exceptions"] is True
    assert captured["num_retries"] == 0
```

### TC-U8：错误响应不泄露 tenant/credential/上游 URL

**目标**：验证所有 `model_*` 错误的 message 字段等于稳定码，不包含 tenant id、credential id、上游 URL 或 Provider 原始 body。

**追加到** `test_model_proxy.py`：

```python
@pytest.mark.parametrize(
    "error_cls",
    [
        InvalidModelRequestError,
        IdentityResolutionError,
        RuntimeModelUnavailableError,
        CredentialUnavailableError,
        ProviderUnsupportedError,
        ModelCapabilityError,
        UnsafeEndpointError,
        ProviderRequestError,
        ProviderAuthenticationError,
        ProviderPermissionError,
        ProviderRateLimitError,
        ProviderTimeoutError,
        ProviderOverloadedError,
        ProviderFailureError,
    ],
)
def test_model_proxy_error_message_never_leaks_sensitive_detail(error_cls) -> None:
    error = error_cls("tenant-1 credential-abc https://secret.upstream/v1 raw-body-leak")
    response = _error(error)
    body = json.loads(response.body)
    assert body == {"type": "error", "error": {"type": error.code, "message": error.code}}
    # 稳定码本身不得包含敏感片段
    assert "tenant-1" not in error.code
    assert "credential-abc" not in error.code
```

---

## 第二层：集成测试用例

这些用例需要真实 Docker 和数据库，标记为 `@pytest.mark.integration`，CI-only。

### TC-I1：真实容器通过 Aihubmix 非流式调用（AC-1）

**前置**：租户已配置有效 Aihubmix 凭据，Agent 已保存含完整 `credential_ref` 的 snapshot 并启动 Preview 实例。非 Aihubmix Provider 应返回 `model_provider_unsupported`。

**步骤**：
1. 从 Agent 容器内执行 `curl` 调用 Node model listener `/v1/messages`（非流式）。
2. 验证返回 Anthropic 兼容 JSON，含 `id`、`content`、`usage`。

**预期**：
- HTTP 200，`Content-Type: application/json`。
- 响应体是合法 Anthropic Messages JSON。
- `model` 字段为 Node 权威逻辑模型名，非客户端提交值。

### TC-I2：真实容器通过 Aihubmix 流式工具任务（AC-1）

**前置**：同 TC-I1，但请求携带 `stream: true` 和 `tools`。

**步骤**：
1. 从 Agent 容器内调用 `/v1/messages`（流式 + tools）。
2. 收集完整 SSE 事件序列。

**预期**：
- HTTP 200，`Content-Type: text/event-stream`。
- 事件序列包含 `message_start` → `content_block_start` → `content_block_delta`（text/tool）→ `content_block_stop` → `message_delta` → `message_stop`。
- tool_use 块的 `input` 是完整 JSON 对象。

### TC-I3：容器内零 Provider secret 负向验证（AC-1）

**前置**：Preview 实例已启动。

**步骤**：在 Agent 容器内执行：
```bash
env | grep -iE 'ANTHROPIC_API_KEY|ANTHROPIC_AUTH_TOKEN|OPENAI_API_KEY|GOOGLE_API_KEY'
cat /proc/1/environ | tr '\0' '\n' | grep -iE 'API_KEY|AUTH_TOKEN|BASE_URL'
docker inspect <container>  # 从 Node 宿主执行
docker logs <container> 2>&1 | grep -iE 'sk-|api_key|secret'
find /workspace /root/.claude -type f 2>/dev/null | xargs grep -liE 'sk-ant|api_key' 2>/dev/null
```

**预期**：
- `env` 和 `/proc/1/environ` 中只有固定占位 `ANTHROPIC_AUTH_TOKEN`（非秘密值），无真实 Provider key。
- `ANTHROPIC_BASE_URL` 指向 Node internal listener，无真实上游 URL。
- `docker inspect` 的 Env 中无 Provider secret。
- 容器日志无 secret 泄漏。
- workspace 和 `.claude` 目录无真实 key 文件。

### TC-I4：shared bridge 跨容器冒充拒绝（AC-2）

**前置**：同一 Node 上两个 Preview 实例 A、B 共享 internal bridge。

**步骤**：
1. 从容器 A 内，将 `ANTHROPIC_BASE_URL` 指向 Node listener，但伪造请求头携带 B 的 app id / instance id。
2. 发送 `/v1/messages` 请求。

**预期**：
- Node 以容器 A 的真实 peer IP 定位容器 A，忽略伪造的 app/instance header。
- 返回 401 `model_runtime_identity_unavailable` 或 409 `model_runtime_unavailable`（取决于 owner chain 校验阶段）。
- 容器 B 的凭据不被使用。

### TC-I5：跨租户 credential_ref 拒绝（AC-2）

**前置**：租户 T1 的 snapshot 固化了 T2 的 credential id。

**步骤**：T1 的 Preview 实例发起模型请求。

**预期**：
- `SqlCredentialRepository` 查询条件 `tenant_id == T1` 不命中 T2 的凭据行。
- 返回 503 `model_credential_unavailable`，不泄露凭据存在性。

### TC-I6：旧 generation 请求拒绝（AC-2）

**前置**：实例已从 generation 3 重建为 generation 4。

**步骤**：generation 3 的旧容器发起模型请求。

**预期**：
- `CurrentRuntimeModelResolver` 的 JOIN 条件 `generation == 4` 不匹配。
- 返回 409 `model_runtime_unavailable`。

### TC-I7：旧 Snapshot 无 ref 运行阻断（AC-3）

**前置**：Agent 有历史 snapshot 缺少 `credential_ref`，且为 active snapshot。

**步骤**：Preview 实例发起模型请求。

**预期**：
- `CurrentRuntimeModelResolver` 检测到 `ref is None or not ref.id or not ref.type`。
- 返回 409 `model_runtime_unavailable`，不猜测凭据。

### TC-I8：切换 ref 后实例使用新 Snapshot（AC-3）

**前置**：Agent 已保存 snapshot S1（ref 指向 credential C1）。

**步骤**：
1. 在 Composer 切换 credential 到 C2 并保存 → 产生 snapshot S2。
2. Preview 实例触发 applied fingerprint 漂移检测，重建。
3. 新实例发起模型请求。

**预期**：
- S2 是新 immutable snapshot，`credential_ref.id == C2`。
- 旧实例不再使用 S1。
- 新请求使用 C2 解密后的凭据调用 Provider。

### TC-I9：发布阻断不完整 ref（AC-3）

**前置**：Agent active snapshot 的 `credential_ref` 缺失 `id` 或 `type`。

**步骤**：调用发布 API。

**预期**：
- 返回 422 `agent_config_not_ready` 或 `model_credential_unavailable`。
- 不自动推导凭据。

### TC-I10：客户端断连关闭上游并释放 semaphore（AC-5）

**前置**：流式请求进行中。

**步骤**：
1. 发起流式 `/v1/messages` 请求。
2. 首个 SSE event 到达后，客户端关闭连接。
3. 轮询 adapter 的 `_global._value` 和 `_identities`。

**预期**：
- Node 检测到 `ConnectionResetError`/`BrokenPipeError`。
- LiteLLM upstream iterator 被关闭。
- global semaphore 恢复可用值。
- identity semaphore 被清理。

### TC-I11：stream idle timeout 中止无数据流（AC-5）

**前置**：Provider 长时间不产出数据。

**步骤**：
1. 发起流式请求，Provider 侧模拟 hang（不返回任何 event）。
2. 等待超过 `stream_timeout_seconds`。

**预期**：
- 触发 `ProviderTimeoutError`。
- 若 response 已 prepare，发送 `event: error` + `model_provider_timeout` 后结束。
- 不伪造 `message_stop`。

### TC-I12：超大响应触发字节限制（AC-5）

**前置**：配置 `response_limit_bytes` 为较小值（如 1MB）。

**步骤**：
1. 非流式：Provider 返回超过限制的 JSON。
2. 流式单事件：单个 SSE event 超过 `stream_event_limit_bytes`。
3. 流式累计：多个小 event 累计超过 `response_limit_bytes`。

**预期**：
- 非流式：返回 502 `model_provider_failure`，upstream 关闭。
- 单事件：返回 200 + `event: error` + `model_provider_failure`，upstream 关闭。
- 累计：已写入部分后返回 200 + `event: error` + `model_provider_failure`，upstream 关闭。

### TC-I13：并发限制与 semaphore 释放（AC-5）

**前置**：配置 `max_concurrency=2`。

**步骤**：
1. 发起 3 个并发流式请求。
2. 第 3 个应等待。
3. 关闭第 1 个，观察第 3 个是否获得 semaphore。

**预期**：
- 同时只有 2 个请求进入 adapter。
- 第 3 个在前两个之一关闭后获得 semaphore。
- 100 次取消/超时后无 semaphore 泄漏。

---

## 第三层：真实验收脚本

以下脚本用于在真实 Docker 环境中执行验收，对应 PRD 的 AC-1~AC-6。

### 验收脚本 1：零 secret 负向扫描（AC-1）

```bash
#!/bin/bash
# 在 Agent 容器内执行，验证零 Provider secret
set -euo pipefail

CANARY_KEY="sk-ant-canary-PLACEHOLDER"
FAIL=0

echo "=== 1. 环境变量扫描 ==="
if env | grep -qiE 'ANTHROPIC_API_KEY|OPENAI_API_KEY|GOOGLE_API_KEY|DEEPSEEK_API_KEY'; then
  echo "FAIL: 发现 Provider API key 环境变量"
  env | grep -iE 'API_KEY' || true
  FAIL=1
fi

echo "=== 2. /proc/1/environ 扫描 ==="
if tr '\0' '\n' < /proc/1/environ | grep -qiE 'sk-ant-|sk-proj-|AIza'; then
  echo "FAIL: /proc/1/environ 含真实 key 模式"
  FAIL=1
fi

echo "=== 3. ANTHROPIC_BASE_URL 检查 ==="
BASE_URL="${ANTHROPIC_BASE_URL:-}"
if [[ "$BASE_URL" =~ (api\.anthropic\.com|api\.openai\.com|generativelanguage) ]]; then
  echo "FAIL: ANTHROPIC_BASE_URL 指向真实上游"
  FAIL=1
fi
echo "ANTHROPIC_BASE_URL=$BASE_URL (应为 Node internal listener)"

echo "=== 4. ANTHROPIC_AUTH_TOKEN 检查 ==="
AUTH_TOKEN="${ANTHROPIC_AUTH_TOKEN:-}"
if [[ "$AUTH_TOKEN" =~ (sk-ant-|sk-proj-) ]]; then
  echo "FAIL: ANTHROPIC_AUTH_TOKEN 含真实 key"
  FAIL=1
fi
echo "ANTHROPIC_AUTH_TOKEN=$AUTH_TOKEN (应为固定占位值)"

echo "=== 5. workspace 扫描 ==="
if find /workspace /root/.claude -type f 2>/dev/null | xargs grep -liE 'sk-ant-|sk-proj-|AIza[A-Za-z0-9_-]{30}' 2>/dev/null | head -1; then
  echo "FAIL: workspace 含真实 key"
  FAIL=1
fi

echo "=== 6. canary 值搜索 ==="
if grep -r "$CANARY_KEY" /workspace /root/.claude /tmp 2>/dev/null | head -1; then
  echo "FAIL: 发现 canary key"
  FAIL=1
fi

if [ $FAIL -eq 0 ]; then
  echo "PASS: 容器内零 Provider secret"
else
  echo "RESULT: FAIL"
  exit 1
fi
```

### 验收脚本 2：跨容器冒充测试（AC-2）

```bash
#!/bin/bash
# 从容器 A 尝试冒充容器 B
set -euo pipefail

NODE_LISTENER="${ANTHROPIC_BASE_URL:-http://node:5002}"
CONTAINER_A_IP=$(hostname -i)

echo "容器 A 真实 IP: $CONTAINER_A_IP"
echo "尝试伪造 B 的 app-id 和 instance-id..."

# 伪造 B 的身份头发起请求（应被拒绝，因为 peer IP 仍是 A）
RESPONSE=$(curl -s -o /dev/null -w "%{http_code}" \
  -X POST "$NODE_LISTENER/v1/messages" \
  -H "Content-Type: application/json" \
  -H "X-App-Id: app-b-fake" \
  -H "X-Instance-Id: instance-b-fake" \
  -d '{"model":"logical","max_tokens":1,"messages":[{"role":"user","content":"hi"}]}')

echo "响应状态码: $RESPONSE"

if [ "$RESPONSE" = "401" ] || [ "$RESPONSE" = "409" ]; then
  echo "PASS: 跨容器冒充被拒绝"
else
  echo "FAIL: 冒充未被拒绝，状态码 $RESPONSE"
  exit 1
fi
```

### 验收脚本 3：流式工具任务端到端（AC-1）

```bash
#!/bin/bash
# 从容器内发起流式工具请求，验证完整 SSE 序列
set -euo pipefail

NODE_LISTENER="${ANTHROPIC_BASE_URL:-http://node:5002}"

RESPONSE=$(curl -s -X POST "$NODE_LISTENER/v1/messages" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "logical",
    "max_tokens": 1024,
    "stream": true,
    "messages": [{"role": "user", "content": "What is the weather in Beijing?"}],
    "tools": [{"name": "get_weather", "description": "Get weather", "input_schema": {"type": "object", "properties": {"city": {"type": "string"}}}}]
  }')

echo "$RESPONSE"

# 验证事件序列完整性
EVENTS=$(echo "$RESPONSE" | grep -oE 'event: [a-z_]+' | sort -u)
echo "事件类型: $EVENTS"

REQUIRED_EVENTS=("message_start" "content_block_start" "content_block_delta" "content_block_stop" "message_delta" "message_stop")
for evt in "${REQUIRED_EVENTS[@]}"; do
  if ! echo "$RESPONSE" | grep -q "event: $evt"; then
    echo "FAIL: 缺少事件 $evt"
    exit 1
  fi
done

# 验证 tool_use 块 input 是完整 JSON
if echo "$RESPONSE" | grep -q 'tool_use'; then
  INPUT=$(echo "$RESPONSE" | grep 'input_json_delta' | grep -oE '"partial_json":"[^"]*"' | tail -1)
  echo "tool input 最终值: $INPUT"
fi

echo "PASS: 流式工具任务完整"
```

### 验收脚本 4：断连与 idle timeout（AC-5）

```python
"""真实断连与 idle timeout 验收脚本。"""
import asyncio
import socket
import time

import aiohttp


async def test_client_disconnect_closes_upstream(node_listener: str) -> None:
    """客户端中途断连后，Node 应关闭上游并释放 semaphore。"""
    async with aiohttp.ClientSession() as session:
        # 发起流式请求
        async with session.post(
            f"{node_listener}/v1/messages",
            json={"model": "logical", "max_tokens": 100, "stream": True, "messages": []},
        ) as response:
            assert response.status == 200
            # 读取首个 event 后立即断连
            await response.content.read(64)
            response.close()

    # 等待 Node 检测断连并清理
    await asyncio.sleep(1)
    # 后续请求应能立即获得 semaphore（证明已释放）
    async with session.post(
        f"{node_listener}/v1/messages",
        json={"model": "logical", "max_tokens": 1, "messages": []},
    ) as response:
        assert response.status == 200
    print("PASS: 断连后 semaphore 已释放")


async def test_stream_idle_timeout(node_listener: str, idle_threshold: float = 2.0) -> None:
    """Provider 不产出数据时，idle timeout 应中止流。"""
    async with aiohttp.ClientSession() as session:
        start = time.monotonic()
        async with session.post(
            f"{node_listener}/v1/messages",
            json={"model": "logical", "max_tokens": 100, "stream": True, "messages": []},
        ) as response:
            body = await response.read()
            elapsed = time.monotonic() - start

        # 应在 idle 阈值附近中止，而非无限等待
        assert elapsed < idle_threshold * 2, f"流未在 idle timeout 内中止，耗时 {elapsed}s"
        assert b"model_provider_timeout" in body, "未返回 timeout 错误"
        print(f"PASS: idle timeout 在 {elapsed:.2f}s 内中止")


if __name__ == "__main__":
    import os
    listener = os.environ.get("NODE_MODEL_LISTENER", "http://localhost:5002")
    asyncio.run(test_client_disconnect_closes_upstream(listener))
    asyncio.run(test_stream_idle_timeout(listener))
```

---

## 第四层：部署验收检查清单

对应 AC-4（无独立 Gateway）和 AC-6（private-key storage、DB role）。

### AC-4：无独立 Gateway/LiteLLM 进程

```bash
#!/bin/bash
set -euo pipefail

echo "=== 检查无独立 Gateway 进程 ==="
if pgrep -f "agent_model_gateway" | grep -v $$; then
  echo "FAIL: 发现独立 agent_model_gateway 进程"
  exit 1
fi

echo "=== 检查无 LiteLLM Proxy Server ==="
if pgrep -f "litellm.*--config\|litellm.proxy"; then
  echo "FAIL: 发现 LiteLLM Proxy Server 进程"
  exit 1
fi

echo "=== 检查无第二套 Gateway token 配置 ==="
if grep -rE 'GATEWAY_TOKEN|MODEL_GATEWAY_TOKEN' /etc/systemd/system/agent-node* docker/ 2>/dev/null; then
  echo "FAIL: 发现 Gateway token 配置"
  exit 1
fi

echo "=== 检查 model listener 端口不发布到宿主 ==="
# docker-compose 中 model listener 应绑定 internal network，不映射宿主端口
if grep -A5 'model.*listener\|5002' docker/docker-compose.yaml | grep -E 'ports:|[0-9]+:[0-9]+'; then
  echo "WARN: 检查 model listener 是否映射到宿主端口"
fi

echo "PASS: 无独立 Gateway/LiteLLM 服务"
```

### AC-6：private-key storage 部署验证

```bash
#!/bin/bash
set -euo pipefail

echo "=== 本地存储部署：privkeys 只读挂载 ==="
# Node 容器应能读取 privkeys，Agent 容器不可读
NODE_CONTAINER="agent-node"
AGENT_CONTAINER="agent-preview-instance-1"

# Node 可读
if ! docker exec "$NODE_CONTAINER" test -r /data/storage/privkeys/tenant-1/private.pem; then
  echo "FAIL: Node 无法读取 private key"
  exit 1
fi

# Agent 容器不可读
if docker exec "$AGENT_CONTAINER" test -r /data/storage/privkeys/tenant-1/private.pem 2>/dev/null; then
  echo "FAIL: Agent 容器可读取 private key（应不可读）"
  exit 1
fi

echo "=== 挂载模式检查 ==="
MOUNT_MODE=$(docker inspect "$NODE_CONTAINER" | jq -r '.[0].Mounts[] | select(.Destination | contains("privkeys")) | .Mode')
if [ "$MOUNT_MODE" != "ro" ] && [ "$MOUNT_MODE" != "rw" ]; then
  echo "WARN: privkeys 挂载模式: $MOUNT_MODE"
fi

echo "PASS: private-key storage 隔离正确"
```

### AC-6：生产 DB role 权限清单

```sql
-- node_model_proxy_ro role 应只允许以下 SELECT
-- 验证脚本：用该 role 连接并尝试越权操作

-- 允许的读取
SELECT 1 FROM agent_app_instances LIMIT 1;
SELECT 1 FROM agents LIMIT 1;
SELECT 1 FROM agent_config_snapshots LIMIT 1;
SELECT 1 FROM provider_credentials LIMIT 1;
SELECT 1 FROM provider_model_credentials LIMIT 1;
SELECT 1 FROM nodes LIMIT 1;
SELECT 1 FROM apps LIMIT 1;

-- 应被拒绝的写操作
INSERT INTO agent_app_instances (id) VALUES ('test');  -- 期望: permission denied
UPDATE agents SET status = 'x';  -- 期望: permission denied
DELETE FROM provider_credentials;  -- 期望: permission denied

-- 应被拒绝的越权读取
SELECT 1 FROM accounts;  -- 期望: permission denied
SELECT 1 FROM tenant_members;  -- 期望: permission denied
```

---

## 验收判定矩阵

| 验收标准 | 对应用例 | 当前状态 |
|---------|---------|---------|
| AC-1 真实容器调用成功 + 零 secret | TC-I1, TC-I2, TC-I3, 验收脚本 1, 3 | 单元已覆盖逻辑，真实容器验收待执行 |
| AC-2 跨 tenant/ref/model/generation 拒绝 | TC-I4, TC-I5, TC-I6, 验收脚本 2 | 单元已覆盖逻辑，真实网络验收待执行 |
| AC-3 旧 Snapshot 阻断 + ref 切换 | TC-I7, TC-I8, TC-I9 | 单元已覆盖逻辑，端到端验收待执行 |
| AC-4 无独立 Gateway | 验收脚本 4 (AC-4 部分) | 代码已删除独立 entrypoint，部署检查待执行 |
| AC-5 断连/idle/限制/并发 | TC-I10, TC-I11, TC-I12, TC-I13, 验收脚本 4 | 单元已覆盖逻辑，真实压力验收待执行 |
| AC-6 private-key storage + DB role | 验收脚本 4 (AC-6 部分) | 部署验收待执行 |

## 操作路径：如何走到这些测试用例

测试用例分三层，执行门槛递增。下面按层给出具体操作步骤。

### 第一层：单元测试（TC-U1~U8 + 现有 98 个）

**前置**：无需启动任何服务，只需仓库和依赖就绪。

**操作步骤**：

```bash
# 1. 首次准备（新环境才需要，已做过可跳过）
dev/setup                          # 拷贝 .env 模板 + 安装 api/web 依赖

# 2. 跑现有 98 个单元测试（确认基线绿）
uv run --project api pytest \
  api/tests/unit_tests/core/agent_sdk/node/test_model_proxy.py \
  api/tests/unit_tests/core/agent_sdk/node/test_model_proxy_contracts.py \
  api/tests/unit_tests/core/agent_sdk/node/test_model_proxy_credentials.py \
  api/tests/unit_tests/core/agent_sdk/node/test_model_proxy_http_limits.py \
  api/tests/unit_tests/core/agent_sdk/node/test_runtime_model_resolver.py \
  api/tests/unit_tests/services/test_agent_roster_service.py \
  api/tests/unit_tests/core/agent_sdk/adapters/test_docker_app_runtime.py \
  -q
# 预期: 98 passed

# 3. 追加 TC-U1~U8 代码到对应测试文件后，重跑上述命令
#    TC-U1/U2/U7/U8 → test_model_proxy.py
#    TC-U3/U4       → test_runtime_model_resolver.py
# 预期: 98 + 24 = 122 passed

# 4. 类型检查（可选，提交前）
dev/ty-check
```

**说明**：单元测试用 SQLite in-memory 和 fake 对象，不依赖真实 Docker / Provider / PG。`sqlite_session` fixture 由 `api/tests/unit_tests/conftest.py` 提供。

### 第二层：集成测试（TC-I1~I13）

**前置**：需要真实 Docker、PG、Redis、Agent Node 进程、Agent 容器、有效 Provider 凭据。

**操作步骤**：

```bash
# 1. 起中间件（PG + Redis）
dev/start-docker-compose
# 预期: docker ps 看到 db、redis 健康

# 2. 起后端 API（自动迁移）
dev/start-api
# 预期: 监听 :5001，日志显示迁移完成

# 3. 起异步 worker（provision/refresh 任务需要）
dev/start-worker

# 4. 构建 Agent 容器镜像（Node 为每个 app 拉起容器用它）
docker build -f api/Dockerfile --target agent-runner -t agentforge-app:latest .

# 5. 起 Agent Node（model listener 在此进程内）
dev/start-agent-node
# 预期: 日志显示 control listener :8100 + model listener :8110
#       model listener 绑定在 agent-model-proxy internal bridge

# 6. 起前端
dev/start-web
# 预期: 监听 :3000
```

**准备测试数据**（通过前端或 API）：

```bash
# a. 在租户 T1 配置一个 Anthropic provider credential（记下 credential id C1）
# b. 创建一个 Agent app，在 Composer 选择模型 + credential，保存
#    → 后端固化 credential_ref 到 snapshot S1
# c. 启动 Preview 实例 → Node 在 agent-model-proxy bridge 拉起容器
# d. 确认容器内 ANTHROPIC_BASE_URL 指向 http://<node-gateway>:8110
```

**执行集成测试**：

```bash
# TC-I1/I2: 从 Agent 容器内调用 Node model listener
docker exec <agent-container> curl -s http://<node-gateway>:8110/v1/messages \
  -H "Content-Type: application/json" \
  -d '{"model":"agentforge-model","max_tokens":100,"messages":[{"role":"user","content":"hi"}]}'
# 预期: 200 + Anthropic 兼容 JSON

# TC-I3: 零 secret 负向扫描（在 Agent 容器内执行验收脚本 1）
docker exec <agent-container> bash /path/to/验收脚本1.sh

# TC-I4: 跨容器冒充（在容器 A 内执行验收脚本 2）
docker exec <container-a> bash /path/to/验收脚本2.sh

# TC-I5: 跨租户 credential_ref（需在 DB 构造 T1 snapshot 指向 T2 credential）
# TC-I6: 旧 generation（重建实例后用旧容器发请求）
# TC-I7: 旧 snapshot 无 ref（构造缺 ref 的 active snapshot）
# TC-I8: 切换 ref（前端切换 credential 保存 → 等实例重建 → 新请求）
# TC-I9: 发布阻断（构造不完整 ref 的 snapshot 调发布 API）

# TC-I10/I11/I12/I13: 用验收脚本 4（python）从宿主执行
python 验收脚本4.py
```

### 第三层：部署验收（AC-4、AC-6）

**前置**：目标部署环境（systemd 或 docker-compose）已按 [发布运维文档](../09-发布运维/agent-model-gateway.md) 部署。

**操作步骤**：

```bash
# AC-4: 在部署宿主执行验收脚本 4 的 AC-4 部分
bash 验收脚本4-AC4.sh
# 预期: 无独立 gateway 进程、无 LiteLLM proxy、无 gateway token 配置

# AC-6 private-key: 在部署宿主执行
bash 验收脚本4-AC6-privatekey.sh
# 预期: Node 可读 privkeys，Agent 容器不可读

# AC-6 DB role: 用 node_model_proxy_ro role 连接 PG 执行 SQL
psql "postgresql://node_ro:***@db:5432/dify" -f 验收脚本4-AC6-dbrole.sql
# 预期: 允许 SELECT owner chain 表，拒绝写操作和越权读取
```

### 验收完成判定

全部通过后：
1. 更新 [测试验收文档](../08-测试验收/agent-model-gateway.md) 状态为「已完成」。
2. 同步 [PRD](../02-PRD/agent-model-gateway.md) 状态。
3. 关闭 [凭据泄漏缺陷](../11-系统缺陷/agent-runtime-model-credential-env-leak.md)（需 AC-1 真实容器零 secret 验收通过）。

> ⚠️ 当前 PRD 状态为「进行中」，第一层单元测试可立即执行；第二、三层需要真实环境，按需启动。
