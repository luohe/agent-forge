"""ConversationKeyResolver: 把一次触发解析为 conversation_key。

按优先级:

1. **Plugin 自治**(最高优先级):插件在 ``TriggerInvokeEventResponse.conversation.key``
   返回平台不认识语义的命名空间 key;平台仅做透传和 provider 前缀 namespacing 防污染。
2. **Webhook extractor**:webhook trigger 时,配置者在 AppTrigger 上写
   ``conversation_key_extractor``(jsonpath chain + fallback),平台执行抽取。
3. **Trigger 主线模式**:用户在 UI 选 ``conversation_key_mode="trigger"``,
   conversation_key 固定为 trigger_id 本身。
4. **None**(兜底):conversation_key=None,每次新建。

详见 docs/action/需求开发/10-决策记录/trigger-session-continuity-decisions.md 决策 3。
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from typing import Any, Literal

logger = logging.getLogger(__name__)

# Webhook extractor 允许的 source types(决策 10:仅 jsonpath,不允许任意代码)
_VALID_SOURCE_TYPES = {"body", "header", "query"}
# fallback 行为
_VALID_FALLBACKS = {"none", "trigger", "new_session"}


class ConversationKeyResolver:
    """Resolve conversation_key from a trigger firing context.

    Thread-safe and stateless; safe to use as a module-level singleton.
    """

    def resolve(
        self,
        *,
        trigger_id: str,
        trigger_type: Literal["schedule", "webhook", "plugin"],
        provider_name: str | None = None,
        conversation_key_mode: str | None = None,
        conversation_key_extractor: Mapping[str, Any] | None = None,
        plugin_conversation_key: str | None = None,
        plugin_continue_hint: bool = True,
        webhook_body: Mapping[str, Any] | None = None,
        webhook_query: Mapping[str, Any] | None = None,
        webhook_headers: Mapping[str, Any] | None = None,
    ) -> str | None:
        """Resolve conversation_key for this firing. Returns None to mean "new session each time"."""
        # 1) Plugin 自治(优先级最高)
        if trigger_type == "plugin" and plugin_conversation_key:
            if not plugin_continue_hint:
                # 插件显式说"不要续跑";仍然返回 None 让平台走兜底,但调用方应在 Log 写 skipped_by_user
                return None
            provider_prefix = provider_name or "unknown"
            # 三段命名空间:provider 防跨插件污染 + trigger_id 防同插件不同 trigger 冲突
            return f"{provider_prefix}::{trigger_id}::{plugin_conversation_key}"

        # 2) Webhook extractor(只有 trigger_type=webhook 且 mode=extract 才走)
        if trigger_type == "webhook" and conversation_key_mode == "extract":
            extracted = self._run_extractor(
                spec=conversation_key_extractor,
                body=webhook_body,
                query=webhook_query,
                headers=webhook_headers,
            )
            if extracted is not None:
                # 加 trigger 前缀,防止与其他 trigger  polluting
                return f"webhook:{trigger_id}:{extracted}"
            # 全部落空,按 fallback
            fb = (conversation_key_extractor or {}).get("fallback", "none")
            if fb == "trigger":
                return f"trigger:{trigger_id}"
            # fb in ("none", "new_session") → 兜底 None
            return None

        # 3) Trigger 主线模式
        if conversation_key_mode == "trigger":
            return f"trigger:{trigger_id}"

        # 4) 兜底 None → 每次新建
        return None

    def _run_extractor(
        self,
        *,
        spec: Mapping[str, Any] | None,
        body: Mapping[str, Any] | None,
        query: Mapping[str, Any] | None,
        headers: Mapping[str, Any] | None,
    ) -> str | None:
        """按 spec.sources 顺序尝试 jsonpath 抽取。

        - 仅允许受限 DSL,不允许任意代码;
        - 第一个非空 string/int 值取胜;
        - object / array / None / "" 视为落空,继续下一个 source;
        - 全部落空返回 None。
        """
        if not spec:
            return None
        sources = spec.get("sources") or []
        template = spec.get("template")

        extracted_values: dict[int, str] = {}
        for idx, source in enumerate(sources):
            if not isinstance(source, Mapping):
                continue
            src_type = source.get("type")
            if src_type not in _VALID_SOURCE_TYPES:
                logger.warning("webhook extractor: unsupported source type %r, skipping", src_type)
                continue

            if src_type == "body":
                value = self._json_path_lookup(body, source.get("path"))
            elif src_type == "query":
                value = self._json_path_lookup(query, source.get("name") or source.get("path"))
            else:  # header
                # headers 大小写不敏感
                value = None
                name = (source.get("name") or "").lower()
                if headers and name:
                    for k, v in headers.items():
                        if k.lower() == name:
                            value = v
                            break

            if value is None or value == "":
                continue
            if isinstance(value, bool):
                # 避免 True/False 这种容易产生 bug 的值
                continue
            if isinstance(value, (str, int, float)):
                extracted_values[idx + 1] = str(value)  # 1-based for template
                if not template:
                    # 无需模板,直接取胜
                    return extracted_values[idx + 1]

        # 如果有 template,把所有 source 的值都收集完。
        # template 用 1-based 位置标记 "{1}", "{2}", ... 对应 sources 声明顺序;
        # 不走 str.format / format_map(不接受数字 key),只做受限字符串替换:
        # "{N}" -> str(extracted_values[N]);"{N.xxx}" 等复杂表达式不支持。
        if template and extracted_values:
            rendered = template
            for k, v in extracted_values.items():
                rendered = rendered.replace("{" + str(k) + "}", v)
            # 替换后还有未配对的大括号,视为模板非法
            if re.search(r"\{[^{}]*\}", rendered):
                logger.warning("webhook extractor template %r has unresolved markers", template)
                return None
            return rendered or None

        return None

    @staticmethod
    def _json_path_lookup(data: Mapping[str, Any] | None, path: str | None) -> Any:
        """受限 jsonpath:仅支持 "a.b.c" 形式的嵌套 dict 访问。"""
        if not data or not path:
            return None
        parts = path.split(".")
        node: Any = data
        for part in parts:
            if not isinstance(node, Mapping):
                return None
            node = node.get(part)
            if node is None:
                return None
        return node


# 模块级单例
resolver = ConversationKeyResolver()
