"""Beheertaken die een beheersleutel nodig hebben (hardening na de koude audit, 11 dec 2026).

Web, de gewone workers en cron kennen ``CF_API_TOKEN`` niet meer. Wie de app kraakt, kan de
tunnel dus niet zelf omleggen. Deze taken lopen op queue ``beheer``; alleen de ``beheer-worker``
consumeert die queue en krijgt de Cloudflare-sleutels (``BEHEER_ENV_FILE``, zie
``scripts/deploy_compose_up.sh``).

Wie wel bij de broker kan, kan deze taak ook aanroepen. Daarom doet de taak alleen het smalle
werk: twee vaste hostnamen onder madeflow.nl, altijd naar de eigen installatie
(``CF_TUNNEL_SERVICE``). Een willekeurige ingress, een ander doel of een andere zone kan niet.
Daarnaast toetst de taak zelf in de database (koude blik 622a82a62, 12 dec 2026): toevoegen
alleen voor een bakkerij die bestaat, verwijderen alleen voor een bakkerij die weg is. Wie de
broker bereikt, kan zo geen live route (bv. ``ventoso``) uit de tunnel halen.

De uitkomst gaat in de gedeelde cache (``routes_uitkomst``), zodat de onboarding hem toont in
plaats van altijd "aangevraagd". Een fout logt als ERROR; de beveiligingsmelding telt die.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any

from celery import shared_task

logger = logging.getLogger(__name__)

QUEUE = "beheer"
ACTIES = ("toevoegen", "verwijderen")
# Eén DNS-label, zoals django's slugify hem maakt (zonder hoofdletters en underscores).
_SLUG = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,50}[a-z0-9])?$")
UITKOMST_GELDIG = 7 * 24 * 3600


def _uitkomst_sleutel(slug: str) -> str:
    return f"cloudflare_routes:{slug}"


def _zet_uitkomst(slug: str, actie: str, status: str, melding: str) -> None:
    from django.core.cache import cache

    cache.set(
        _uitkomst_sleutel(slug),
        {"actie": actie, "status": status, "melding": melding, "tijd": int(time.time())},
        UITKOMST_GELDIG,
    )


def routes_uitkomst(slug: str) -> dict[str, Any] | None:
    """Laatste uitkomst voor deze slug: status ``wacht``, ``ok``, ``fout`` of ``geweigerd``."""
    from django.core.cache import cache

    if not slug_is_geldig(slug):
        return None
    uitkomst: dict[str, Any] | None = cache.get(_uitkomst_sleutel(slug))
    return uitkomst


def _bakkerij_bestaat(slug: str) -> bool:
    from core.models import Tenant

    return Tenant.objects.filter(slug=slug).exists()


def slug_is_geldig(slug: str) -> bool:
    return bool(_SLUG.fullmatch(slug or ""))


@shared_task(name="platform_admin.tasks.cloudflare_routes_taak")  # type: ignore[untyped-decorator]
def cloudflare_routes_taak(actie: str, slug: str) -> str:
    """Voeg de staging-routes van een bakkerij toe of haal ze weg. Geeft de uitkomst als tekst."""
    if actie not in ACTIES:
        logger.warning("cloudflare_routes_taak: onbekende actie %r geweigerd", actie)
        return "geweigerd: onbekende actie"
    if not slug_is_geldig(slug):
        logger.warning("cloudflare_routes_taak: ongeldige slug %r geweigerd", slug)
        return "geweigerd: ongeldige slug"

    bestaat = _bakkerij_bestaat(slug)
    if (actie == "toevoegen") != bestaat:
        reden = "bakkerij bestaat niet" if actie == "toevoegen" else "bakkerij bestaat nog"
        logger.error("cloudflare_routes_taak: %s %s geweigerd, %s", actie, slug, reden)
        _zet_uitkomst(slug, actie, "geweigerd", reden)
        return f"geweigerd: {reden}"

    from .cloudflare import add_staging_routes, remove_staging_routes

    try:
        uitkomst = add_staging_routes(slug) if actie == "toevoegen" else remove_staging_routes(slug)
    except Exception as exc:  # noqa: BLE001 - de fout moet op het scherm, niet alleen in de log
        logger.exception("Cloudflare %s %s mislukt", actie, slug)
        _zet_uitkomst(slug, actie, "fout", f"{type(exc).__name__}: {exc}")
        return f"fout: {type(exc).__name__}"
    if uitkomst.success:
        logger.info("Cloudflare %s %s: %s", actie, slug, uitkomst.message)
    else:
        logger.error("Cloudflare %s %s mislukt: %s", actie, slug, uitkomst.message)
    _zet_uitkomst(slug, actie, "ok" if uitkomst.success else "fout", uitkomst.message)
    return uitkomst.message


def vraag_routes_aan(actie: str, slug: str) -> str:
    """Zet de taak klaar na de commit; geeft de melding voor het scherm."""
    from django.db import transaction

    if not slug_is_geldig(slug):
        return f"Cloudflare: geen routes, '{slug}' is geen geldige subdomeinnaam"

    def _zet_klaar() -> None:
        _zet_uitkomst(slug, actie, "wacht", "aangevraagd bij de beheer-worker")
        cloudflare_routes_taak.apply_async((actie, slug), queue=QUEUE)

    transaction.on_commit(_zet_klaar)
    woord = "aangevraagd" if actie == "toevoegen" else "verwijderen aangevraagd"
    return f"Cloudflare-routes {woord} voor {slug}.madeflow.nl (beheer-worker)"
