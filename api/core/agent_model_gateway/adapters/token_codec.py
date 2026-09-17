"""PyJWT implementation of the runtime-token issuer and verifier ports."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import jwt
from jwt.exceptions import InvalidJTIError
from pydantic import ValidationError

from core.agent_model_gateway.contracts import RuntimeModelIdentity, RuntimeTokenClaims
from core.agent_model_gateway.errors import InvalidRuntimeToken

_ALGORITHM = "HS256"
_MAX_TTL_SECONDS = 24 * 60 * 60
_MAX_TOKEN_LENGTH = 16_384
_REQUIRED_CLAIMS = (
    "iss",
    "aud",
    "sub",
    "jti",
    "iat",
    "nbf",
    "exp",
    "tenant_id",
    "app_id",
    "agent_id",
    "runtime",
    "role",
    "models",
    "instance_id",
    "generation",
    "policy_version",
    "config_source_id",
    "config_fingerprint",
)
_IDENTITY_CLAIMS = {
    "tenant_id",
    "app_id",
    "agent_id",
    "runtime",
    "role",
    "models",
    "instance_id",
    "generation",
    "policy_version",
    "config_source_id",
    "config_fingerprint",
}
_REGISTERED_CLAIMS = {"iss", "aud", "sub", "jti", "iat", "nbf", "exp"}
_ALLOWED_CLAIMS = _REGISTERED_CLAIMS | _IDENTITY_CLAIMS


def _normalize_label(value: str, *, name: str, max_length: int = 255) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must not be blank")
    if len(normalized) > max_length:
        raise ValueError(f"{name} must not exceed {max_length} characters")
    return normalized


class RuntimeTokenService:
    """Issue and verify scoped JWTs using a gateway-only rotating key set."""

    def __init__(
        self,
        *,
        signing_keys: dict[str, bytes],
        active_kid: str,
        issuer: str,
        audience: str,
        access_ttl_seconds: int = 300,
    ) -> None:
        keys: dict[str, bytes] = {}
        for raw_kid, secret in signing_keys.items():
            kid = _normalize_label(raw_kid, name="signing key kid")
            if kid in keys:
                raise ValueError("signing key kids must be unique after normalization")
            normalized_secret = secret
            if len(normalized_secret) < 32:
                raise ValueError("signing keys must contain at least 32 bytes of secret")
            keys[kid] = normalized_secret
        normalized_active_kid = _normalize_label(active_kid, name="active_kid")
        if normalized_active_kid not in keys:
            raise ValueError("active_kid must identify a signing key")
        if not 1 <= access_ttl_seconds <= _MAX_TTL_SECONDS:
            raise ValueError("access_ttl_seconds must be between 1 and 86400")
        self._signing_keys = keys
        self._active_kid = normalized_active_kid
        self._issuer = _normalize_label(issuer, name="issuer", max_length=512)
        self._audience = _normalize_label(audience, name="audience", max_length=512)
        self._access_ttl_seconds = access_ttl_seconds

    def issue_access_token(self, identity: RuntimeModelIdentity) -> str:
        """Issue a short-lived token bound to the complete runtime identity."""
        issued_at = datetime.now(UTC)
        payload = self._claims_payload(
            identity=identity,
            issued_at=issued_at,
            expires_at=issued_at + timedelta(seconds=self._access_ttl_seconds),
            jti=str(uuid4()),
        )
        return jwt.encode(
            payload,
            self._signing_keys[self._active_kid],
            algorithm=_ALGORITHM,
            headers={"kid": self._active_kid, "typ": "JWT"},
        )

    def verify_access_token(self, token: str) -> RuntimeTokenClaims:
        """Verify cryptography, registered claims, exact identity schema, and subject binding."""
        if not isinstance(token, str) or not token.strip() or len(token) > _MAX_TOKEN_LENGTH:
            raise InvalidRuntimeToken("runtime token is invalid")
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") != _ALGORITHM:
                raise InvalidRuntimeToken("runtime token algorithm is invalid")
            kid = header.get("kid")
            if not isinstance(kid, str) or kid != kid.strip() or kid not in self._signing_keys:
                raise InvalidRuntimeToken("runtime token kid is invalid")
            payload = jwt.decode(
                token,
                self._signing_keys[kid],
                algorithms=[_ALGORITHM],
                issuer=self._issuer,
                audience=self._audience,
                options={"require": list(_REQUIRED_CLAIMS)},
            )
            if set(payload) != _ALLOWED_CLAIMS:
                raise InvalidRuntimeToken("runtime token contains unexpected claims")
            identity = RuntimeModelIdentity.model_validate(
                {
                    "tenant_id": payload["tenant_id"],
                    "app_id": payload["app_id"],
                    "agent_id": payload["agent_id"],
                    "runtime_type": payload["runtime"],
                    "runtime_role": payload["role"],
                    "logical_models": payload["models"],
                    "instance_id": payload["instance_id"],
                    "generation": payload["generation"],
                    "policy_version": payload["policy_version"],
                    "config_source_id": payload["config_source_id"],
                    "config_fingerprint": payload["config_fingerprint"],
                }
            )
            if not isinstance(payload["sub"], str) or payload["sub"] != identity.instance_id:
                raise InvalidRuntimeToken("runtime token subject does not match identity")
            if not isinstance(payload["jti"], str):
                raise InvalidRuntimeToken("runtime token jti is invalid")
            return RuntimeTokenClaims(
                identity=identity,
                jti=payload["jti"],
                issued_at=datetime.fromtimestamp(payload["iat"], UTC),
                not_before=datetime.fromtimestamp(payload["nbf"], UTC),
                expires_at=datetime.fromtimestamp(payload["exp"], UTC),
            )
        except InvalidRuntimeToken:
            raise
        except jwt.ExpiredSignatureError as exc:
            raise InvalidRuntimeToken("runtime token expired") from exc
        except jwt.ImmatureSignatureError as exc:
            raise InvalidRuntimeToken("runtime token is not active") from exc
        except jwt.InvalidAudienceError as exc:
            raise InvalidRuntimeToken("runtime token audience is invalid") from exc
        except jwt.InvalidIssuerError as exc:
            raise InvalidRuntimeToken("runtime token issuer is invalid") from exc
        except InvalidJTIError as exc:
            raise InvalidRuntimeToken("runtime token jti is invalid") from exc
        except (jwt.PyJWTError, ValidationError, KeyError, OverflowError, TypeError, ValueError) as exc:
            raise InvalidRuntimeToken("runtime token is invalid") from exc

    def _claims_payload(
        self,
        *,
        identity: RuntimeModelIdentity,
        issued_at: datetime,
        expires_at: datetime,
        jti: str,
    ) -> dict[str, Any]:
        """Build the canonical top-level JWT payload for contract tests and signing."""
        normalized_jti = _normalize_label(jti, name="jti")
        return {
            "iss": self._issuer,
            "aud": self._audience,
            "sub": identity.instance_id,
            "jti": normalized_jti,
            "tenant_id": identity.tenant_id,
            "app_id": identity.app_id,
            "agent_id": identity.agent_id,
            "runtime": identity.runtime_type.value,
            "role": identity.runtime_role.value,
            "models": list(identity.logical_models),
            "instance_id": identity.instance_id,
            "generation": identity.generation,
            "policy_version": identity.policy_version,
            "config_source_id": identity.config_source_id,
            "config_fingerprint": identity.config_fingerprint,
            "iat": int(issued_at.timestamp()),
            "nbf": int(issued_at.timestamp()),
            "exp": int(expires_at.timestamp()),
        }
