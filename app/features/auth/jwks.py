import asyncio
from dataclasses import dataclass
from functools import lru_cache

import jwt
from jwt import PyJWKClient, PyJWTError

from app.shared import AppError, Settings, UserRole

VALID_ROLES: tuple[UserRole, ...] = ("student", "agent", "admin")


@dataclass(frozen=True)
class ClerkClaims:
    sub: str
    email: str | None
    role: UserRole


@lru_cache(maxsize=8)
def _get_jwk_client(jwks_url: str) -> PyJWKClient:
    return PyJWKClient(jwks_url, cache_jwk_set=True, lifespan=300)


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


def _decode_sync(token: str, jwks_url: str, issuer: str) -> dict[str, object]:
    client = _get_jwk_client(jwks_url)
    signing_key = client.get_signing_key_from_jwt(token)
    decoded = jwt.decode(
        token,
        signing_key.key,
        algorithms=["RS256"],
        issuer=issuer,
        options={"require": ["exp", "sub", "iss"]},
    )
    if not isinstance(decoded, dict):
        raise jwt.InvalidTokenError("Token payload must be an object")
    return decoded


async def verify_clerk_token(token: str, settings: Settings) -> ClerkClaims:
    if not settings.clerk_jwks_url or not settings.clerk_issuer:
        raise AppError(
            status_code=401,
            code="UNAUTHORIZED",
            message="Authentication is not configured.",
        )
    try:
        payload = await asyncio.to_thread(
            _decode_sync,
            token,
            settings.clerk_jwks_url,
            settings.clerk_issuer,
        )
    except PyJWTError as exc:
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
