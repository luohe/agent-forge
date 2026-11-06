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
    agent_sessions,
    agent_workspace,
    app,
    audio,
    conversation,
    feature,
    files,
    forgot_password,
    login,
    message,
    passport,
    remote_files,
    saved_message,
    site,
)

api.add_namespace(web_ns)

__all__ = [
    "agent_sessions",
    "agent_workspace",
    "api",
    "app",
    "audio",
    "bp",
    "conversation",
    "feature",
    "files",
    "forgot_password",
    "login",
    "message",
    "passport",
    "remote_files",
    "saved_message",
    "site",
    "web_ns",
]
