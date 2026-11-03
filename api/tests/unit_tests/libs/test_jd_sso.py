"""Unit tests for ``libs/jd_sso.py`` — ssa verifyTicket protocol gateway.

Scope: signature byte-equality with the Node reference implementation, error
mapping (network / HTTP / REQ_FLAG=false), and the zero-cleartext-logging
security invariant (caplog stays empty for any path).

Implementation reference: docs/action/需求开发/03-TRD/console-jd-sso-login-backend.md §3.2.
"""

import logging

import httpx
import pytest

from libs.jd_sso import (
    JdSsoUserInfo,
    SsoServiceError,
    SsoTicketInvalidError,
    _get_local_ip,
    _sign,
    verify_ticket,
)

# Fixture chosen to be deterministic and byte-stable across platforms. If you
# update these, regenerate EXPECTED_SIGN via the python3 one-liner in the
# cross-reference docstring of ``test_sign_matches_node_md5_hex``.
_FIXTURE_TOKEN = "347c6161e79f4b6a8873202dd5fe7e8f"
_FIXTURE_TIME_MS = 1793719363000
_FIXTURE_TICKET = "BJ.DUMMY"
_EXPECTED_SIGN = "3f0439457538ea6d5cae1435a170ef74"


def _params() -> dict[str, str]:
    return {
        "app_key": "test3",
        "app_token": _FIXTURE_TOKEN,
        "app_url": "https://ssa.jdtest.net",
        "local_ip": "10.0.0.1",
    }


class TestSignMatchesNodeImplementation:
    def test_sign_matches_node_md5_hex(self):
        """MD5 of (token + time_ms + ticket), lowercase hex.

        Cross-checked against the Node.js reference:
            node -e "const c=require('crypto');\\
            console.log(c.createHash('md5')\\
              .update('347c6161e79f4b6a8873202dd5fe7e8f'+'1793719363000'+'BJ.DUMMY')\\
              .digest('hex'))"
        Expected output: ``3f0439457538ea6d5cae1435a170ef74``.
        """
        assert _sign(_FIXTURE_TOKEN, _FIXTURE_TIME_MS, _FIXTURE_TICKET) == _EXPECTED_SIGN

    def test_sign_is_lowercase_ascii(self):
        sign = _sign(_FIXTURE_TOKEN, _FIXTURE_TIME_MS, _FIXTURE_TICKET)
        assert sign == sign.lower()
        assert all(c in "0123456789abcdef" for c in sign)


class TestVerifyTicketSuccess:
    def test_returns_user_info(self):
        def handler(request: httpx.Request) -> httpx.Response:
            # Ticket must arrive on the wire, but we don't echo it back into
            # the fake response — just sanity-check sign and key params.
            assert "app=test3" in str(request.url)
            assert "ticket=BJ.DUMMY" in str(request.url)
            assert "sign=" in str(request.url)
            return httpx.Response(
                200,
                json={
                    "REQ_FLAG": True,
                    "REQ_DATA": {
                        "username": "zhangsan",
                        "email": "zhangsan@jd.com",
                        "fullname": "张三",
                    },
                },
            )

        transport = httpx.MockTransport(handler)
        with httpx.Client(transport=transport) as client:
            user = verify_ticket(
                _FIXTURE_TICKET,
                "https://agent-forge.jdtest.net/console/api/sso/callback",
                http_client=client,
                **_params(),
            )

        assert user == JdSsoUserInfo(
            username="zhangsan",
            email="zhangsan@jd.com",
            fullname="张三",
        )

    def test_app_url_trailing_slash_normalized(self):
        """``app_url`` with trailing slash must not produce double slashes."""
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            return httpx.Response(
                200,
                json={
                    "REQ_FLAG": True,
                    "REQ_DATA": {
                        "username": "u",
                        "email": "u@jd.com",
                        "fullname": "u",
                    },
                },
            )

        transport = httpx.MockTransport(handler)
        params = _params()
        params["app_url"] = "https://ssa.jdtest.net/"
        with httpx.Client(transport=transport) as client:
            verify_ticket("BJ.DUMMY", "https://x/", http_client=client, **params)

        assert calls
        assert "//api/verifyTicket" not in calls[0]
        assert "/api/verifyTicket?" in calls[0]


