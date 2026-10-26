"""ConversationKeyResolver unit tests.

Covers the four-level priority (plugin > webhook extractor > trigger mode > none),
the namespaces (`provider::trigger_id::key` / `webhook:tid:extracted` / `trigger:tid`),
and the restricted jsonpath-chain extractor with empty-value skipping and fallback.
"""

from __future__ import annotations

import pytest

from services.conversation_key_resolver import ConversationKeyResolver


@pytest.fixture
def resolver() -> ConversationKeyResolver:
    return ConversationKeyResolver()


class TestPluginAuthority:
    def test_plugin_key_namespaced_with_provider_trigger(self, resolver):
        key = resolver.resolve(
            trigger_id="tid-1",
            trigger_type="plugin",
            provider_name="jdme",
            plugin_conversation_key="group:123",
        )
        assert key == "jdme::tid-1::group:123"

    def test_plugin_key_with_unknown_provider_falls_back_to_placeholder(self, resolver):
        key = resolver.resolve(
            trigger_id="tid-1",
            trigger_type="plugin",
            provider_name=None,
            plugin_conversation_key="k",
        )
        assert key == "unknown::tid-1::k"

    def test_plugin_continue_hint_false_returns_none(self, resolver):
        key = resolver.resolve(
            trigger_id="tid-1",
            trigger_type="plugin",
            provider_name="jdme",
            plugin_conversation_key="group:123",
            plugin_continue_hint=False,
        )
        assert key is None

    def test_plugin_key_beats_trigger_mode(self, resolver):
        """plugin 优先级高于 conversation_key_mode。"""
        key = resolver.resolve(
            trigger_id="tid-1",
            trigger_type="plugin",
            provider_name="jdme",
            conversation_key_mode="trigger",
            plugin_conversation_key="group:123",
        )
        assert key == "jdme::tid-1::group:123"

    def test_plugin_with_no_key_falls_through_to_trigger_mode(self, resolver):
        """老插件不返回 conversation.key 时,trigger 主线模式兜底。"""
        key = resolver.resolve(
            trigger_id="tid-1",
            trigger_type="plugin",
            provider_name="jdme",
            conversation_key_mode="trigger",
            plugin_conversation_key=None,
        )
        assert key == "trigger:tid-1"


