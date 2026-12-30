"""
Service for fetching and caching Google Reviews via the Places API.
"""

from __future__ import annotations

import logging
from typing import Any

import requests
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

# Hoe lang een geslaagde ophaal blijft staan. Zes uur, zodat een nieuwe review
# dezelfde dag op de homepage staat zonder Google onnodig te bevragen.
CACHE_TIMEOUT = 60 * 60 * 6

# Een foutantwoord bewaren we kort: anders werkt een hik bij Google een hele
# dag door als "geen reviews".
ERROR_CACHE_TIMEOUT = 60 * 5

REVIEWS_CACHE_PREFIX = "google_reviews"
SUMMARY_CACHE_PREFIX = "google_review_summary"


def reviews_cache_key(place_id: str, tenant_id: int | str = "") -> str:
    """Sleutel waaronder de losse reviews van dit place_id staan."""
    return f"{REVIEWS_CACHE_PREFIX}_{tenant_id}_{place_id}"


NIEUWSTE = "newest"
RELEVANTSTE = "most_relevant"
SORTERINGEN = (NIEUWSTE, RELEVANTSTE)


def summary_cache_key(place_id: str, tenant_id: int | str = "", sortering: str = NIEUWSTE) -> str:
    """Sleutel waaronder rating, aantal en reviews samen staan, per sortering.

    De nieuwste-sleutel is ongewijzigd, zodat bestaande caches blijven gelden.
    """
    basis = f"{SUMMARY_CACHE_PREFIX}_{tenant_id}_{place_id}"
    return basis if sortering == NIEUWSTE else f"{basis}_{sortering}"


def clear_review_caches(place_id: str, tenant_id: int | str = "") -> None:
    """Gooi beide review-caches van dit place_id weg.

    Waarheids-contract: na deze aanroep haalt de eerstvolgende fetch verse data
    bij Google. Zonder place_id valt er niets te legen en gebeurt er niets.

    Wie een sleutel zelf samenstelt loopt uit de pas met de schrijfkant; dat was
    precies de bug waardoor het legen niets deed. Sleutels komen daarom alleen
    uit de twee helpers hierboven.
    """
    # audit: geen gebruikersactie - cache-onderhoud; de instelling die dit
    # uitlokt wordt zelf al als settings_updated gelogd.
    if not place_id:
        return
    cache.delete(reviews_cache_key(place_id, tenant_id))
    for sortering in SORTERINGEN:
        cache.delete(summary_cache_key(place_id, tenant_id, sortering))


def fetch_google_reviews(place_id: str, tenant_id: int | str = "") -> list[dict[str, Any]]:
    """
    Fetch Google reviews for a given place ID.

    Uses the Google Places API (Details endpoint) to fetch reviews.
    Results are cached for 6 hours.

    Args:
        place_id: Google Maps Place ID

    Returns:
        List of review dicts with keys:
        - author_name: str
        - rating: int (1-5)
        - text: str
        - relative_time_description: str (e.g., "2 weken geleden")
    """
    if not place_id:
        return []

    api_key = getattr(settings, "GOOGLE_PLACES_API_KEY", "")
    if not api_key:
        logger.debug("GOOGLE_PLACES_API_KEY not configured, skipping reviews fetch")
        return []

    # Check cache first
    cache_key = reviews_cache_key(place_id, tenant_id)
    cached: list[dict[str, Any]] | None = cache.get(cache_key)
    if cached is not None:
        return cached

    # Fetch from Google Places API
    try:
        url = "https://maps.googleapis.com/maps/api/place/details/json"
        params = {
            "place_id": place_id,
            "fields": "reviews,rating,user_ratings_total",
            "key": api_key,
            "language": "nl",  # Dutch reviews preferred
            "reviews_sort": "newest",  # API default is most_relevant, geeft jaar-oude reviews
        }

        response = requests.get(url, params=params, timeout=10)
        response.raise_for_status()

        data = response.json()

        if data.get("status") != "OK":
            logger.warning(
                "Google Places API returned status %s for place_id %s",
                data.get("status"),
                place_id,
            )
            # Kort cachen: niet blijven hameren, maar ook geen dag lang leeg
            cache.set(cache_key, [], ERROR_CACHE_TIMEOUT)
            return []

        result = data.get("result", {})
        reviews = result.get("reviews", [])

        # Normalize review format
        normalized_reviews = [
            {
                "author_name": r.get("author_name", "Anoniem"),
                "rating": r.get("rating", 0),
                "text": r.get("text", ""),
                "relative_time_description": r.get("relative_time_description", ""),
            }
            for r in reviews
        ]

        # Cache the result
        cache.set(cache_key, normalized_reviews, CACHE_TIMEOUT)

        return normalized_reviews

    except Exception:
        logger.exception("Error fetching Google reviews for place_id %s", place_id)
        return []


def get_review_summary(
    place_id: str, tenant_id: int | str = "", sortering: str = NIEUWSTE
) -> dict[str, Any]:
    """
    Get summary info for Google reviews (rating and count).

    ``sortering`` is ``newest`` (standaard: een verse recensie staat vooraan) of
    ``most_relevant`` (Google's keuze; geeft vaker recensies met tekst, maar ook oudere,
    dus alleen voor een weergave zonder datum). Een onbekende waarde wordt ``newest``.

    Uses the Google Places API to fetch aggregate rating info.
    Results are cached for 6 hours.

    Args:
        place_id: Google Maps Place ID

    Returns:
        Dict with keys:
        - rating: float (e.g., 4.8)
        - review_count: int
        - reviews: list of review dicts
    """
    if not place_id:
        return {"rating": 0, "review_count": 0, "reviews": []}

    api_key = getattr(settings, "GOOGLE_PLACES_API_KEY", "")
    if not api_key:
        return {"rating": 0, "review_count": 0, "reviews": []}

    if sortering not in SORTERINGEN:
        sortering = NIEUWSTE
    # Check cache first
    cache_key = summary_cache_key(place_id, tenant_id, sortering)
    cached: dict[str, Any] | None = cache.get(cache_key)
    if cached is not None:
        return cached

    # Fetch from Google Places API
    try:
        url = "https://maps.googleapis.com/maps/api/place/details/json"
        params = {
            "place_id": place_id,
            "fields": "reviews,rating,user_ratings_total",
            "key": api_key,
            "language": "nl",
            "reviews_sort": sortering,
        }

        response = requests.get(url, params=params, timeout=10)
        response.raise_for_status()

        data = response.json()

        if data.get("status") != "OK":
            logger.warning(
                "Google Places API returned status %s for place_id %s",
                data.get("status"),
                place_id,
            )
            result = {"rating": 0, "review_count": 0, "reviews": []}
            cache.set(cache_key, result, ERROR_CACHE_TIMEOUT)
            return result

        api_result = data.get("result", {})
        rating = api_result.get("rating", 0)
        review_count = api_result.get("user_ratings_total", 0)
        reviews = api_result.get("reviews", [])

        # Normalize reviews
        normalized_reviews = [
            {
                "author_name": r.get("author_name", "Anoniem"),
                "rating": r.get("rating", 0),
                "text": r.get("text", ""),
                "relative_time_description": r.get("relative_time_description", ""),
            }
            for r in reviews
        ]

        result = {
            "rating": rating,
            "review_count": review_count,
            "reviews": normalized_reviews,
        }

        cache.set(cache_key, result, CACHE_TIMEOUT)
        return result

    except Exception:
        logger.exception("Error fetching Google review summary for place_id %s", place_id)
        return {"rating": 0, "review_count": 0, "reviews": []}
