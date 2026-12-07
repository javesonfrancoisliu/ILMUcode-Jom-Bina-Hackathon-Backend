import asyncio
import math
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

import httpx
import structlog

from app.features.geocode.schemas import GeocodeResultOut
from app.shared import AppError, Settings

logger = structlog.get_logger(__name__)

_CACHE_TTL_SECONDS = 900.0
_CACHE_MAX_ENTRIES = 256
_geocode_cache: OrderedDict[tuple[str, str], tuple[float, list[GeocodeResultOut]]] = OrderedDict()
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


def _parse_nominatim_item(item: object) -> GeocodeResultOut | None:
    if not isinstance(item, dict):
        return None
    display_name = item.get("display_name")
    lat_raw = item.get("lat")
    lon_raw = item.get("lon")
    if not isinstance(display_name, str) or not display_name.strip():
        return None
    try:
        lat = float(str(lat_raw))
        lng = float(str(lon_raw))
    except (TypeError, ValueError):
        return None
    if not (
        math.isfinite(lat)
        and math.isfinite(lng)
        and -90.0 <= lat <= 90.0
        and -180.0 <= lng <= 180.0
    ):
        return None
    address = item.get("address")
    address_map = address if isinstance(address, dict) else {}
    label = display_name.strip()[:255]
    area = _extract_area(address_map, label)
    public_address = _extract_public_address(address_map, label) or area
    return GeocodeResultOut(
        label=label,
        area=area,
        public_address=public_address,
        lat=lat,
        lng=lng,
    )


def _parse_nominatim_items(payload: object) -> list[GeocodeResultOut]:
    if not isinstance(payload, list):
        raise ValueError("Nominatim response is not a list")
    results: list[GeocodeResultOut] = []
    for item in payload:
        parsed = _parse_nominatim_item(item)
        if parsed is not None:
            results.append(parsed)
    return results


def _parse_nominatim_reverse(payload: object) -> list[GeocodeResultOut]:
    if not isinstance(payload, dict):
        raise ValueError("Nominatim reverse response is not an object")
    if "error" in payload:
        return []
    parsed = _parse_nominatim_item(payload)
    return [parsed] if parsed is not None else []


def _geocode_unavailable_error() -> AppError:
    return AppError(
        status_code=503,
        code="GEOCODING_UNAVAILABLE",
        message=(
            "Location lookup is temporarily unavailable. "
            "Enter coordinates or pick a nearby campus."
        ),
    )


def _validated_https_url(base_url: str, path: str) -> str:
    cleaned = base_url.strip().rstrip("/")
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise _geocode_unavailable_error()
    return f"{cleaned}{path}"


def _parse_photon_items(
    payload: object,
    *,
    restrict_malaysia_bounds: bool = True,
) -> list[GeocodeResultOut]:
    if not isinstance(payload, dict):
        raise ValueError("Photon response is not an object")
    features = payload.get("features")
    if not isinstance(features, list):
        raise ValueError("Photon features is not a list")
    results: list[GeocodeResultOut] = []
    for feature in features:
        if not isinstance(feature, dict):
            continue
        geometry = feature.get("geometry")
        properties = feature.get("properties")
        if not isinstance(geometry, dict) or not isinstance(properties, dict):
            continue
        country_code = properties.get("countrycode")
        if (
            restrict_malaysia_bounds
            and isinstance(country_code, str)
            and country_code.strip().upper() not in {"", "MY"}
        ):
            continue
        coords = geometry.get("coordinates")
        if not isinstance(coords, list) or len(coords) < 2:
            continue
        try:
            lng = float(str(coords[0]))
            lat = float(str(coords[1]))
        except (TypeError, ValueError):
            continue
        in_bounds = (
            0.8 <= lat <= 7.5 and 99.5 <= lng <= 119.5
            if restrict_malaysia_bounds
            else -90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0
        )
        if not (math.isfinite(lat) and math.isfinite(lng) and in_bounds):
            continue
        area = _first_non_empty(
            properties, ("district", "city", "county", "state", "name"), "Malaysia"
        )[:120]
        street_parts = [
            str(properties[key]).strip()
            for key in ("name", "street", "housenumber")
            if isinstance(properties.get(key), str) and str(properties[key]).strip()
        ]
        public_address = ", ".join(dict.fromkeys(street_parts))[:255] or area
        label_parts = [
            str(properties[key]).strip()
            for key in ("name", "street", "city", "state", "country")
            if isinstance(properties.get(key), str) and str(properties[key]).strip()
        ]
        label = ", ".join(dict.fromkeys(label_parts))[:255] or public_address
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


