import asyncio
import json
import threading
from dataclasses import dataclass
from functools import lru_cache

import jwt
import structlog
from jwt import PyJWKClient, PyJWKClientConnectionError, PyJWTError

from app.shared import AppError, Settings, UserRole

auth_logger = structlog.get_logger("rentaja.auth")
JWKS_CACHE_TTL_SECONDS = 3600
JWKS_TIMEOUT_SECONDS = 5
_locks_guard = threading.Lock()
_jwks_locks: dict[str, threading.Lock] = {}


@dataclass(frozen=True)
class ClerkClaims:
    sub: str
    email: str | None
    role: UserRole
    full_name: str | None = None


@lru_cache(maxsize=8)
def _get_jwk_client(jwks_url: str) -> PyJWKClient:
    return PyJWKClient(
        jwks_url,
        cache_keys=True,
        cache_jwk_set=True,
        lifespan=JWKS_CACHE_TTL_SECONDS,
        timeout=JWKS_TIMEOUT_SECONDS,
    )


def _get_jwks_lock(jwks_url: str) -> threading.Lock:
    with _locks_guard:
        lock = _jwks_locks.get(jwks_url)
        if lock is None:
            lock = threading.Lock()
            _jwks_locks[jwks_url] = lock
        return lock


def clear_jwks_cache() -> None:
    _get_jwk_client.cache_clear()
    with _locks_guard:
        _jwks_locks.clear()


def _extract_full_name(payload: dict[str, object]) -> str | None:
    raw_name = payload.get("name")
    if isinstance(raw_name, str) and raw_name.strip():
        return raw_name.strip()[:120]
    first = payload.get("first_name") or payload.get("given_name")
    last = payload.get("last_name") or payload.get("family_name")
    parts = [
        part.strip()
        for part in (first, last)
        if isinstance(part, str) and part.strip()
    ]
    if parts:
        return " ".join(parts)[:120]
    username = payload.get("username")
    if isinstance(username, str) and username.strip():
        return username.strip()[:120]
    return None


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
    with _get_jwks_lock(jwks_url):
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
        full_name=_extract_full_name(payload),
    )
