"""Elke route met een token in het pad valt onder de redactielijst.

BakteamROOD okt 2026 (BTR-2026-0103): 16 routes met een geheim in het pad
(login-, activatie-, bevestigings- en betaallinks) ontbraken in de redactie van
Sentry, de serverlogs, de browser-telemetrie en Caddy. Deze test loopt alle
urlconfs af: een route met een converter die "token" heet of een uuid is, moet
onder een prefix uit ``core.sentry_filter.REDACTED_TOKEN_PREFIXES`` vallen of hier
met reden zijn uitgezonderd. De JS- en Caddy-lijst volgen via de pariteitstests
(``core/tests_telemetry_scrub.py``, ``tests/test_gift_gateway_config.py``).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from django.test import SimpleTestCase
from django.urls import URLPattern, URLResolver, get_resolver
from django.urls.converters import UUIDConverter

from core.sentry_filter import REDACTED_TOKEN_PREFIXES

URLCONFS = (
    "bakery_backoffice.urls",
    "shop.urls",
    "kassa.urls",
    "bakery_backoffice.urls_landing",
)

# Bewust niet geredigeerd, met reden. Liever een prefix toevoegen dan hier een regel.
# (/api/orders/ stond hier; sinds de koude blik van 22 okt wordt hij wel geredigeerd,
# alleen niet als geheim pad voor de Sentry-frame-vars.)
UITGEZONDERD: dict[str, str] = {}


def _routes(
    patterns: list[Any], prefix: str, converters: dict[str, Any]
) -> Iterator[tuple[str, dict[str, Any]]]:
    for entry in patterns:
        merged = {**converters, **(getattr(entry.pattern, "converters", None) or {})}
        if isinstance(entry, URLResolver):
            yield from _routes(entry.url_patterns, prefix + str(entry.pattern), merged)
        elif isinstance(entry, URLPattern):
            yield prefix + str(entry.pattern), merged


def _draagt_token(converters: dict[str, Any]) -> bool:
    return any(
        "token" in name.lower() or isinstance(conv, UUIDConverter)
        for name, conv in converters.items()
    )


def _ongeredigeerde_tokenroutes(prefixes: tuple[str, ...]) -> list[str]:
    open_routes: list[str] = []
    for urlconf in URLCONFS:
        for route, converters in _routes(get_resolver(urlconf).url_patterns, "/", {}):
            if not _draagt_token(converters):
                continue
            vast_deel = route.split("<", 1)[0]
            if any(p in vast_deel for p in (*prefixes, *UITGEZONDERD)):
                continue
            open_routes.append(f"{urlconf} {route}")
    return open_routes


class TokenRouteRedactionTests(SimpleTestCase):
    def test_elke_tokenroute_wordt_geredigeerd(self) -> None:
        self.assertEqual(
            _ongeredigeerde_tokenroutes(REDACTED_TOKEN_PREFIXES),
            [],
            "Route met een token in het pad zonder redactie: voeg de prefix toe aan "
            "REDACTED_TOKEN_PREFIXES (core/sentry_filter.py), telemetry-scrub.js en de "
            "Caddyfile, of zonder hem met reden uit in UITGEZONDERD.",
        )

    def test_test_vangt_een_ontbrekende_prefix(self) -> None:
        """Zelftest: zonder de bevestigingsprefix wordt de route gevonden."""
        zonder = tuple(p for p in REDACTED_TOKEN_PREFIXES if p != "/bevestiging/")
        self.assertIn(
            "shop.urls /bevestiging/<str:tracking_token>/",
            _ongeredigeerde_tokenroutes(zonder),
        )