def _first_non_empty(data: dict[str, object], keys: tuple[str, ...], fallback: str) -> str:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return fallback


async def _fetch_upstream_json(
    url: str,
    *,
    params: dict[str, str],
    user_agent: str,
    timeout_seconds: float,
) -> object:
    async with _build_async_client(timeout_seconds) as client:
        response = await client.get(
            url,
            params=params,
            headers={
                "User-Agent": user_agent,
                "Accept": "application/json",
            },
        )
    if response.status_code != 200:
        raise httpx.HTTPStatusError(
            f"HTTP {response.status_code}",
            request=response.request,
            response=response,
        )
    return response.json()


async def _fetch_nominatim(settings: Settings, query: str, limit: int) -> list[GeocodeResultOut]:
    url = _validated_https_url(settings.nominatim_base_url, "/search")
    payload = await _fetch_upstream_json(
        url,
        params={
            "q": query,
            "format": "jsonv2",
            "addressdetails": "1",
            "countrycodes": "my",
            "limit": str(limit),
        },
        user_agent=settings.nominatim_user_agent,
        timeout_seconds=settings.nominatim_timeout_seconds,
    )
    return _parse_nominatim_items(payload)


async def _fetch_photon(settings: Settings, query: str, limit: int) -> list[GeocodeResultOut]:
    url = _validated_https_url(settings.photon_base_url, "/api")
    payload = await _fetch_upstream_json(
        url,
        params={
            "q": query,
            "lang": "en",
            "limit": str(limit),
            "bbox": "99.5,0.8,119.5,7.5",
        },
        user_agent=settings.nominatim_user_agent,
        timeout_seconds=settings.nominatim_timeout_seconds,
    )
    return _parse_photon_items(payload)


async def _fetch_nominatim_reverse(
    settings: Settings, lat: float, lng: float
) -> list[GeocodeResultOut]:
    url = _validated_https_url(settings.nominatim_base_url, "/reverse")
    payload = await _fetch_upstream_json(
        url,
        params={
            "lat": f"{lat:.6f}",
            "lon": f"{lng:.6f}",
            "format": "jsonv2",
            "addressdetails": "1",
            "zoom": "18",
        },
        user_agent=settings.nominatim_user_agent,
        timeout_seconds=settings.nominatim_timeout_seconds,
    )
    return _parse_nominatim_reverse(payload)


async def _fetch_photon_reverse(
    settings: Settings, lat: float, lng: float
) -> list[GeocodeResultOut]:
    url = _validated_https_url(settings.photon_base_url, "/reverse")
    payload = await _fetch_upstream_json(
        url,
        params={
            "lat": f"{lat:.6f}",
            "lon": f"{lng:.6f}",
            "lang": "en",
        },
        user_agent=settings.nominatim_user_agent,
        timeout_seconds=settings.nominatim_timeout_seconds,
    )
    return _parse_photon_items(payload, restrict_malaysia_bounds=False)


def _get_fresh_cached(cache_key: tuple[str, str]) -> list[GeocodeResultOut] | None:
    cached = _geocode_cache.get(cache_key)
    if cached is not None and (time.monotonic() - cached[0]) < _CACHE_TTL_SECONDS:
        _geocode_cache.move_to_end(cache_key)
        return cached[1]
    return None


