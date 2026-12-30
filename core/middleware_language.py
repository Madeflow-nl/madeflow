"""Taalcontext vóór vroege tenantresponses, zonder gebruiker of profiel te lezen."""

from __future__ import annotations

from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.utils import translation
from django.utils.cache import add_never_cache_headers, patch_vary_headers
from django.utils.translation.trans_real import parse_accept_lang_header

from core.language_policy import resolve_interactive_language
from core.language_profiles import profile_language


def _browser_languages(header: str) -> tuple[str, ...]:
    """Django begrenst en valideert de header; alleen positieve voorkeuren tellen."""
    return tuple(
        language.split("-", 1)[0]
        for language, quality in parse_accept_lang_header(header)
        if quality > 0
    )


class GuestLanguageMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        language = resolve_interactive_language(
            getattr(request, "tenant", None),
            request.COOKIES.get(settings.LANGUAGE_COOKIE_NAME),
            *_browser_languages(request.headers.get("Accept-Language", "")),
        )
        request.LANGUAGE_CODE = language
        with translation.override(language):
            response = self.get_response(request)
        # Een latere profielcontext kan de requesttaal bijstellen; de thread is al hersteld.
        # Een historische PDF of mailpreview mag zelf een expliciete documenttaal opgeven.
        response.headers.setdefault("Content-Language", request.LANGUAGE_CODE)
        if response.get("Content-Type", "").split(";", 1)[0].lower() == "text/html":
            patch_vary_headers(response, ("Cookie", "Accept-Language"))
            if getattr(request, "_language_profile_response", False):
                add_never_cache_headers(response)
        return response


class ProfileLanguageMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        # Vóór de view vastleggen: uitloggen maakt eerder gerenderde privécopy niet publiek.
        request._language_profile_response = request.user.is_authenticated  # type: ignore[attr-defined]
        request.LANGUAGE_CODE = profile_language(request)
        with translation.override(request.LANGUAGE_CODE):
            return self.get_response(request)
