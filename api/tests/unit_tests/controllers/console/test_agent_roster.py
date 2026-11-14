from datetime import datetime
from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask
from pydantic import ValidationError
from werkzeug.exceptions import NotFound

from controllers.common.errors import InvalidArgumentError
from controllers.console import console_ns
from controllers.console.agent.error import (
    AgentConfigNotReadyHTTPError,
    AgentNameConflictHTTPError,
    AgentNodeRequiredHTTPError,
    ModelCredentialUnavailableHTTPError,
    UnsupportedRuntimeConfigHTTPError,
)
from controllers.console.agent.roster import (
    AgentUpdatePayload,
    ComposerSavePayload,
    RosterAgentComposerApi,
    RosterAgentDetailApi,
    RosterAgentListApi,
    RosterAgentPublishApi,
)
from models.agent import Agent, AgentIconType, AgentScope, AgentSource, AgentStatus
from models.model import App
from services.agent_roster_service import (
    AgentConfigNotReadyError,
    AgentNameConflictError,
    ModelCredentialUnavailableError,
    RosterAgentNotFoundError,
    UnsupportedRuntimeConfigError,
)


def _urls_for(resource: type) -> set[str]:
    return {url for route in console_ns.resources if route.resource is resource for url in route.urls}


def _make_roster_agent() -> Agent:
    """Build an in-memory roster Agent with every column the response reads.

    Python-side ORM defaults are not applied until flush, so bool/timestamp
    columns are set explicitly to exercise the real serialization path.
    """
    return Agent(
        id="00000000-0000-0000-0000-000000000001",
        tenant_id="tenant-a",
        name="Research Bot",
        description="Finds things",
        role="analyst",
        icon_type=AgentIconType.EMOJI,
        icon="🤖",
        icon_background="#fff",
        scope=AgentScope.ROSTER,
        source=AgentSource.AGENT_APP,
        status=AgentStatus.ACTIVE,
        app_id="00000000-0000-0000-0000-0000000000aa",
        active_config_has_model=True,
        active_config_is_published=False,
        created_by="acc-1",
        updated_by="acc-1",
        created_at=datetime(2026, 8, 15, 12, 0, 0),
        updated_at=datetime(2026, 8, 15, 12, 30, 0),
    )


def test_roster_routes_are_registered_under_agent_id() -> None:
    assert _urls_for(RosterAgentListApi) == {"/agent"}
    assert _urls_for(RosterAgentDetailApi) == {"/agent/<uuid:agent_id>"}
    assert _urls_for(RosterAgentComposerApi) == {"/agent/<uuid:agent_id>/composer"}
    assert _urls_for(RosterAgentPublishApi) == {"/agent/<uuid:agent_id>/publish"}


