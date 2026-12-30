"""Nachtelijke melding: bestellingen en facturen zonder plek in de boekhouding.

Eén open melding per bakkerij, bijgewerkt per run en gesloten zodra de lijst leeg
is. Mislukt de controle zelf, dan komt er een eigen melding: nooit stilte. De
telling komt uit ``accounting_home_check.due_findings``; de lijst erachter staat
op ``/orders/rapportage/zonder-boeking/``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.models import Tenant

ALERT_MISSING = "accounting_home_missing"
ALERT_CHECK_FAILED = "accounting_home_check_failed"
LIST_URL = "/orders/rapportage/zonder-boeking/"
# Wat op een boeking in het pakket wacht; hier valt niets te kiezen bij een bestelling.
WAITS_FOR_PACKAGE = ("invoice_not_booked", "minus_without_plus")
NEEDS_CHOICE = ("paid_without_home", "completed_without_settlement")


def _set_alert(
    tenant: Tenant, alert_type: str, title: str, message: str, link: str = LIST_URL
) -> None:
    """Zet of sluit de ene open melding van dit type; een lege titel sluit hem."""
    from alerts.models import Alert

    existing = Alert.objects.filter(tenant=tenant, alert_type=alert_type, is_read=False).first()
    if not title:
        if existing:
            existing.is_read = True
            existing.save(update_fields=["is_read"])
        return
    if existing:
        existing.title = title
        existing.message = message
        existing.link = link
        existing.save(update_fields=["title", "message", "link"])
        return
    Alert.objects.create(
        tenant=tenant, alert_type=alert_type, title=title, message=message, link=link
    )


def _advice(keys: set[str], broken: bool) -> str:
    """Wat de bakker doet, per soort die op de lijst staat (3 dec 2026).

    Voorheen stond er altijd "kies hoe hij is afgerekend", ook bij facturen en bij een kapotte
    koppeling.
    """
    parts = []
    waits = bool(keys.intersection(WAITS_FOR_PACKAGE))
    if waits and broken:
        parts.append(
            "De koppeling met je boekhoudpakket werkt niet: koppel eerst opnieuw via "
            "Instellingen > Boekhouding. Kijk daarna of de facturen zijn geboekt."
        )
    elif waits:
        parts.append("Open de lijst en kijk bij de factuur waarom hij niet is geboekt.")
    if keys.intersection(NEEDS_CHOICE):
        parts.append("Open de lijst en kies per bestelling hoe hij is afgerekend.")
    if keys.difference(WAITS_FOR_PACKAGE, NEEDS_CHOICE):
        parts.append("Open de lijst en bekijk de gesplitste bestellingen met een eigen factuur.")
    return " ".join(parts)


def report_home_findings(tenant: Tenant, today: date) -> tuple[int, Decimal]:
    """Tel wat vandaag een thuis had moeten hebben en werk de melding bij."""
    # audit: geen gebruikersactie - nachtelijke controle, schrijft alleen de melding
    from django.urls import reverse

    from orders.services.accounting_connection_notice import is_broken
    from orders.services.accounting_home_check import due_findings

    found = [(f, f.count()) for f in due_findings(tenant, today)]
    count = sum(n for _f, n in found)
    amount = sum((Decimal(f.total()) for f, n in found if n), Decimal("0"))
    title = message = ""
    link = LIST_URL
    if count:
        keys = {f.key for f, n in found if n}
        broken = is_broken(tenant)
        noun = "bestelling of factuur" if count == 1 else "bestellingen en facturen"
        if keys == {"invoice_not_booked"}:
            noun = "factuur" if count == 1 else "facturen"
        title = f"{count} {noun} zonder boeking"
        if broken and keys.issubset(WAITS_FOR_PACKAGE):
            title += ": koppel eerst opnieuw"
            link = reverse("core:settings_tab", kwargs={"tab": "boekhouding"})
        parts = "; ".join(f"{n}x {f.label.lower()}" for f, n in found if n)
        euros = f"{amount:.2f}".replace(".", ",")
        message = f"{_advice(keys, broken)}\nSamen € {euros}. {parts}."
    _set_alert(tenant, ALERT_MISSING, title, message, link)
    _set_alert(tenant, ALERT_CHECK_FAILED, "", "")
    return count, amount


def report_check_failed(tenant: Tenant) -> None:
    """De controle zelf is mislukt: meld dat, zodat een lege bel geen "alles goed" is."""
    # audit: geen gebruikersactie - nachtelijke controle, schrijft alleen de melding
    _set_alert(
        tenant,
        ALERT_CHECK_FAILED,
        "Controle op boekingen is niet gelukt",
        "De nachtelijke controle of elke bestelling een boeking heeft, kon niet "
        "draaien. De lijst kan onvolledig zijn. Neem contact op met MadeFlow.",
    )
