"""Kassa offline afrekenen: regels voor een verkoop die later binnenkomt.

Valt de verbinding weg, dan bewaart de kassa een contant- of pin-zonder-terminal-
verkoop op het apparaat (``static/js/kassa/wachtrij.js``) en stuurt hem later
door via het gewone afrekenpad, met dezelfde idempotency-key en het tijdstip van
afrekenen. Deze module bewaakt dat tijdstip en schrijft de ordernotitie.
Zie docs/features/kassa-offline-afrekenen.md.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from django.utils import timezone
from django.utils.translation import gettext

from core.models import Tenant

if TYPE_CHECKING:
    from orders.models import Order
    from payments.models import Payment

# Zo lang mag een offline verkoop onderweg zijn (gelijk aan de offline-toegang).
MAX_ONDERWEG = timedelta(days=7)
# Klokverschil tussen kassa-apparaat en server dat we nog accepteren.
MAX_KLOK_VOOR = timedelta(minutes=10)

_METHODE_TEKST = {"contant": "contant", "pin": "pin op los pinapparaat"}


class OfflineVerkoopGeweigerd(ValueError):
    """Een offline verkoop mag (zo) niet binnenkomen."""


def controleer_offline_tijdstip(
    tenant: Tenant, afgerekend_op: datetime, nu: datetime | None = None
) -> datetime:
    """Fail-closed: alleen met de gate aan en binnen het venster.

    Raises:
        OfflineVerkoopGeweigerd: gate uit, tijdstip te oud of te ver vooruit.
    """
    if not tenant.offline_kassa_enabled:
        raise OfflineVerkoopGeweigerd(gettext("Offline afrekenen staat uit voor deze bakkerij."))
    nu = nu or timezone.now()
    if afgerekend_op > nu + MAX_KLOK_VOOR:
        raise OfflineVerkoopGeweigerd(gettext("Het tijdstip van afrekenen ligt in de toekomst."))
    if afgerekend_op < nu - MAX_ONDERWEG:
        raise OfflineVerkoopGeweigerd(
            gettext("Deze offline verkoop is ouder dan zeven dagen en wordt niet meer geboekt.")
        )
    return afgerekend_op


def offline_notitie(afgerekend_op: datetime, method: str, nu: datetime | None = None) -> str:
    """Notitie op de order: wanneer offline afgerekend en wanneer binnengekomen."""
    nu = nu or timezone.now()
    afgerekend = timezone.localtime(afgerekend_op).strftime("%d-%m-%Y %H:%M")
    binnen = timezone.localtime(nu).strftime("%d-%m-%Y %H:%M")
    wijze = _METHODE_TEKST.get(method, method)
    return f"Offline afgerekend op {afgerekend} ({wijze}), doorgekomen op {binnen}."


def zet_offline_tijdstip(order: Order, payment: Payment, afgerekend_op: datetime) -> None:
    """Een offline verkoop telt op het moment van afrekenen, niet van doorkomen.

    ``completed_at`` bepaalt de boekhoud-dagomzet (geld-binnen-dag), ``order_date``
    de rapportage en ``paid_at`` het tijdvak van de kassatelling. Alle drie krijgen
    het echte moment, zodat een verkoop die pas een dag later doorkomt toch op de
    dag van afrekenen staat. Een dag die al geboekt is pakt de nachtrun op als
    nakomer (``orders.services.daily_revenue.genereer_nakomers``).
    """
    # audit: geen gebruikersactie - tijdstip van een offline verkoop, al gelogd bij afrekenen.
    order.completed_at = afgerekend_op
    order.order_date = afgerekend_op
    order.save(update_fields=["completed_at", "order_date", "updated_at"])
    payment.paid_at = afgerekend_op
    payment.save(update_fields=["paid_at", "updated_at"])
