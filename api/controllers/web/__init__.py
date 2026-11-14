from flask import Blueprint
from flask_restx import Namespace

from libs.external_api import ExternalApi

bp = Blueprint("web", __name__, url_prefix="/api")

api = ExternalApi(
    bp,
    version="1.0",
    title="Web API",
    description="Public APIs for web applications including file uploads, chat interactions, and app management",
)

# Create namespace
web_ns = Namespace("web", description="Web application API operations", path="/")

from . import (
    agent_session_management,
    agent_sessions,
    agent_workspace,
    app,
    feature,
    files,
    forgot_password,
    login,
    passport,
    remote_files,
    site,
    sso,
)

api.add_namespace(web_ns)

__all__ = [
    "agent_session_management",
    "agent_sessions",
    "agent_workspace",
    "api",
    "app",
    "bp",
    "feature",
    "files",
    "forgot_password",
    "login",
    "passport",
    "remote_files",
    "site",
    "sso",
    "web_ns",
]
