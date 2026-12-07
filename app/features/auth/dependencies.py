from collections.abc import Awaitable, Callable
from typing import Annotated

import structlog
from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.features.auth.jwks import verify_clerk_token
from app.shared import AppError, Settings, User, UserRole, get_app_settings, new_id

auth_dep_logger = structlog.get_logger("rentaja.auth")


def _get_session_maker(request: Request) -> async_sessionmaker[AsyncSession]:
    session_maker = getattr(request.app.state, "session_maker", None)
    if not isinstance(session_maker, async_sessionmaker):
        raise RuntimeError("Database session maker is not initialized")
    return session_maker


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
    request: Request,
    token: Annotated[str, Depends(get_bearer_token)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> User:
    claims = await verify_clerk_token(token, settings)
    if len(claims.sub) > 128 or (claims.email is not None and len(claims.email) > 255):
        raise AppError(
            status_code=401,
            code="UNAUTHORIZED",
            message="Token claims exceed supported lengths.",
        )
    session_maker = _get_session_maker(request)
    async with session_maker() as auth_db:
        user = await auth_db.scalar(select(User).where(User.clerk_user_id == claims.sub))
        if user is None:
            resolved_email = claims.email or f"{claims.sub}@users.clerk.local"
            user = User(
                id=new_id("usr"),
                clerk_user_id=claims.sub,
                role=claims.role,
                email=resolved_email,
                full_name=claims.full_name,
                status="active",
                role_locked=claims.role != "student",
            )
            auth_db.add(user)
            try:
                await auth_db.commit()
                await auth_db.refresh(user)
            except IntegrityError as exc:
                await auth_db.rollback()
                auth_dep_logger.warning(
                    "user_upsert_integrity_error", clerk_sub=claims.sub, email=resolved_email
                )
                # Check if clerk_user_id already exists (concurrent insert race)
                existing = await auth_db.scalar(
                    select(User).where(User.clerk_user_id == claims.sub)
                )
                if existing is not None:
                    user = existing
                else:
                    # Check if email exists with different clerk_user_id
                    existing_by_email = await auth_db.scalar(
                        select(User).where(User.email == resolved_email)
                    )
                    if existing_by_email is not None:
                        if existing_by_email.status != "active":
                            raise AppError(
                                status_code=403,
                                code="FORBIDDEN",
                                message="Account is suspended.",
                            ) from exc
                        auth_dep_logger.info(
                            "updating_clerk_user_id_for_deleted_and_recreated_user",
                            old_clerk_id=existing_by_email.clerk_user_id,
                            new_clerk_id=claims.sub,
                            email=resolved_email,
                            user_id=existing_by_email.id,
                        )
                        existing_by_email.clerk_user_id = claims.sub
                        if claims.role == "admin" and existing_by_email.role != "admin":
                            existing_by_email.role = "admin"
                        existing_by_email.email = resolved_email
                        try:
                            await auth_db.commit()
                            await auth_db.refresh(existing_by_email)
                            user = existing_by_email
                        except IntegrityError as inner_exc:
                            await auth_db.rollback()
                            auth_dep_logger.error(
                                "failed_to_update_clerk_user_id",
                                clerk_sub=claims.sub,
                                email=resolved_email,
                                exc_info=inner_exc,
                            )
                            # Check if the race was resolved by another request
                            race_resolved = await auth_db.scalar(
                                select(User).where(User.clerk_user_id == claims.sub)
                            )
                            if race_resolved is not None:
                                # Another concurrent request already updated it
                                user = race_resolved
                            else:
                                raise AppError(
                                    status_code=409,
                                    code="CONFLICT",
                                    message="Unable to update user record.",
                                ) from inner_exc
                    else:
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
        if claims.role == "admin" and (user.role != "admin" or not user.role_locked):
            user.role = "admin"
            user.role_locked = True
            await auth_db.commit()
            await auth_db.refresh(user)
        if claims.full_name and not (user.full_name and user.full_name.strip()):
            user.full_name = claims.full_name
            await auth_db.commit()
            await auth_db.refresh(user)
        if claims.email and user.email.endswith("@users.clerk.local"):
            current_user_id = user.id
            user.email = claims.email
            try:
                await auth_db.commit()
                await auth_db.refresh(user)
            except IntegrityError as exc:
                await auth_db.rollback()
                auth_dep_logger.warning(
                    "user_email_sync_conflict",
                    clerk_sub=claims.sub,
                    email=claims.email,
                    exc_info=exc,
                )
                # Check if the collision is because another user was deleted and recreated
                # with this email, and we're trying to sync a placeholder to that email
                existing_email_user = await auth_db.scalar(
                    select(User).where(User.email == claims.email)
                )
                if existing_email_user is not None and existing_email_user.id != current_user_id:
                    # Another user owns this email now - cannot sync placeholder
                    raise AppError(
                        status_code=409,
                        code="CONFLICT",
                        message="Email already registered to another account.",
                    ) from exc
                # Unexpected constraint violation
                raise AppError(
                    status_code=409,
                    code="CONFLICT",
                    message="Email already registered to another account.",
                ) from exc
        auth_db.expunge(user)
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
