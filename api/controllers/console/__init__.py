from importlib import import_module

from flask import Blueprint
from flask_restx import Namespace

from libs.external_api import ExternalApi

bp = Blueprint("console", __name__, url_prefix="/console/api")

api = ExternalApi(
    bp,
    version="1.0",
    title="Console API",
    description="Console management APIs for app configuration, monitoring, and administration",
)

console_ns = Namespace("console", description="Console management API operations", path="/")

RESOURCE_MODULES = (
    "controllers.console.files",
    "controllers.console.remote_files",
)

for module_name in RESOURCE_MODULES:
    import_module(module_name)

# Ensure resource modules are imported so route decorators are evaluated.
# Import other controllers
from . import (
    apikey,
    extension,
    feature,
    init_validate,
    knowledge_fs_proxy,
    notification,
    onboarding,
    ping,
    setup,
    spec,
    version,
)

# Import agent preview session controllers
from .agent import agent_nodes as agent_nodes_internal
from .agent import app_availability as agent_app_availability
from .agent import node_management as agent_node_management
from .agent import preview_session_management as agent_preview_session_management
from .agent import preview_sessions as agent_preview_sessions
from .agent import preview_workspace as agent_preview_workspace

# Import agent roster controllers
from .agent import roster as agent_roster
from .agent import skill_bindings as agent_skill_bindings

# Import app controllers
from .app import (
    app,
    mcp_server,
    offline_login_bindings,
    site,
    trigger,
    trigger_login_bindings,
    webapp_member,
)

# Import auth controllers
from .auth import (
    activate,
    data_source_bearer_auth,
    data_source_oauth,
    email_register,
    forgot_password,
    login,
    oauth,
    oauth_server,
    sso,
)

# Import billing controllers
from .billing import billing, compliance

# Import datasets controllers
from .datasets import (
    data_source,
    datasets,
    datasets_document,
    datasets_segments,
    datasource_auth,
    external,
    hit_testing,
    metadata,
    website,
)

# Import tag controllers
from .tag import tags

# Import workspace controllers
from .workspace import (
    account,
    catalog,
    endpoint,
    load_balancing_config,
    members,
    model_configs,
    model_providers,
    models,
    plugin,
    rbac,
    tool_providers,
    trigger_providers,
    workspace,
)
from .workspace import skill_packages as workspace_skill_packages

api.add_namespace(console_ns)

__all__ = [
    "account",
    "activate",
    "agent_app_availability",
    "agent_node_management",
    "agent_nodes_internal",
    "agent_preview_session_management",
    "agent_preview_sessions",
    "agent_preview_workspace",
    "agent_roster",
    "agent_skill_bindings",
    "api",
    "apikey",
    "app",
    "billing",
    "bp",
    "catalog",
    "compliance",
    "console_ns",
    "data_source",
    "data_source_bearer_auth",
    "data_source_oauth",
    "datasets",
    "datasets_document",
    "datasets_segments",
    "datasource_auth",
    "email_register",
    "endpoint",
    "extension",
    "external",
    "feature",
    "forgot_password",
    "hit_testing",
    "init_validate",
    "knowledge_fs_proxy",
    "load_balancing_config",
    "login",
    "mcp_server",
    "members",
    "metadata",
    "model_configs",
    "model_providers",
    "models",
    "notification",
    "oauth",
    "oauth_server",
    "offline_login_bindings",
    "onboarding",
    "ping",
    "plugin",
    "rbac",
    "setup",
    "site",
    "spec",
    "sso",
    "tags",
    "tool_providers",
    "trigger",
    "trigger_login_bindings",
    "trigger_providers",
    "version",
    "webapp_member",
    "website",
    "workspace",
    "workspace_skill_packages",
]