def _store_cached(cache_key: tuple[str, str], results: list[GeocodeResultOut]) -> None:
    _geocode_cache[cache_key] = (time.monotonic(), results)
    _geocode_cache.move_to_end(cache_key)
    while len(_geocode_cache) > _CACHE_MAX_ENTRIES:
        _geocode_cache.popitem(last=False)


async def _run_with_fallback(
    settings: Settings,
    *,
    cache_key: tuple[str, str],
    log_tag: str,
    nominatim_call: Callable[[], Awaitable[list[GeocodeResultOut]]],
    photon_call: Callable[[], Awaitable[list[GeocodeResultOut]]],
) -> list[GeocodeResultOut]:
    global _last_request_monotonic
    fresh = _get_fresh_cached(cache_key)
    if fresh is not None:
        return fresh

    _validated_https_url(settings.nominatim_base_url, "/search")

    async with _throttle_lock:
        fresh = _get_fresh_cached(cache_key)
        if fresh is not None:
            return fresh

        cached = _geocode_cache.get(cache_key)
        now = time.monotonic()
        elapsed = now - _last_request_monotonic
        wait_seconds = settings.nominatim_min_interval_seconds - elapsed
        if wait_seconds > 0:
            await asyncio.sleep(wait_seconds)

        results: list[GeocodeResultOut] | None = None
        try:
            results = await nominatim_call()
            _last_request_monotonic = time.monotonic()
        except (httpx.HTTPError, ValueError) as exc:
            _last_request_monotonic = time.monotonic()
            status_code = (
                exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            )
            logger.warning(
                "geocode_lookup_failed",
                provider="nominatim",
                error=type(exc).__name__,
                status_code=status_code,
            )

        if results is None:
            try:
                results = await photon_call()
            except (httpx.HTTPError, ValueError, AppError) as exc:
                status_code = (
                    exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
                )
                logger.warning(
                    "geocode_fallback_failed",
                    provider="photon",
                    error=type(exc).__name__,
                    status_code=status_code,
                )

        if results is None:
            is_within_stale_ttl = (
                cached is not None
                and (time.monotonic() - cached[0]) < settings.geocode_stale_ttl_seconds
            )
            if cached is not None and is_within_stale_ttl:
                logger.warning("geocode_serving_stale_cache", query=log_tag[:60])
                return cached[1]
            raise _geocode_unavailable_error()

        _store_cached(cache_key, results)
        return results


async def search_malaysia_locations(
    settings: Settings,
    *,
    query: str,
    limit: int = 5,
) -> list[GeocodeResultOut]:
    cleaned_query = " ".join(query.split())
    if len(cleaned_query) < 3:
        raise AppError(
            status_code=422,
            code="VALIDATION_ERROR",
            message="Search query must contain at least 3 characters.",
        )

    return await _run_with_fallback(
        settings,
        cache_key=("search", f"{cleaned_query.lower()}:{limit}"),
        log_tag=cleaned_query,
        nominatim_call=lambda: _fetch_nominatim(settings, cleaned_query, limit),
        photon_call=lambda: _fetch_photon(settings, cleaned_query, limit),
    )


async def reverse_geocode_malaysia(
    settings: Settings,
    *,
    lat: float,
    lng: float,
) -> GeocodeResultOut:
    results = await _run_with_fallback(
        settings,
        cache_key=("reverse", f"{lat:.4f}:{lng:.4f}"),
        log_tag=f"rev:{lat:.4f},{lng:.4f}",
        nominatim_call=lambda: _fetch_nominatim_reverse(settings, lat, lng),
        photon_call=lambda: _fetch_photon_reverse(settings, lat, lng),
    )
    if not results:
        raise AppError(
            status_code=404,
            code="LOCATION_NOT_FOUND",
            message="No address matched your current coordinates. Enter area and street manually.",
        )
    return results[0]
