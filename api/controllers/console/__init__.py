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
    "controllers.console.app.app_import",
    "controllers.console.explore.audio",
    "controllers.console.explore.completion",
    "controllers.console.explore.conversation",
    "controllers.console.explore.message",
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
from .agent import preview_sessions as agent_preview_sessions
from .agent import preview_workspace as agent_preview_workspace

# Import agent roster controllers
from .agent import roster as agent_roster

# Import app controllers
from .app import (
    advanced_prompt_template,
    annotation,
    app,
    audio,
    completion,
    conversation,
    conversation_variables,
    login_binding_bulk_config,
    mcp_server,
    message,
    model_config,
    offline_login_bindings,
    ops_trace,
    site,
    statistic,
    trigger,
    trigger_login_bindings,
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

# Import explore controllers
from .explore import (
    banner,
    installed_app,
    parameter,
    recommended_app,
    saved_message,
    trial,
)

# Import tag controllers
from .tag import tags

# Import workspace controllers
from .workspace import (
    account,
    endpoint,
    load_balancing_config,
    members,
    model_providers,
    models,
    plugin,
    rbac,
    tool_providers,
    trigger_providers,
    workspace,
)

api.add_namespace(console_ns)

__all__ = [
    "account",
    "activate",
    "advanced_prompt_template",
    "agent_preview_sessions",
    "agent_preview_workspace",
    "agent_roster",
    "annotation",
    "api",
    "apikey",
    "app",
    "audio",
    "banner",
    "billing",
    "bp",
    "completion",
    "compliance",
    "console_ns",
    "conversation",
    "conversation_variables",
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
    "installed_app",
    "knowledge_fs_proxy",
    "load_balancing_config",
    "login",
    "login_binding_bulk_config",
    "mcp_server",
    "members",
    "message",
    "metadata",
    "model_config",
    "model_providers",
    "models",
    "notification",
    "oauth",
    "oauth_server",
    "offline_login_bindings",
    "onboarding",
    "ops_trace",
    "parameter",
    "ping",
    "plugin",
    "rbac",
    "recommended_app",
    "saved_message",
    "setup",
    "site",
    "spec",
    "sso",
    "statistic",
    "tags",
    "tool_providers",
    "trial",
    "trigger",
    "trigger_login_bindings",
    "trigger_providers",
    "version",
    "website",
    "workspace",
]
