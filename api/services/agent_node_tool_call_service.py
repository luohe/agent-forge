"""Console-side execution of Node-relayed tool calls (agent-node-db-decouple Phase 3.2).

Phase 3.2 moves every DB read the Agent Node's ``internal/tool-call`` handler used
to perform — tenant re-derivation, ``ToolManager`` runtime resolution, login-forward
context attachment, and knowledge retrieval — behind a console endpoint. The Node
keeps only trusted in-memory state (the session actor recorded at message/run
entry) and forwards it with the call; this module is the receiving half. Logic is
ported verbatim from the retired node-side ``http_surface`` implementation so
endpoint tests lock the same behavior.

Actor trust: the ``actor`` tuple arrives over the CONTROL_TOKEN channel from the
Node's session-actor store; the callback body itself is never trusted for actor
identity (决策 7 / B2 归属不变).
"""

from __future__ import annotations

import json
import logging
from typing import Any

from core.app.entities.app_invoke_entities import InvokeFrom
from core.db.session_factory import session_factory
from core.tools.entities.agent_tool_entity import AgentToolEntity
from core.tools.entities.tool_entities import ToolInvokeMessage, ToolProviderType
from core.tools.tool_manager import ToolManager
from models import App
from services.entities.knowledge_retrieval_inner import (
    InnerKnowledgeRetrieveCaller,
    InnerKnowledgeRetrieveMetadataFilteringConfig,
    InnerKnowledgeRetrieveRequest,
    InnerKnowledgeRetrieveRetrievalConfig,
)
from services.knowledge_retrieval_inner_service import InnerKnowledgeRetrievalService
from services.workspace_import_instruction import workspace_download_instruction

logger = logging.getLogger(__name__)


class NodeToolCallError(Exception):
    """Failure with a stable wire code the Node relays back to the container."""

    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def resolve_tenant_id_from_app(session, app_id: str) -> str | None:
    """Re-derive the owning tenant from the trusted ``apps`` row (never trust payload)."""
    from sqlalchemy import select

    return session.scalar(select(App.tenant_id).where(App.id == app_id))


def execute_node_tool_call(
    *,
    app_id: str,
    provider_type: str,
    provider_id: str,
    tool_name: str,
    credential_ref_id: str | None,
    tool_parameters: dict[str, Any],
    sets: list[Any],
    session_id: str | None,
    conversation_key: str | None = None,
    actor: tuple[str, str] | None,
    instance_id: str | None,
    generation: int | None,
    runtime_role: str | None = None,
    tool_use_id: Any = None,
) -> dict[str, Any]:
    """Execute one Dify tool (or knowledge retrieval) for a Node-relayed call.

    Returns the SDK ``{"content": [...]}`` result dict (``is_error: True`` marks a
    swallowed tool-side failure). Raises :class:`NodeToolCallError` for wire-level
    rejections (unknown tenant/knowledge set/actor, bad provider type).
    """
    with session_factory.create_session() as session:
        tenant_id = resolve_tenant_id_from_app(session, app_id)
        if tenant_id is None:
            raise NodeToolCallError("stale_runtime_instance", 409)

        if provider_type == "DATASET_RETRIEVAL":
            try:
                return _execute_knowledge_retrieval(
                    session,
                    tenant_id=tenant_id,
                    app_id=app_id,
                    tool_parameters=tool_parameters,
                    sets=sets,
                    session_id=session_id,
                    actor=actor,
                )
            except NodeToolCallError:
                raise
            except Exception as exc:
                set_name = tool_parameters.get("set_name")
                logger.warning("knowledge retrieval failed (%s): %s", set_name, exc)
                return {
                    "content": [{"type": "text", "text": f"knowledge retrieval failed: {exc}"}],
                    "is_error": True,
                }

        try:
            agent_tool = AgentToolEntity(
                provider_type=ToolProviderType(provider_type),
                provider_id=provider_id,
                tool_name=tool_name,
                tool_parameters={},
                credential_id=credential_ref_id,
            )
        except ValueError:
            raise NodeToolCallError("invalid_provider_type", 400) from None

        tool = ToolManager.get_agent_tool_runtime(
            tenant_id=tenant_id,
            app_id=app_id,
            agent_tool=agent_tool,
            user_id=None,
            invoke_from=InvokeFrom.DEBUGGER,
        )
        attach_login_forward_context(
            body={
                "session_id": session_id,
                "instance_id": instance_id,
                "generation": generation,
            },
            tool=tool,
            session=session,
            tenant_id=tenant_id,
            provider_id=provider_id,
            tool_name=tool_name,
            actor=actor,
        )
        is_login_tool = getattr(tool, "_login_forward_ctx", None) is not None
        try:
            messages: list[Any] = []
            for message in tool.invoke(
                session=session,
                user_id="",
                tool_parameters=tool_parameters,
                conversation_id=conversation_key,
                app_id=app_id,
            ):
                messages.append(message)
        except Exception as exc:
            if is_login_tool:
                # 诊断用：真实异常只进服务端日志，不返回给模型/用户。
                logger.warning(
                    "login-forward tool failed tool=%s type=%s detail=%s",
                    tool_name,
                    type(exc).__name__,
                    exc,
                    exc_info=True,
                )
                return {
                    "content": [{"type": "text", "text": login_forward_error_text(tool_name, exc, tool=tool)}],
                    "is_error": True,
                }
            logger.warning("dify tool execution failed (%s/%s/%s): %s", provider_type, provider_id, tool_name, exc)
            return {
                "content": [{"type": "text", "text": f"tool execution failed: {exc}"}],
                "is_error": True,
            }
    instruction = workspace_download_instruction(
        messages,
        tool_use_id=tool_use_id,
        app_id=app_id,
        runtime_role=runtime_role,
        tenant_id=tenant_id,
        credential_ref_id=credential_ref_id,
    )
    if instruction is not None:
        return instruction
    return tool_result_text(messages)


