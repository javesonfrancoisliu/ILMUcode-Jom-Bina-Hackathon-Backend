from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from app.features.auth import require_role
from app.features.geocode.schemas import GeocodeResultOut
from app.features.geocode.service import reverse_geocode_malaysia, search_malaysia_locations
from app.shared import User, get_app_settings

geocode_router = APIRouter(tags=["geocode"])


@geocode_router.get("/geocode/search", response_model=list[GeocodeResultOut])
async def search_geocode_route(
    request: Request,
    _current_user: Annotated[User, Depends(require_role("agent", "admin"))],
    q: Annotated[str, Query(min_length=3, max_length=160)],
    limit: Annotated[int, Query(ge=1, le=8)] = 5,
) -> list[GeocodeResultOut]:
    settings = get_app_settings(request)
    return await search_malaysia_locations(settings, query=q, limit=limit)


@geocode_router.get("/geocode/reverse", response_model=GeocodeResultOut)
async def reverse_geocode_route(
    request: Request,
    _current_user: Annotated[User, Depends(require_role("agent", "admin"))],
    lat: Annotated[float, Query(ge=-90.0, le=90.0)],
    lng: Annotated[float, Query(ge=-180.0, le=180.0)],
) -> GeocodeResultOut:
    settings = get_app_settings(request)
    return await reverse_geocode_malaysia(settings, lat=lat, lng=lng)
