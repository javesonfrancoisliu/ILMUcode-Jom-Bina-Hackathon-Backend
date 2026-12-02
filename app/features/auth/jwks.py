import asyncio
import json
from dataclasses import dataclass
from functools import lru_cache

import jwt
import structlog
from jwt import PyJWKClient, PyJWKClientConnectionError, PyJWTError

from app.shared import AppError, Settings, UserRole

auth_logger = structlog.get_logger("rentaja.auth")


@dataclass(frozen=True)
class ClerkClaims:
    sub: str
    email: str | None
    role: UserRole


@lru_cache(maxsize=8)
def _get_jwk_client(jwks_url: str) -> PyJWKClient:
    return PyJWKClient(jwks_url, cache_jwk_set=True, lifespan=300)


def clear_jwks_cache() -> None:
    _get_jwk_client.cache_clear()


def _extract_role(payload: dict[str, object]) -> UserRole:
    public_meta = payload.get("public_metadata")
    if isinstance(public_meta, dict):
        meta_role = public_meta.get("role")
        if meta_role == "admin":
            return "admin"
        if meta_role == "agent":
            return "agent"
        if meta_role == "student":
            return "student"
    return "student"


def _decode_sync(
    token: str,
    jwks_url: str,
    issuer: str,
    audience: str,
) -> dict[str, object]:
    client = _get_jwk_client(jwks_url)
    signing_key = client.get_signing_key_from_jwt(token)
    if audience:
        decoded = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            issuer=issuer,
            audience=audience,
            options={"require": ["exp", "sub", "iss"]},
        )
    else:
        decoded = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            issuer=issuer,
            options={"require": ["exp", "sub", "iss"], "verify_aud": False},
        )
    if not isinstance(decoded, dict):
        raise jwt.InvalidTokenError("Token payload must be an object")
    return decoded


async def verify_clerk_token(token: str, settings: Settings) -> ClerkClaims:
    jwks_url = settings.clerk_jwks_url.strip()
    issuer = settings.clerk_issuer.strip()
    audience = settings.clerk_audience.strip()
    if not jwks_url or not issuer:
        raise AppError(
            status_code=401,
            code="UNAUTHORIZED",
            message="Authentication is not configured.",
        )
    try:
        payload = await asyncio.to_thread(
            _decode_sync,
            token,
            jwks_url,
            issuer,
            audience,
        )
    except (PyJWKClientConnectionError, json.JSONDecodeError, OSError) as exc:
        auth_logger.warning("jwks_fetch_failed", error_type=type(exc).__name__)
        raise AppError(
            status_code=503,
            code="AUTH_UNAVAILABLE",
            message="Authentication service unavailable.",
        ) from exc
    except PyJWTError as exc:
        auth_logger.warning("jwt_verification_failed", error_type=type(exc).__name__)
        raise AppError(
            status_code=401,
            code="UNAUTHORIZED",
            message="Invalid or expired token.",
        ) from exc

    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        raise AppError(
            status_code=401,
            code="UNAUTHORIZED",
            message="Token missing subject.",
        )

    raw_email = payload.get("email")
    email = raw_email.strip() if isinstance(raw_email, str) and raw_email.strip() else None
    return ClerkClaims(
        sub=sub.strip(),
        email=email,
        role=_extract_role(payload),
    )