class TestVerifyTicketInvalid:
    def test_req_flag_false_raises_ticket_invalid(self):
        transport = httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json={"REQ_FLAG": False, "REQ_MSG": "invalid ticket"},
            )
        )
        with httpx.Client(transport=transport) as client:
            with pytest.raises(SsoTicketInvalidError):
                verify_ticket("BJ.FORGED", "https://x/", http_client=client, **_params())

    def test_error_must_not_embed_raw_ticket(self):
        """saferrors: exception text must not carry the cleartext ticket value."""
        ticket = "BJ.FORGED-SENSITIVE-TOKEN"
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"REQ_FLAG": False}))
        with httpx.Client(transport=transport) as client:
            with pytest.raises(SsoTicketInvalidError) as exc_info:
                verify_ticket(ticket, "https://x/", http_client=client, **_params())
        assert ticket not in str(exc_info.value)


class TestVerifyTicketServiceError:
    def test_connect_error_raises_service_error(self):
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("unreachable")

        transport = httpx.MockTransport(handler)
        with httpx.Client(transport=transport) as client:
            with pytest.raises(SsoServiceError):
                verify_ticket("BJ.ANY", "https://x/", http_client=client, **_params())

    def test_read_timeout_raises_service_error(self):
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("read too slow")

        transport = httpx.MockTransport(handler)
        with httpx.Client(transport=transport) as client:
            with pytest.raises(SsoServiceError):
                verify_ticket("BJ.ANY", "https://x/", http_client=client, **_params())

    def test_http_5xx_raises_service_error(self):
        transport = httpx.MockTransport(lambda request: httpx.Response(503, text="Bad Gateway"))
        with httpx.Client(transport=transport) as client:
            with pytest.raises(SsoServiceError):
                verify_ticket("BJ.ANY", "https://x/", http_client=client, **_params())

    def test_http_4xx_raises_service_error(self):
        transport = httpx.MockTransport(lambda request: httpx.Response(400, text="bad request"))
        with httpx.Client(transport=transport) as client:
            with pytest.raises(SsoServiceError):
                verify_ticket("BJ.ANY", "https://x/", http_client=client, **_params())

    def test_malformed_json_raises_service_error(self):
        transport = httpx.MockTransport(lambda request: httpx.Response(200, text="not-json"))
        with httpx.Client(transport=transport) as client:
            with pytest.raises(SsoServiceError):
                verify_ticket("BJ.ANY", "https://x/", http_client=client, **_params())

    def test_success_body_missing_req_data_raises_service_error(self):
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"REQ_FLAG": True}))
        with httpx.Client(transport=transport) as client:
            with pytest.raises(SsoServiceError):
                verify_ticket("BJ.ANY", "https://x/", http_client=client, **_params())

    def test_empty_app_url_raises_service_error(self):
        params = _params()
        params["app_url"] = ""
        transport = httpx.MockTransport(lambda request: httpx.Response(200))
        with httpx.Client(transport=transport) as client:
            with pytest.raises(SsoServiceError):
                verify_ticket("BJ.ANY", "https://x/", http_client=client, **params)


class TestSecurityInvariants:
    def test_no_log_records_emitted_anywhere(self, caplog: pytest.LogCaptureFixture):
        """B2.7: gateway must emit zero log records on any code path.

        The gateway has no business context, so it never knows what is safe to
        log. Controllers/services upstream decide logging policy.
        """
        with caplog.at_level(logging.DEBUG):
            # Sign — pure function
            _sign(_FIXTURE_TOKEN, _FIXTURE_TIME_MS, _FIXTURE_TICKET)
            # Local IP — never raises
            _get_local_ip()
            # Success path
            ok_transport = httpx.MockTransport(
                lambda request: httpx.Response(
                    200,
                    json={
                        "REQ_FLAG": True,
                        "REQ_DATA": {"username": "u", "email": "u@jd.com", "fullname": "u"},
                    },
                )
            )
            with httpx.Client(transport=ok_transport) as c:
                verify_ticket("BJ.X", "https://x/", http_client=c, **_params())
            # Failure path
            fail_transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"REQ_FLAG": False}))
            with httpx.Client(transport=fail_transport) as c:
                with pytest.raises(SsoTicketInvalidError):
                    verify_ticket("BJ.X", "https://x/", http_client=c, **_params())

        assert len(caplog.records) == 0
