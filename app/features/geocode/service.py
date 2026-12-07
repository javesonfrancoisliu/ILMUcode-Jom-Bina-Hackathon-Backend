import asyncio
import math
import time
from collections import OrderedDict
from urllib.parse import urlsplit

import httpx
import structlog

from app.features.geocode.schemas import GeocodeResultOut
from app.shared import AppError, Settings

logger = structlog.get_logger(__name__)

_CACHE_TTL_SECONDS = 900.0
_CACHE_MAX_ENTRIES = 256
_geocode_cache: OrderedDict[tuple[str, int], tuple[float, list[GeocodeResultOut]]] = OrderedDict()
_throttle_lock = asyncio.Lock()
_last_request_monotonic = 0.0


def clear_geocode_cache() -> None:
    global _last_request_monotonic
    _geocode_cache.clear()
    _last_request_monotonic = 0.0


def _build_async_client(timeout_seconds: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout_seconds)


def _extract_area(address: dict[str, object], display_name: str) -> str:
    for key in ("suburb", "neighbourhood", "city_district", "town", "city", "county", "state"):
        raw = address.get(key)
        if isinstance(raw, str) and raw.strip():
            return raw.strip()[:120]
    first = display_name.split(",", 1)[0].strip()
    return (first or "Malaysia")[:120]


def _extract_public_address(address: dict[str, object], display_name: str) -> str:
    parts: list[str] = []
    for key in ("building", "amenity", "house_number", "road"):
        raw = address.get(key)
        if isinstance(raw, str) and raw.strip():
            cleaned = raw.strip()
            if cleaned not in parts:
                parts.append(cleaned)
    if parts:
        return ", ".join(parts)[:255]
    segments = [segment.strip() for segment in display_name.split(",") if segment.strip()]
    return ", ".join(segments[:2])[:255]


def _parse_nominatim_items(payload: object) -> list[GeocodeResultOut]:
    if not isinstance(payload, list):
        raise ValueError("Nominatim response is not a list")
    results: list[GeocodeResultOut] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        display_name = item.get("display_name")
        lat_raw = item.get("lat")
        lon_raw = item.get("lon")
        if not isinstance(display_name, str) or not display_name.strip():
            continue
        try:
            lat = float(str(lat_raw))
            lng = float(str(lon_raw))
        except (TypeError, ValueError):
            continue
        if not (
            math.isfinite(lat)
            and math.isfinite(lng)
            and -90.0 <= lat <= 90.0
            and -180.0 <= lng <= 180.0
        ):
            continue
        address = item.get("address")
        address_map = address if isinstance(address, dict) else {}
        label = display_name.strip()[:255]
        area = _extract_area(address_map, label)
        public_address = _extract_public_address(address_map, label) or area
        results.append(
            GeocodeResultOut(
                label=label,
                area=area,
                public_address=public_address,
                lat=lat,
                lng=lng,
            )
        )
    return results


def _geocode_unavailable_error() -> AppError:
    return AppError(
        status_code=503,
        code="GEOCODING_UNAVAILABLE",
        message=(
            "Location lookup is temporarily unavailable. "
            "Enter coordinates or pick a nearby campus."
        ),
    )


def _validated_nominatim_search_url(base_url: str) -> str:
    cleaned = base_url.strip().rstrip("/")
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise _geocode_unavailable_error()
    return f"{cleaned}/search"


async def search_malaysia_locations(
    settings: Settings,
    *,
    query: str,
    limit: int = 5,
) -> list[GeocodeResultOut]:
    global _last_request_monotonic
    cleaned_query = " ".join(query.split())
    if len(cleaned_query) < 3:
        raise AppError(
            status_code=422,
            code="VALIDATION_ERROR",
            message="Search query must contain at least 3 characters.",
        )

    cache_key = (cleaned_query.lower(), limit)
    now = time.monotonic()
    cached = _geocode_cache.get(cache_key)
    if cached is not None and (now - cached[0]) < _CACHE_TTL_SECONDS:
        _geocode_cache.move_to_end(cache_key)
        return cached[1]

    search_url = _validated_nominatim_search_url(settings.nominatim_base_url)

    async with _throttle_lock:
        now = time.monotonic()
        cached = _geocode_cache.get(cache_key)
        if cached is not None and (now - cached[0]) < _CACHE_TTL_SECONDS:
            _geocode_cache.move_to_end(cache_key)
            return cached[1]

        elapsed = now - _last_request_monotonic
        wait_seconds = settings.nominatim_min_interval_seconds - elapsed
        if wait_seconds > 0:
            await asyncio.sleep(wait_seconds)

        try:
            async with _build_async_client(settings.nominatim_timeout_seconds) as client:
                response = await client.get(
                    search_url,
                    params={
                        "q": cleaned_query,
                        "format": "jsonv2",
                        "addressdetails": "1",
                        "countrycodes": "my",
                        "limit": str(limit),
                    },
                    headers={
                        "User-Agent": settings.nominatim_user_agent,
                        "Accept": "application/json",
                    },
                )
            _last_request_monotonic = time.monotonic()
            if response.status_code != 200:
                raise httpx.HTTPStatusError(
                    f"HTTP {response.status_code}",
                    request=response.request,
                    response=response,
                )
            results = _parse_nominatim_items(response.json())
        except (httpx.HTTPError, ValueError) as exc:
            _last_request_monotonic = time.monotonic()
            logger.warning("geocode_lookup_failed", error=type(exc).__name__)
            raise _geocode_unavailable_error() from exc

        _geocode_cache[cache_key] = (time.monotonic(), results)
        _geocode_cache.move_to_end(cache_key)
        while len(_geocode_cache) > _CACHE_MAX_ENTRIES:
            _geocode_cache.popitem(last=False)
        return results