def tool_result_text(messages: list[Any]) -> dict[str, Any]:
    """Map a consumed ``ToolInvokeMessage`` sequence to the SDK ``{"content":[...]}`` shape.

    Text/JSON become ``text`` content; blob, file and variable messages degrade to
    explicit markers so a non-text-rich tool still returns a usable artifact name.
    """
    content: list[dict[str, str]] = []
    for message in messages:
        if message.type == ToolInvokeMessage.MessageType.TEXT:
            content.append({"type": "text", "text": message.message.text})
        elif message.type == ToolInvokeMessage.MessageType.JSON:
            content.append(
                {"type": "text", "text": json.dumps(message.message.json_object, ensure_ascii=False, default=str)}
            )
        elif message.type == ToolInvokeMessage.MessageType.BLOB:
            content.append({"type": "text", "text": "blob marker (binary payload returned)"})
        elif message.type == ToolInvokeMessage.MessageType.BLOB_CHUNK:
            content.append({"type": "text", "text": f"blob chunk marker (id={message.message.id})"})
        elif message.type == ToolInvokeMessage.MessageType.FILE:
            content.append({"type": "text", "text": str(message.message)})
        elif message.type == ToolInvokeMessage.MessageType.VARIABLE:
            content.append(
                {"type": "text", "text": f"{message.message.variable_name}: {message.message.variable_value}"}
            )
    if not content:
        content.append({"type": "text", "text": "(tool returned no textual output)"})
    return {"content": content}


def _execute_knowledge_retrieval(
    session,
    *,
    tenant_id: str,
    app_id: str,
    tool_parameters: dict[str, Any],
    sets: list[Any],
    session_id: str | None,
    actor: tuple[str, str] | None,
) -> dict[str, Any]:
    """Execute a ``DATASET_RETRIEVAL`` tool call via ``InnerKnowledgeRetrievalService``.

    The ``caller`` identity is the session's real requesting actor (Account.id /
    EndUser.id, never the app owner), delivered by the Node from its session-actor
    store over the CONTROL_TOKEN channel — never read from the relayed payload.
    """
    set_name = tool_parameters.get("set_name")
    query = tool_parameters.get("query")

    knowledge_set = next((s for s in sets if isinstance(s, dict) and s.get("name") == set_name), None)
    invalid_set = not isinstance(set_name, str) or not set_name or knowledge_set is None
    invalid_query = not isinstance(query, str) or not query.strip()
    if invalid_set or invalid_query:
        logger.warning(
            "knowledge retrieval 400 unknown_knowledge_set: set_name=%r query=%r set_names=%s",
            set_name,
            query,
            [s.get("name") for s in sets if isinstance(s, dict)],
        )
        raise NodeToolCallError("unknown_knowledge_set", 400)

    dataset_ids = [str(dataset.get("id")) for dataset in knowledge_set.get("datasets", []) if isinstance(dataset, dict)]
    if not dataset_ids:
        logger.warning(
            "knowledge retrieval 400 empty_knowledge_set: set=%r datasets=%s",
            set_name,
            knowledge_set.get("datasets"),
        )
        raise NodeToolCallError("empty_knowledge_set", 400)

    if actor is None:
        logger.warning("knowledge retrieval 400 unknown_session_actor: session_id=%r app_id=%s", session_id, app_id)
        raise NodeToolCallError("unknown_session_actor", 400)
    actor_type, user_id = actor

    user_from = "account" if actor_type == "account" else "end-user"
    invoke_from = InvokeFrom.DEBUGGER if user_from == "account" else InvokeFrom.SERVICE_API

    retrieval_request = InnerKnowledgeRetrieveRequest(
        caller=InnerKnowledgeRetrieveCaller(
            tenant_id=tenant_id,
            user_id=user_id,
            app_id=app_id,
            user_from=user_from,
            invoke_from=invoke_from,
        ),
        dataset_ids=dataset_ids,
        query=query,
        retrieval=InnerKnowledgeRetrieveRetrievalConfig.model_validate(knowledge_set.get("retrieval") or {}),
        metadata_filtering=InnerKnowledgeRetrieveMetadataFilteringConfig.model_validate(
            knowledge_set.get("metadata_filtering") or {}
        ),
    )
    response = InnerKnowledgeRetrievalService().retrieve(retrieval_request, session=session)
    logger.info(
        "knowledge retrieval set=%s query=%r -> %d result(s)",
        set_name,
        query,
        len(response.results),
    )
    return knowledge_result_text(set_name, query, response.results)


