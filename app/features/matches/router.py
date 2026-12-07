"""HTTP routes for starting, polling and reading match runs."""

from typing import Annotated, cast

import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.features.auth import require_role
from app.features.matches.schemas import (
    MatchRunAccepted,
    MatchRunOut,
    MatchRunRequest,
)
from app.features.matches.service import (
    create_queued_run,
    find_reusable_run,
    get_bundle_for_student,
    get_bundles_for_run,
    get_run_for_student,
    missing_info_for_run,
    to_bundle_result,
)
from app.models import MatchRun
from app.services.matching.schemas import BundleResult, RunStatus
from app.services.matching.service import run_match
from app.shared import AppError, User, get_app_settings, get_db, utcnow

logger = structlog.get_logger("rentaja.matches")

matches_router = APIRouter(prefix="/matches", tags=["matches"])


async def _execute_match(
    app: object,
    run_id: str,
    student_id: str,
    *,
    force_refresh: bool,
) -> None:
    """Run a queued match in the background task."""
    state = getattr(app, "state", None)
    session_maker = getattr(state, "session_maker", None)
    if not isinstance(session_maker, async_sessionmaker):
        logger.error("match_worker_missing_session", run_id=run_id)
        return

    settings = getattr(state, "settings", None)
    async with session_maker() as session:
        try:
            await run_match(
                session,
                student_id=student_id,
                run_id=run_id,
                force_refresh=force_refresh,
                settings=settings,
            )
        except Exception:
            logger.exception("match_worker_failed", run_id=run_id)
            await session.rollback()
            run = await session.get(MatchRun, run_id)
            if run is not None and run.status in ("queued", "running"):
                run.status = "failed"
                run.error = "Match worker failed before completion."
                run.finished_at = utcnow()
                await session.commit()


@matches_router.post("/run", response_model=MatchRunAccepted, status_code=202)
async def start_match(
    request: Request,
    background_tasks: BackgroundTasks,
    student: Annotated[User, Depends(require_role("student"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    payload: MatchRunRequest | None = None,
) -> MatchRunAccepted:
    """Queue a match run and return 202 with its run id."""
    payload = payload or MatchRunRequest()

    if not payload.force_refresh:
        settings = get_app_settings(request)
        existing = await find_reusable_run(
            db,
            student.id,
            reuse_hours=settings.match_reuse_hours,
        )
        if existing is not None:
            return MatchRunAccepted(
                run_id=existing.id,
                status=cast(RunStatus, existing.status),
                reused=True,
            )

    run = await create_queued_run(db, student.id)
    background_tasks.add_task(
        _execute_match,
        request.app,
        run.id,
        student.id,
        force_refresh=payload.force_refresh,
    )
    return MatchRunAccepted(
        run_id=run.id,
        status="queued",
        reused=False,
    )


@matches_router.get("/runs/{run_id}", response_model=MatchRunOut)
async def get_match_run(
    run_id: str,
    student: Annotated[User, Depends(require_role("student"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> MatchRunOut:
    """Poll a match run and return its steps and bundles."""
    run = await get_run_for_student(db, run_id, student.id)
    if run is None:
        raise AppError(
            status_code=404,
            code="NOT_FOUND",
            message="Match run not found.",
        )

    bundles = await get_bundles_for_run(db, run.id)
    return MatchRunOut(
        run_id=run.id,
        status=cast(RunStatus, run.status),
        fallback=run.fallback,
        steps=run.steps or [],
        bundles=[to_bundle_result(row) for row in bundles],
        missing_info=await missing_info_for_run(db, run, student.id),
        error=run.error,
        latency_ms=run.latency_ms,
        created_at=run.created_at,
        finished_at=run.finished_at,
    )


@matches_router.get("/{bundle_id}", response_model=BundleResult)
async def get_match_bundle(
    bundle_id: str,
    student: Annotated[User, Depends(require_role("student"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> BundleResult:
    """Return one bundle owned by the current student."""
    bundle = await get_bundle_for_student(db, bundle_id, student.id)
    if bundle is None:
        raise AppError(
            status_code=404,
            code="NOT_FOUND",
            message="Match bundle not found.",
        )
    return to_bundle_result(bundle)