def test_post_agent_creates_agent_app_and_returns_roster_agent(
    app: Flask,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created_app = SimpleNamespace(
        id="00000000-0000-0000-0000-0000000000aa",
        max_active_requests=None,
        api_base_url="http://localhost:5001/v1",
    )
    created_agent = _make_roster_agent()
    create_app = Mock(return_value=created_app)
    get_agent_by_app_id = Mock(return_value=created_agent)
    batch_get_permissions = Mock(return_value={created_app.id: ["read"]})
    replace_whitelist = Mock()
    initialize_rbac = Mock()

    monkeypatch.setattr("controllers.console.agent.roster.AppService.create_app", create_app)
    monkeypatch.setattr("controllers.console.agent.roster.get_roster_agent_by_app_id", get_agent_by_app_id)
    monkeypatch.setattr(
        "controllers.console.agent.roster.enterprise_rbac_service.RBACService.AppPermissions.batch_get",
        batch_get_permissions,
    )
    monkeypatch.setattr(
        "controllers.console.agent.roster.enterprise_rbac_service.RBACService.AppAccess.replace_whitelist",
        replace_whitelist,
    )
    monkeypatch.setattr("controllers.console.agent.roster.dify_config.RBAC_ENABLED", True)
    monkeypatch.setattr(
        "controllers.console.agent.roster.initialize_created_app_rbac_access_task.delay",
        initialize_rbac,
    )
    api = RosterAgentListApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")
    payload = {
        "name": " Research Agent ",
        "description": "Finds things",
        "role": "analyst",
        "icon_type": "emoji",
        "icon": "🤖",
        "icon_background": "#fff",
        "node_id": "node-a",
    }

    with app.test_request_context("/agent", method="POST", json=payload):
        body, status = unwrap(api.post)(api, current_user=current_user)

    assert status == 201
    assert body["id"] == created_agent.id
    assert body["app_id"] == created_app.id
    assert body["bound_agent_id"] == created_agent.id
    assert body["mode"] == "agent"
    assert body["role"] == "analyst"
    assert body["permission_keys"] == ["read"]
    assert create_app.call_args.args[0] == "tenant-a"
    params = create_app.call_args.args[1]
    assert params.mode == "agent"
    assert params.name == " Research Agent "
    assert params.agent_role == "analyst"
    assert params.node_id == "node-a"
    assert get_agent_by_app_id.call_args.kwargs["tenant_id"] == "tenant-a"
    assert get_agent_by_app_id.call_args.kwargs["app_id"] == created_app.id
    replace_whitelist.assert_called_once()
    initialize_rbac.assert_called_once_with("tenant-a", "acc-1", app_id=created_app.id)


def test_post_agent_without_node_id_returns_400(
    app: Flask,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_app = Mock()
    monkeypatch.setattr("controllers.console.agent.roster.AppService.create_app", create_app)
    api = RosterAgentListApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context("/agent", method="POST", json={"name": "No Node"}):
        with pytest.raises(AgentNodeRequiredHTTPError) as exc:
            unwrap(api.post)(api, current_user=current_user)

    assert exc.value.error_code == "agent_node_required"
    create_app.assert_not_called()


def test_get_agent_list_serializes_real_agent(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    # Drive a real Agent ORM object through dump_response so the 18-field
    # RosterAgentResponse mapping, enum coercion, and timestamp normalization
    # are actually exercised (a field-name typo would 500 here, not pass).
    agent = _make_roster_agent()
    monkeypatch.setattr(
        "controllers.console.agent.roster.list_roster_agents",
        Mock(return_value=([agent], False)),
    )
    api = RosterAgentListApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context("/agent?page=1&limit=30"):
        body, status = unwrap(api.get)(api, current_user=current_user)

    assert status == 200
    assert body["has_more"] is False
    assert len(body["data"]) == 1
    row = body["data"][0]
    assert row["id"] == "00000000-0000-0000-0000-000000000001"
    assert row["name"] == "Research Bot"
    assert row["scope"] == "roster"
    assert row["source"] == "agent_app"
    assert row["status"] == "active"
    assert row["icon_type"] == "emoji"
    assert row["active_config_has_model"] is True
    assert isinstance(row["created_at"], int)
    assert isinstance(row["updated_at"], int)


def test_get_agent_list_scopes_to_server_side_tenant(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    list_agents = Mock(return_value=([], False))
    monkeypatch.setattr("controllers.console.agent.roster.list_roster_agents", list_agents)
    api = RosterAgentListApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    # A hostile client tries to pass a foreign tenant/app id; it must be ignored.
    with app.test_request_context("/agent?tenant_id=tenant-b&app_id=evil"):
        unwrap(api.get)(api, current_user=current_user)

    assert list_agents.call_args.kwargs["tenant_id"] == "tenant-a"
    assert list_agents.call_args.kwargs["account_id"] == "acc-1"
    assert list_agents.call_args.kwargs["sort_by"] == "last_modified"


def test_get_agent_list_rejects_unknown_sort_by(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    list_agents = Mock(return_value=([], False))
    monkeypatch.setattr("controllers.console.agent.roster.list_roster_agents", list_agents)
    api = RosterAgentListApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context("/agent?sort_by=nope"):
        with pytest.raises(InvalidArgumentError) as exc_info:
            unwrap(api.get)(api, current_user=current_user)

    assert exc_info.value.error_code == "invalid_param"
    assert exc_info.value.code == 400
    list_agents.assert_not_called()


def test_get_agent_detail_cross_tenant_is_not_found(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.roster.get_roster_agent",
        Mock(return_value=None),
    )
    api = RosterAgentDetailApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-b")

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001"):
        with pytest.raises(NotFound):
            unwrap(api.get)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")


def test_get_agent_detail_serializes_real_agent(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = _make_roster_agent()
    monkeypatch.setattr(
        "controllers.console.agent.roster.get_roster_agent",
        Mock(return_value=agent),
    )
    api = RosterAgentDetailApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001"):
        body, status = unwrap(api.get)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")

    assert status == 200
    assert body["id"] == "00000000-0000-0000-0000-000000000001"
    assert body["name"] == "Research Bot"
    assert body["scope"] == "roster"
    assert body["source"] == "agent_app"
    assert body["status"] == "active"
    assert body["app_id"] == "00000000-0000-0000-0000-0000000000aa"
    assert isinstance(body["created_at"], int)
    assert isinstance(body["updated_at"], int)


def test_agent_detail_payload_uses_backing_app_api_access() -> None:
    from controllers.console.agent.roster import _agent_detail_payload

    agent = _make_roster_agent()
    backing_app = SimpleNamespace(
        api_base_url="https://service.example.test/v1",
        enable_api=False,
        maintainer="acc-1",
        site_with_session=Mock(return_value=None),
    )
    session = Mock()

    def _get(model, _key):
        # Only the App lookup resolves; the node-binding lookup has no row.
        if model is App:
            return backing_app
        return None

    session.get.side_effect = _get

    payload = _agent_detail_payload(agent, session=session)

    assert payload["enable_api"] is False
    assert payload["api_base_url"] == "https://service.example.test/v1"
    session.get.assert_any_call(App, agent.app_id)


def test_agent_detail_payload_marks_ever_published_agents() -> None:
    # has_published_config maps from last_published_at only — snapshot presence
    # alone does not count (agent creation seeds an initial snapshot row).
    from controllers.console.agent.roster import _agent_detail_payload

    for last_published_at, expected in ((None, False), (datetime(2026, 11, 8), True)):
        agent = _make_roster_agent()
        agent.last_published_at = last_published_at
        session = Mock()
        session.get.return_value = None

        assert _agent_detail_payload(agent, session=session)["has_published_config"] is expected


def test_agent_site_payload_serializes_backing_site() -> None:
    # The detail-page WebApp share card reads agent.site to build the
    # /agent/{code} link; access_token aliases Site.code for that surface.
    from controllers.console.agent.roster import _agent_site_payload

    site = SimpleNamespace(
        code="share-code-xyz",
        title="Research Bot",
        icon_type="emoji",
        icon="🤖",
        icon_background="#fff",
        description="Finds things",
        default_language="en-US",
        chat_color_theme=None,
        chat_color_theme_inverted=False,
        customize_domain=None,
        copyright=None,
        privacy_policy=None,
        input_placeholder=None,
        custom_disclaimer=None,
        customize_token_strategy="",
        prompt_public=False,
        app_base_url="https://apps.example.com",
        show_workflow_steps=False,
        use_icon_as_answer_icon=False,
        created_by="acc-1",
        created_at=datetime(2026, 8, 15, 12, 0, 0),
        updated_by="acc-1",
        updated_at=datetime(2026, 8, 15, 12, 30, 0),
    )
    app = Mock()
    app.site_with_session = Mock(return_value=site)
    session = Mock()

    payload = _agent_site_payload(app, session=session)

    assert payload is not None
    assert payload["code"] == "share-code-xyz"
    # access_token mirrors code so the share card's `access_token ?? code` reads it
    assert payload["access_token"] == "share-code-xyz"
    assert payload["app_base_url"] == "https://apps.example.com"
    assert payload["title"] == "Research Bot"


def test_agent_site_payload_none_without_backing_app() -> None:
    from controllers.console.agent.roster import _agent_site_payload

    session = Mock()

    assert _agent_site_payload(None, session=session) is None


def test_get_composer_missing_agent_is_not_found(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.roster.get_composer",
        Mock(return_value=None),
    )
    api = RosterAgentComposerApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001/composer"):
        with pytest.raises(NotFound):
            unwrap(api.get)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")


def test_composer_payload_rejects_unknown_variant() -> None:
    with pytest.raises(ValidationError):
        ComposerSavePayload.model_validate({"variant": "workflow", "agent_soul": {}})


def test_put_composer_unreachable_agent_is_not_found(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    # PUT on an unreachable/cross-tenant agent must return 404 like GET, not a
    # 422 config-not-ready.
    monkeypatch.setattr(
        "controllers.console.agent.roster.save_composer",
        Mock(side_effect=RosterAgentNotFoundError("agent not found")),
    )
    api = RosterAgentComposerApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")
    payload = {"variant": "agent_app", "agent_soul": {"prompt": {"system_prompt": "hi"}}}

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001/composer", method="PUT", json=payload):
        with pytest.raises(NotFound):
            unwrap(api.put)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")


def test_put_composer_not_ready_returns_422(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.roster.save_composer",
        Mock(side_effect=AgentConfigNotReadyError("model provider and model are required")),
    )
    api = RosterAgentComposerApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")
    payload = {"variant": "agent_app", "agent_soul": {"prompt": {"system_prompt": "hi"}}}

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001/composer", method="PUT", json=payload):
        with pytest.raises(AgentConfigNotReadyHTTPError) as exc_info:
            unwrap(api.put)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")

    assert exc_info.value.code == 422
    assert exc_info.value.error_code == "agent_config_not_ready"


@pytest.mark.parametrize(
    ("service_error", "http_error", "code"),
    [
        (
            ModelCredentialUnavailableError("credential invalid"),
            ModelCredentialUnavailableHTTPError,
            "model_credential_unavailable",
        ),
    ],
)
def test_put_composer_maps_model_errors_to_stable_codes(
    app: Flask,
    monkeypatch: pytest.MonkeyPatch,
    service_error: Exception,
    http_error: type[Exception],
    code: str,
) -> None:
    monkeypatch.setattr("controllers.console.agent.roster.save_composer", Mock(side_effect=service_error))
    api = RosterAgentComposerApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")
    payload = {"variant": "agent_app", "agent_soul": {"prompt": {"system_prompt": "hi"}}}

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001/composer", method="PUT", json=payload):
        with pytest.raises(http_error) as exc_info:
            unwrap(api.put)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")

    assert exc_info.value.code == 422
    assert exc_info.value.error_code == code


def test_put_composer_unsupported_config_returns_422(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.roster.save_composer",
        Mock(side_effect=UnsupportedRuntimeConfigError("extra field not allowed")),
    )
    api = RosterAgentComposerApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")
    payload = {"variant": "agent_app", "agent_soul": {"unknown": True}}

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001/composer", method="PUT", json=payload):
        with pytest.raises(UnsupportedRuntimeConfigHTTPError) as exc_info:
            unwrap(api.put)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")

    assert exc_info.value.code == 422
    assert exc_info.value.error_code == "unsupported_runtime_config"


def test_put_composer_success_passes_soul_and_account(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    save = Mock(return_value={"snapshot_id": "snap-1", "version": 3, "runtime_ready": True, "created": True})
    monkeypatch.setattr("controllers.console.agent.roster.save_composer", save)
    monkeypatch.setattr(
        "controllers.console.agent.roster.resolve_runtime_app", Mock(return_value=SimpleNamespace(id="app-1"))
    )
    monkeypatch.setattr("controllers.console.agent.roster.queue_agent_app_instance_refresh", Mock())
    api = RosterAgentComposerApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")
    soul = {"prompt": {"system_prompt": "hi"}}
    payload = {"variant": "agent_app", "agent_soul": soul}

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001/composer", method="PUT", json=payload):
        body, status = unwrap(api.put)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")

    assert status == 200
    # `created` is an internal rebuild signal, not part of the API contract — the
    # response model omits it.
    assert body == {"snapshot_id": "snap-1", "version": 3, "runtime_ready": True}
    assert save.call_args.kwargs["tenant_id"] == "tenant-a"
    assert save.call_args.kwargs["account_id"] == "acc-1"
    assert save.call_args.kwargs["soul"] == soul


def test_put_composer_triggers_container_rebuild_when_created(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    # A new activated version must rebuild the bound App's container so the new
    # config env takes effect; the app_id is resolved server-side (owner chain).
    monkeypatch.setattr(
        "controllers.console.agent.roster.save_composer",
        Mock(return_value={"snapshot_id": "snap-2", "version": 4, "runtime_ready": True, "created": True}),
    )
    monkeypatch.setattr(
        "controllers.console.agent.roster.resolve_runtime_app", Mock(return_value=SimpleNamespace(id="app-42"))
    )
    delay = Mock()
    monkeypatch.setattr("controllers.console.agent.roster.queue_agent_app_instance_refresh", delay)
    api = RosterAgentComposerApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")
    payload = {"variant": "agent_app", "agent_soul": {"prompt": {"system_prompt": "hi"}}}

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001/composer", method="PUT", json=payload):
        unwrap(api.put)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")

    # A composer save rebuilds the preview surface; the role is explicit so the
    # rebuild can never silently target a published container.
    delay.assert_called_once_with("app-42", "preview")


def test_put_composer_returns_saved_body_when_rebuild_enqueue_fails(
    app: Flask, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.roster.save_composer",
        Mock(return_value={"snapshot_id": "snap-2", "version": 4, "runtime_ready": True, "created": True}),
    )
    monkeypatch.setattr(
        "controllers.console.agent.roster.resolve_runtime_app", Mock(return_value=SimpleNamespace(id="app-42"))
    )
    monkeypatch.setattr(
        "controllers.console.agent.roster.queue_agent_app_instance_refresh",
        Mock(side_effect=RuntimeError("broker down")),
    )
    api = RosterAgentComposerApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")
    payload = {"variant": "agent_app", "agent_soul": {"prompt": {"system_prompt": "hi"}}}

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001/composer", method="PUT", json=payload):
        body, status = unwrap(api.put)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")

    assert status == 200
    assert body == {"snapshot_id": "snap-2", "version": 4, "runtime_ready": True}


def test_put_composer_noop_does_not_rebuild(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    # An identical save (created=False) activates no new version → no rebuild, so
    # the container is not needlessly torn down.
    monkeypatch.setattr(
        "controllers.console.agent.roster.save_composer",
        Mock(return_value={"snapshot_id": "snap-1", "version": 3, "runtime_ready": True, "created": False}),
    )
    delay = Mock()
    monkeypatch.setattr("controllers.console.agent.roster.queue_agent_app_instance_refresh", delay)
    api = RosterAgentComposerApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")
    payload = {"variant": "agent_app", "agent_soul": {"prompt": {"system_prompt": "hi"}}}

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001/composer", method="PUT", json=payload):
        unwrap(api.put)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")

    delay.assert_not_called()


def test_delete_agent_unreachable_is_not_found(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    # The backing App is resolved server-side under the tenant owner chain; when
    # it is unreachable (missing / cross-tenant) the delete is a 404, never a
    # blind delete on a client-supplied id.
    resolve = Mock(return_value=None)
    monkeypatch.setattr("controllers.console.agent.roster.resolve_runtime_app", resolve)
    delete_app = Mock()
    monkeypatch.setattr("controllers.console.agent.roster.AppService.delete_app", delete_app)
    api = RosterAgentDetailApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-b")

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001", method="DELETE"):
        with pytest.raises(NotFound):
            unwrap(api.delete)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")
    delete_app.assert_not_called()


def test_delete_agent_deletes_backing_app_and_returns_204(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    backing_app = SimpleNamespace(id="00000000-0000-0000-0000-0000000000aa", tenant_id="tenant-a")
    resolve = Mock(return_value=backing_app)
    monkeypatch.setattr("controllers.console.agent.roster.resolve_runtime_app", resolve)
    delete_app = Mock()
    monkeypatch.setattr("controllers.console.agent.roster.AppService.delete_app", delete_app)
    api = RosterAgentDetailApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001", method="DELETE"):
        body, status = unwrap(api.delete)(
            api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001"
        )

    assert status == 204
    # Resolution is tenant-scoped and driven by the agent id, never a client app id.
    assert resolve.call_args.kwargs["tenant_id"] == "tenant-a"
    assert resolve.call_args.kwargs["agent_id"] == "00000000-0000-0000-0000-000000000001"
    assert delete_app.call_args.args[0] is backing_app


# --- publish endpoint: flip published state + provision the published container ---


def test_post_publish_success_returns_published_and_provisions_published_container(
    app: Flask, monkeypatch: pytest.MonkeyPatch
) -> None:
    publish = Mock(return_value={"snapshot_id": "snap-1", "version": 3, "published": True, "created": True})
    monkeypatch.setattr("controllers.console.agent.roster.publish_agent", publish)
    monkeypatch.setattr(
        "controllers.console.agent.roster.resolve_runtime_app", Mock(return_value=SimpleNamespace(id="app-7"))
    )
    delay = Mock()
    monkeypatch.setattr("controllers.console.agent.roster.queue_agent_app_instance_refresh", delay)
    api = RosterAgentPublishApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001/publish", method="POST", json={}):
        body, status = unwrap(api.post)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")

    assert status == 200
    assert body == {"snapshot_id": "snap-1", "version": 3, "published": True}
    assert publish.call_args.kwargs["tenant_id"] == "tenant-a"
    assert publish.call_args.kwargs["account_id"] == "acc-1"
    # The published container (not preview) is provisioned/rebuilt after publish.
    assert delay.call_args.args == ("app-7", "published")


def test_post_publish_returns_published_body_when_rebuild_enqueue_fails(
    app: Flask, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.roster.publish_agent",
        Mock(return_value={"snapshot_id": "snap-1", "version": 3, "published": True, "created": True}),
    )
    monkeypatch.setattr(
        "controllers.console.agent.roster.resolve_runtime_app", Mock(return_value=SimpleNamespace(id="app-7"))
    )
    monkeypatch.setattr(
        "controllers.console.agent.roster.queue_agent_app_instance_refresh",
        Mock(side_effect=RuntimeError("broker down")),
    )
    api = RosterAgentPublishApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001/publish", method="POST", json={}):
        body, status = unwrap(api.post)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")

    assert status == 200
    assert body == {"snapshot_id": "snap-1", "version": 3, "published": True}


def test_post_publish_always_provisions_even_when_already_published(
    app: Flask, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Re-publish after a config change: created=False (flag was already True), but
    # the published container must still rebuild to pick up the new active snapshot.
    monkeypatch.setattr(
        "controllers.console.agent.roster.publish_agent",
        Mock(return_value={"snapshot_id": "snap-9", "version": 5, "published": True, "created": False}),
    )
    monkeypatch.setattr(
        "controllers.console.agent.roster.resolve_runtime_app", Mock(return_value=SimpleNamespace(id="app-7"))
    )
    delay = Mock()
    monkeypatch.setattr("controllers.console.agent.roster.queue_agent_app_instance_refresh", delay)
    api = RosterAgentPublishApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001/publish", method="POST", json={}):
        unwrap(api.post)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")

    assert delay.call_args.args == ("app-7", "published")


def test_post_publish_not_ready_returns_422(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.roster.publish_agent",
        Mock(side_effect=AgentConfigNotReadyError("no active snapshot to publish")),
    )
    delay = Mock()
    monkeypatch.setattr("controllers.console.agent.roster.queue_agent_app_instance_refresh", delay)
    api = RosterAgentPublishApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001/publish", method="POST", json={}):
        with pytest.raises(AgentConfigNotReadyHTTPError) as exc_info:
            unwrap(api.post)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")

    assert exc_info.value.code == 422
    assert exc_info.value.error_code == "agent_config_not_ready"
    delay.assert_not_called()  # nothing published → no provision


@pytest.mark.parametrize(
    ("service_error", "http_error", "code"),
    [
        (
            ModelCredentialUnavailableError("credential unavailable"),
            ModelCredentialUnavailableHTTPError,
            "model_credential_unavailable",
        ),
    ],
)
def test_post_publish_maps_model_errors_to_stable_codes(
    app: Flask,
    monkeypatch: pytest.MonkeyPatch,
    service_error: Exception,
    http_error: type[Exception],
    code: str,
) -> None:
    monkeypatch.setattr("controllers.console.agent.roster.publish_agent", Mock(side_effect=service_error))
    delay = Mock()
    monkeypatch.setattr("controllers.console.agent.roster.queue_agent_app_instance_refresh", delay)
    api = RosterAgentPublishApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001/publish", method="POST", json={}):
        with pytest.raises(http_error) as exc_info:
            unwrap(api.post)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")

    assert exc_info.value.code == 422
    assert exc_info.value.error_code == code
    delay.assert_not_called()


def test_post_publish_unreachable_agent_is_not_found(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.roster.publish_agent",
        Mock(side_effect=RosterAgentNotFoundError("agent not found")),
    )
    delay = Mock()
    monkeypatch.setattr("controllers.console.agent.roster.queue_agent_app_instance_refresh", delay)
    api = RosterAgentPublishApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001/publish", method="POST", json={}):
        with pytest.raises(NotFound):
            unwrap(api.post)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")

    delay.assert_not_called()


def test_post_publish_skips_provision_when_app_unresolved(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    # An agent with no bound app (should not happen for a publishable agent, but be
    # defensive) must not crash: publish succeeds, provision is simply skipped.
    monkeypatch.setattr(
        "controllers.console.agent.roster.publish_agent",
        Mock(return_value={"snapshot_id": "snap-1", "version": 3, "published": True, "created": True}),
    )
    monkeypatch.setattr("controllers.console.agent.roster.resolve_runtime_app", Mock(return_value=None))
    delay = Mock()
    monkeypatch.setattr("controllers.console.agent.roster.queue_agent_app_instance_refresh", delay)
    api = RosterAgentPublishApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001/publish", method="POST", json={}):
        _, status = unwrap(api.post)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")

    assert status == 200
    delay.assert_not_called()


# --- PATCH endpoint: edit name/description/role, node stays read-only ---------


def test_patch_agent_updates_identity_and_returns_detail(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    updated_agent = _make_roster_agent()
    update = Mock(return_value=updated_agent)
    monkeypatch.setattr("controllers.console.agent.roster.update_agent", update)
    monkeypatch.setattr(
        "controllers.console.agent.roster.enterprise_rbac_service.RBACService.AppPermissions.batch_get",
        Mock(return_value={updated_agent.app_id: ["edit"]}),
    )
    api = RosterAgentDetailApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")
    payload = {"name": "New Name", "description": "New desc", "role": "researcher"}

    with app.test_request_context(
        "/agent/00000000-0000-0000-0000-000000000001", method="PATCH", json=payload
    ):
        body, status = unwrap(api.patch)(
            api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001"
        )

    assert status == 200
    assert body["id"] == updated_agent.id
    assert body["name"] == "Research Bot"
    assert update.call_args.kwargs["tenant_id"] == "tenant-a"
    assert update.call_args.kwargs["account_id"] == "acc-1"
    assert update.call_args.kwargs["name"] == "New Name"
    assert update.call_args.kwargs["description"] == "New desc"
    assert update.call_args.kwargs["role"] == "researcher"


def test_patch_agent_name_conflict_returns_409(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.roster.update_agent",
        Mock(side_effect=AgentNameConflictError("agent name already exists")),
    )
    api = RosterAgentDetailApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context(
        "/agent/00000000-0000-0000-0000-000000000001", method="PATCH", json={"name": "taken"}
    ):
        with pytest.raises(AgentNameConflictHTTPError) as exc_info:
            unwrap(api.patch)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")

    assert exc_info.value.code == 409
    assert exc_info.value.error_code == "agent_name_conflict"


def test_patch_agent_not_found(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.roster.update_agent",
        Mock(side_effect=RosterAgentNotFoundError("agent not found")),
    )
    api = RosterAgentDetailApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context(
        "/agent/00000000-0000-0000-0000-000000000001", method="PATCH", json={"name": "x"}
    ):
        with pytest.raises(NotFound):
            unwrap(api.patch)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")


def test_update_payload_rejects_blank_name() -> None:
    with pytest.raises(ValidationError):
        AgentUpdatePayload.model_validate({"name": "   "})


def test_update_payload_trims_name() -> None:
    payload = AgentUpdatePayload.model_validate({"name": "  New Name  "})
    assert payload.name == "New Name"