def knowledge_result_text(set_name: str, query: str, results: list[Any]) -> dict[str, Any]:
    """Format workflow ``Source`` items into model-visible text (mirrors dify-main).

    Empty results yield the explicit "no results" marker; otherwise a numbered list
    of ``Title / Dataset / Document / Score / Content`` per item, truncated to a
    bounded content length so a large retrieval cannot overflow the observation.
    """
    if not results:
        return {"content": [{"type": "text", "text": "No relevant knowledge base results were found."}]}

    lines = [
        f"Knowledge retrieval results for set '{set_name}':",
        f"Query: {query}",
        "Results:",
    ]
    for index, source in enumerate(results, start=1):
        metadata = getattr(source, "metadata", None)
        dataset_name = getattr(metadata, "dataset_name", "") if metadata is not None else ""
        document_name = getattr(metadata, "document_name", "") if metadata is not None else ""
        score = getattr(metadata, "score", 0.0) if metadata is not None else 0.0
        title = getattr(source, "title", None) or document_name
        content = getattr(source, "content", None) or ""
        if len(content) > 2000:
            content = content[:2000] + "..."
        lines.append(f"{index}. Title: {title}")
        lines.append(f"   Dataset: {dataset_name}")
        lines.append(f"   Document: {document_name}")
        lines.append(f"   Score: {score:.4f}")
        lines.append(f"   Content: {content}")

    text = "\n".join(lines)
    if len(text) > 12000:
        text = text[:12000] + "..."
    return {"content": [{"type": "text", "text": text}]}


def login_forward_spec(session, tenant_id: str, provider_id: str) -> tuple[list[Any], dict] | None:
    """Read a Dify API tool provider's OpenAPI schema once, returning (declarations, root).

    Returns ``None`` when the provider is missing, unparseable, or carries no login
    declaration — the caller treats ``None`` as "not a login tool" (zero behavior
    change for normal tools). Parsing one schema yields both the declaration list
    and the root (for ``servers`` allowlist), avoiding a second DB read.
    """
    from sqlalchemy import select
    from yaml import safe_load

    from core.tools.utils.login_forward import parse_login_forward
    from models.tools import ApiToolProvider

    schema = session.scalar(
        select(ApiToolProvider.schema).where(
            ApiToolProvider.tenant_id == tenant_id,
            ApiToolProvider.id == provider_id,
        )
    )
    if not schema:
        return None
    try:
        root = safe_load(schema)
    except Exception:
        return None
    if not isinstance(root, dict):
        return None
    declarations = parse_login_forward(root)
    if not declarations:
        return None
    return declarations, root