class TestWebhookExtractor:
    def test_body_path_extract_with_namespace(self, resolver):
        key = resolver.resolve(
            trigger_id="tid-w",
            trigger_type="webhook",
            conversation_key_mode="extract",
            conversation_key_extractor={
                "sources": [{"type": "body", "path": "data.issue.id"}],
            },
            webhook_body={"data": {"issue": {"id": "PROJ-123"}}},
        )
        assert key == "webhook:tid-w:PROJ-123"

    def test_query_name_extract(self, resolver):
        key = resolver.resolve(
            trigger_id="tid-w",
            trigger_type="webhook",
            conversation_key_mode="extract",
            conversation_key_extractor={
                "sources": [{"type": "query", "name": "ticket_id"}],
            },
            webhook_query={"ticket_id": "T-9"},
        )
        assert key == "webhook:tid-w:T-9"

    def test_header_case_insensitive_extract(self, resolver):
        key = resolver.resolve(
            trigger_id="tid-w",
            trigger_type="webhook",
            conversation_key_mode="extract",
            conversation_key_extractor={
                "sources": [{"type": "header", "name": "X-Conv-Id"}],
            },
            webhook_headers={"x-conv-id": "h-42"},
        )
        assert key == "webhook:tid-w:h-42"

    def test_first_non_empty_source_wins(self, resolver):
        key = resolver.resolve(
            trigger_id="tid-w",
            trigger_type="webhook",
            conversation_key_mode="extract",
            conversation_key_extractor={
                "sources": [
                    {"type": "body", "path": "missing.path"},
                    {"type": "query", "name": "ticket_id"},
                ],
            },
            webhook_body={"other": 1},
            webhook_query={"ticket_id": "T-9"},
        )
        assert key == "webhook:tid-w:T-9"

    def test_empty_string_value_skipped(self, resolver):
        key = resolver.resolve(
            trigger_id="tid-w",
            trigger_type="webhook",
            conversation_key_mode="extract",
            conversation_key_extractor={
                "sources": [
                    {"type": "query", "name": "empty"},
                    {"type": "query", "name": "ticket_id"},
                ],
            },
            webhook_query={"empty": "", "ticket_id": "T-9"},
        )
        assert key == "webhook:tid-w:T-9"

    def test_boolean_value_rejected(self, resolver):
        """bool 不能成为 conversation key(容易产生 'True'/'False' 撞车)。"""
        key = resolver.resolve(
            trigger_id="tid-w",
            trigger_type="webhook",
            conversation_key_mode="extract",
            conversation_key_extractor={
                "sources": [{"type": "query", "name": "flag"}],
                "fallback": "new_session",
            },
            webhook_query={"flag": True},
        )
        assert key is None

    def test_all_miss_fallback_trigger(self, resolver):
        key = resolver.resolve(
            trigger_id="tid-w",
            trigger_type="webhook",
            conversation_key_mode="extract",
            conversation_key_extractor={
                "sources": [{"type": "body", "path": "no.such.path"}],
                "fallback": "trigger",
            },
            webhook_body={"x": 1},
        )
        assert key == "trigger:tid-w"

    def test_all_miss_fallback_new_session_returns_none(self, resolver):
        key = resolver.resolve(
            trigger_id="tid-w",
            trigger_type="webhook",
            conversation_key_mode="extract",
            conversation_key_extractor={
                "sources": [{"type": "body", "path": "no.such.path"}],
                "fallback": "new_session",
            },
            webhook_body={"x": 1},
        )
        assert key is None

    def test_all_miss_no_fallback_returns_none(self, resolver):
        key = resolver.resolve(
            trigger_id="tid-w",
            trigger_type="webhook",
            conversation_key_mode="extract",
            conversation_key_extractor={
                "sources": [{"type": "body", "path": "no.such.path"}],
            },
            webhook_body={"x": 1},
        )
        assert key is None

    def test_object_value_treated_as_miss(self, resolver):
        """dict/list 不能作为 conversation key。"""
        key = resolver.resolve(
            trigger_id="tid-w",
            trigger_type="webhook",
            conversation_key_mode="extract",
            conversation_key_extractor={
                "sources": [{"type": "body", "path": "data.issue"}],
            },
            webhook_body={"data": {"issue": {"id": "PROJ-123"}}},
        )
        assert key is None

    def test_int_value_stringified(self, resolver):
        key = resolver.resolve(
            trigger_id="tid-w",
            trigger_type="webhook",
            conversation_key_mode="extract",
            conversation_key_extractor={
                "sources": [{"type": "body", "path": "id"}],
            },
            webhook_body={"id": 42},
        )
        assert key == "webhook:tid-w:42"

    def test_template_formats_multiple_sources(self, resolver):
        key = resolver.resolve(
            trigger_id="tid-w",
            trigger_type="webhook",
            conversation_key_mode="extract",
            conversation_key_extractor={
                "sources": [
                    {"type": "body", "path": "tenant"},
                    {"type": "query", "name": "ticket_id"},
                ],
                "template": "{1}:{2}",
            },
            webhook_body={"tenant": "acme"},
            webhook_query={"ticket_id": "T-9"},
        )
        assert key == "webhook:tid-w:acme:T-9"

    def test_non_webhook_trigger_ignores_extractor(self, resolver):
        """schedule 不带 webhook payload,extractor 不生效。"""
        key = resolver.resolve(
            trigger_id="tid-s",
            trigger_type="schedule",
            conversation_key_mode="extract",
            conversation_key_extractor={
                "sources": [{"type": "body", "path": "data.id"}],
            },
            webhook_body={"data": {"id": "X"}},
        )
        # schedule 走 trigger mode fallback
        assert key is None or key == "trigger:tid-s"


class TestTriggerMainMode:
    def test_trigger_mode_returns_namespaced_key(self, resolver):
        key = resolver.resolve(
            trigger_id="tid-1",
            trigger_type="schedule",
            conversation_key_mode="trigger",
        )
        assert key == "trigger:tid-1"

    def test_no_mode_returns_none(self, resolver):
        key = resolver.resolve(
            trigger_id="tid-1",
            trigger_type="schedule",
            conversation_key_mode=None,
        )
        assert key is None

    def test_unknown_mode_returns_none(self, resolver):
        key = resolver.resolve(
            trigger_id="tid-1",
            trigger_type="schedule",
            conversation_key_mode="bogus",
        )
        assert key is None


class TestJsonPathLookup:
    """受限 jsonpath:仅 "a.b.c" 点号嵌套;数组下标/通配符均不支持。"""

    def test_nested_dict(self, resolver):
        value = resolver._json_path_lookup({"a": {"b": {"c": "deep"}}}, "a.b.c")
        assert value == "deep"

    def test_missing_intermediate_returns_none(self, resolver):
        value = resolver._json_path_lookup({"a": 1}, "a.b.c")
        assert value is None

    def test_non_mapping_intermediate_returns_none(self, resolver):
        value = resolver._json_path_lookup({"a": [1, 2, 3]}, "a.b")
        assert value is None

    def test_empty_path_returns_none(self, resolver):
        assert resolver._json_path_lookup({"a": 1}, None) is None
        assert resolver._json_path_lookup({"a": 1}, "") is None

    def test_empty_data_returns_none(self, resolver):
        assert resolver._json_path_lookup(None, "a") is None
        assert resolver._json_path_lookup({}, "a") is None
