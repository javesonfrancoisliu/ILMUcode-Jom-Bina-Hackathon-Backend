from collections.abc import Awaitable, Callable
from typing import Annotated

import structlog
from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.auth.jwks import verify_clerk_token
from app.shared import AppError, Settings, User, UserRole, get_db, get_settings, uuid7

auth_dep_logger = structlog.get_logger("rentaja.auth")


def get_app_settings(request: Request) -> Settings:
    state_settings = getattr(request.app.state, "settings", None)
    if isinstance(state_settings, Settings):
        return state_settings
    return get_settings()


def get_bearer_token(
    authorization: Annotated[str | None, Header()] = None,
) -> str:
    if not authorization:
        raise AppError(
            status_code=401,
            code="UNAUTHORIZED",
            message="Missing authorization header.",
        )
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise AppError(
            status_code=401,
            code="UNAUTHORIZED",
            message="Invalid authorization header.",
        )
    return parts[1].strip()


async def get_current_user(
    token: Annotated[str, Depends(get_bearer_token)],
    db: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> User:
    claims = await verify_clerk_token(token, settings)
    user = await db.scalar(select(User).where(User.clerk_user_id == claims.sub))
    if user is None:
        resolved_email = claims.email or f"{claims.sub}@users.clerk.local"
        user = User(
            id=uuid7(),
            clerk_user_id=claims.sub,
            role=claims.role,
            email=resolved_email,
            status="active",
        )
        db.add(user)
        try:
            await db.commit()
            await db.refresh(user)
        except IntegrityError as exc:
            await db.rollback()
            auth_dep_logger.warning("user_upsert_integrity_error", clerk_sub=claims.sub)
            existing = await db.scalar(select(User).where(User.clerk_user_id == claims.sub))
            if existing is None:
                raise AppError(
                    status_code=409,
                    code="CONFLICT",
                    message="Email already registered to another account.",
                ) from exc
            user = existing
    elif claims.email and user.email.endswith("@users.clerk.local"):
        user.email = claims.email
        try:
            await db.commit()
            await db.refresh(user)
        except IntegrityError as exc:
            await db.rollback()
            auth_dep_logger.warning("user_email_sync_conflict", clerk_sub=claims.sub)
            raise AppError(
                status_code=409,
                code="CONFLICT",
                message="Email already registered to another account.",
            ) from exc
    if user.status != "active":
        raise AppError(
            status_code=403,
            code="FORBIDDEN",
            message="Account is suspended.",
        )
    return user


def require_role(
    first_role: UserRole,
    *extra_roles: UserRole,
) -> Callable[[User], Awaitable[User]]:
    allowed_roles: tuple[UserRole, ...] = (first_role, *extra_roles)

    async def check_role(
        current_user: Annotated[User, Depends(get_current_user)],
    ) -> User:
        if current_user.role not in allowed_roles:
            raise AppError(
                status_code=403,
                code="FORBIDDEN",
                message="Insufficient permissions.",
            )
        return current_user

    return check_role
