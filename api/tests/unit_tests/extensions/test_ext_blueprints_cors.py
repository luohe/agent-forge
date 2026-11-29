"""CORS preflight for authenticated surfaces must allow `If-Match`.

Session-management mutations carry `If-Match` (the optimistic-concurrency
revision). It is a non-safelisted request header, so browsers preflight it; if
it is missing from the authenticated allow-list the preflight is refused and
every CAS mutation (rename/archive/move/delete-group/…) fails client-side as a
network-level "unavailable". This guards that regression end-to-end: constant →
flask-cors → preflight header.
"""

from flask import Blueprint, Flask
from flask_cors import CORS

from extensions.ext_blueprints import AUTHENTICATED_HEADERS


def _make_app() -> Flask:
    bp = Blueprint("authenticated_cors_probe", __name__)

    @bp.route("/_probe", methods=["GET", "PUT", "POST", "DELETE", "PATCH"])
    def _probe() -> tuple[str, int]:
        return "ok", 200

    CORS(
        bp,
        resources={r"/*": {"origins": ["https://app.example.com"]}},
        supports_credentials=True,
        allow_headers=list(AUTHENTICATED_HEADERS),
        methods=["GET", "PUT", "POST", "DELETE", "OPTIONS", "PATCH"],
    )
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(bp)
    return app


def test_if_match_header_is_allowed_in_preflight() -> None:
    client = _make_app().test_client()
    response = client.options(
        "/_probe",
        headers={
            "Origin": "https://app.example.com",
            "Access-Control-Request-Method": "PATCH",
            "Access-Control-Request-Headers": "If-Match",
        },
    )

    allow_headers = response.headers.get("Access-Control-Allow-Headers", "").lower()
    assert "if-match" in allow_headers


def test_session_key_header_is_allowed_in_preflight() -> None:
    client = _make_app().test_client()
    response = client.options(
        "/_probe",
        headers={
            "Origin": "https://app.example.com",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type,X-Session-Key",
        },
    )

    allow_headers = response.headers.get("Access-Control-Allow-Headers", "").lower()
    assert "x-session-key" in allow_headers