def attach_login_forward_context(
    *,
    body: dict[str, Any],
    tool: Any,
    session,
    tenant_id: str,
    provider_id: str,
    tool_name: str,
    actor: tuple[str, str] | None,
) -> None:
    """Attach a ``LoginForwardContext`` to an ``ApiTool`` for a login-state tool call.

    Non-login tools return immediately with no mutation (未声明工具行为不变). For login
    tools this:

     1) reads the provider's OpenAPI schema once via :func:`login_forward_spec`;
     2) takes the calling actor from the ``actor`` parameter — recorded by the Node
        at message/run entry and relayed over the CONTROL_TOKEN channel, never from
        the untrusted callback body;
     3) reads the run-binding key for this (tenant, session) to recover the userToken;
     4) builds the context and attaches it as ``tool._login_forward_ctx``.

    When the actor cannot be verified, or ``session_id`` is missing/empty, the
    context is left unattached and no tool mutation happens — the tool body then
    cannot decrypt/forward, which the outbound guard reports as
    ``unknown_session_actor`` / ``login_forward_denied`` at request time.
    """
    from core.tools.custom_tool.tool import ApiTool
    from core.tools.utils.login_forward import LoginForwardContext, build_allowlist
    from core.tools.utils.login_forward_store import (
        read_run_binding,
        refresh_login_states,
        refresh_run_binding,
    )

    if not isinstance(tool, ApiTool):
        return

    spec = login_forward_spec(session, tenant_id, provider_id)
    if spec is None:
        return
    declarations, root = spec

    session_id = body.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        return

    if actor is None:
        return
    actor_type, user_id = actor

    binding = read_run_binding(tenant_id, session_id)
    if not binding or not binding.get("user_token"):
        return

    logger.info(
        "login-forward attach ok tenant_id=%s session_id=%s tool=%s token_first4=%s",
        tenant_id,
        session_id,
        tool_name,
        str(binding["user_token"])[:4],
    )
    refresh_run_binding(tenant_id, session_id)

    # 拼接交换完整地址（仅 x-login-exchange 声明时）：``servers[0].url + decl.path``。
    # 交换地址独立 SSRF 检查（B3），不进业务允许名单。
    exchange_url = ""
    exchange_method = "post"
    exchange_decl = next((d for d in declarations if getattr(d, "source", None) == "x-login-exchange"), None)
    exchange_path = getattr(exchange_decl, "path", "") if exchange_decl is not None else ""
    if exchange_path:
        servers = root.get("servers") or []
        base = ""
        if servers and isinstance(servers[0], dict):
            base = str(servers[0].get("url", "") or "")
        exchange_url = base.rstrip("/") + "/" + exchange_path.lstrip("/") if base else ""
        exchange_method = getattr(exchange_decl, "method", "post") or "post"

    runner_instance_id = body.get("instance_id")
    runner_generation = body.get("generation")
    forward_decl = next((d for d in declarations if d.source == "x-login-forward"), None)

    # 决策 7 最小加法: run_binding.value.source == "trigger_login_binding" 时把
    # ``LoginForwardContext.user_id`` 改为 ``trigger:{trigger_id}`` — Redis key 与 AAD
    # 都随之切换到触发器命名空间。service-api M3 (TRD service-api §7) 追加
    # ``service_api_login_binding`` 分支 → ``service_api:{app_id}:{session_id}``
    # (两段都取自 value, 不回查请求)。默认路径 (web 用户 run_binding 无 source) 完全不变。
    # 防御性兜底: source 检测失败 (无 source / 关键字段缺失 / source 是其他字符串)
    # → 仍走带 actor user_id 的既有路径, 行为与改造前一致。
    effective_user_id = user_id
    offline_namespace = False
    source = binding.get("source")
    if source == "trigger_login_binding":
        trigger_id_value = binding.get("trigger_id")
        if isinstance(trigger_id_value, str) and trigger_id_value:
            effective_user_id = f"trigger:{trigger_id_value}"
            offline_namespace = True
        else:
            logger.warning(
                "login-forward trigger binding missing trigger_id tenant_id=%s session_id=%s; fallback to actor user",
                tenant_id,
                session_id,
            )
    elif source == "service_api_login_binding":
        app_id_value = binding.get("app_id")
        session_id_value = binding.get("session_id")
        if isinstance(app_id_value, str) and app_id_value and isinstance(session_id_value, str) and session_id_value:
            effective_user_id = f"service_api:{app_id_value}:{session_id_value}"
            offline_namespace = True
        else:
            logger.warning(
                "login-forward service_api binding missing app_id/session_id tenant_id=%s session_id=%s; "
                "fallback to actor user",
                tenant_id,
                session_id,
            )

    # M3: 续 run_binding 时同步续脱机命名空间下全部 login_state 键 (trigger / service_api
    # 源才续; web 用户路径行为不变)。
    if offline_namespace:
        refresh_login_states(tenant_id, effective_user_id)

    tool._login_forward_ctx = LoginForwardContext(
        tenant_id=tenant_id,
        user_id=effective_user_id,
        actor_type=actor_type,
        session_id=session_id,
        user_token=binding["user_token"],
        forward_declaration=forward_decl,
        exchange_declaration=exchange_decl,
        allowlist=build_allowlist(root),
        tool_key=f"{provider_id}\x00{tool_name}",
        exchange_url=exchange_url,
        exchange_method=exchange_method,
        # B2 归属已由 Node 入站 middleware 核对；这里只是回填审计痕迹。
        runner_instance_id=runner_instance_id if isinstance(runner_instance_id, str) else "",
        runner_generation=runner_generation if isinstance(runner_generation, int) else 0,
    )


