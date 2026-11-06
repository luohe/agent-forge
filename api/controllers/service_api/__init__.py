from flask import Blueprint
from flask_restx import Namespace

from libs.external_api import ExternalApi

bp = Blueprint("service_api", __name__, url_prefix="/v1")

api = ExternalApi(
    bp,
    version="1.0",
    title="Service API",
    description="API for application services",
)

service_api_ns = Namespace("service_api", description="Service operations", path="/")

from . import index
from .app import (
    app,
    audio,
    completion,
    file,
    file_preview,
    offline_login_bindings,
    site,
)
from .dataset import (
    dataset,
    document,
    hit_testing,
    metadata,
    segment,
)
from .end_user import end_user
from .workspace import models

__all__ = [
    "app",
    "audio",
    "completion",
    "dataset",
    "document",
    "end_user",
    "file",
    "file_preview",
    "hit_testing",
    "index",
    "metadata",
    "models",
    "offline_login_bindings",
    "segment",
    "site",
]

api.add_namespace(service_api_ns)