def delete_login_run_binding(tenant_id: str, *, session_id: str | None, actor: tuple[str, str] | None) -> None:
    """Release a run-binding key after a login tool call has settled (D3).

    Ownership binding is re-checked: the session id is only trusted when a known
    actor confirms it, and only its own (tenant, session) key is deleted.
    Deletion is best-effort — a crash leaves the key to the write-side TTL.
    """
    from core.tools.utils.login_forward_store import delete_run_binding

    if not isinstance(session_id, str) or not session_id:
        return
    if actor is None:
        return
    try:
        delete_run_binding(tenant_id, session_id)
    except Exception:
        logger.warning("login-state run-binding delete failed for session %s", session_id, exc_info=True)


def login_forward_error_text(tool_name: str, exc: Exception, *, tool: Any = None) -> str:
    """Map a login-state tool failure to the PRD §8 user-facing wording.

    Never returns the raw exception text or a stack trace; sensitive values
    (userToken / Nonce / 平台盐) are never interpolated.

    ``tool`` 用于区分纯同域直传（``x-login-forward``，无交换）与走交换的工具：
    前者重试失败时**不存在**"重新交换"这一步，文案不能提交换。

    **因果归因**：出站层在交换失败后再撞上「跳转到名单外 / 401 / 传输失败」时，会把
    交换失败的异常挂到 ``__cause__``。此时用户真正的问题是**登录凭证换不出来**
    （ticket 失效 / 用户已登出），而不是"目标地址不在允许名单"或"目标站超时"——
    文案必须按根因给，否则用户会被引导去排查错误的方向。
    """
    from core.tools.errors import ToolSSRFError

    if isinstance(exc, ToolSSRFError):
        return f"工具 {tool_name} 的目标地址未通过 SSRF 安全检查，已拒绝访问"

    # 先看交换失败这一根因：它比表层的跳转/超时更接近用户能行动的信息。
    if _caused_by_exchange_failure(exc):
        return f"工具 {tool_name} 的登录凭证已失效，请从登录入口重新进入本站后再试"

    ctx = getattr(tool, "_login_forward_ctx", None) if tool is not None else None
    uses_exchange = bool(getattr(ctx, "exchange_url", "")) if ctx is not None else True

    message = str(exc)
    lowered = message.lower()
    if "allowlist" in lowered or "允许名单" in message or "不在允许名单" in message:
        return f"工具 {tool_name} 的目标地址不在允许名单内，已拒绝访问"
    if "重试" in message or "retries" in lowered or "retry" in lowered or "timed out" in lowered:
        if uses_exchange:
            return f"工具 {tool_name} 在重新交换登录态后仍然失败，请稍后再试"
        return f"工具 {tool_name} 请求目标站点超时，请稍后再试"
    return f"工具 {tool_name} 没有可用登录态，请从登录入口重新进入本站后再试"


def _caused_by_exchange_failure(exc: BaseException) -> bool:
    """沿 ``__cause__`` 链判断本次失败是否源于登录态交换失败。

    ``ToolSSRFError`` 与 ``ToolInvokeError`` 是平行的 ``ValueError`` 子类（无继承关系），
    交换阶段的两种失败都要认：Squid 拒绝（SSRF）与状态码/无 capture（Invoke）。
    两类的消息都带 ``exchange`` 字样，按消息判断即可覆盖。
    """
    from core.tools.errors import ToolInvokeError, ToolSSRFError

    cause = exc.__cause__
    seen = 0
    while cause is not None and seen < 5:
        if isinstance(cause, (ToolInvokeError, ToolSSRFError)):
            message = str(cause).lower()
            if "exchange" in message or "登录态交换" in str(cause):
                return True
        cause = cause.__cause__
        seen += 1
    return False
