"""Context voor de kaart "Herroeping" op de orderdetail (docs/features/herroeping.md).

Los van ``order_detail.py`` (al 670 regels). Leest alleen.
"""

from __future__ import annotations

from typing import Any

from django.utils import timezone
from django.utils.formats import date_format

from orders.models import Herroeping
from orders.services.herroeping import ontvangen_tekst
from orders.services.herroeping_verwerken import geld_binnen, kan_annuleren, terug_te_betalen


def herroeping_kaarten(tenant: Any, order: Any) -> list[dict[str, Any]]:
    """Per herroeping de kaartdata, nieuwste eerst; leeg als er geen herroeping is."""
    # audit: geen gebruikersactie - readonly context voor de orderdetail
    if not order.shipping_method:
        return []
    herroepingen = (
        Herroeping.objects.for_tenant(tenant)
        .filter(order=order)
        .select_related("order", "verwerkt_door", "retour")
        .order_by("-ontvangen_op")
    )
    betaald = geld_binnen(order)
    return [
        {
            "geld_binnen": betaald,
            "herroeping": h,
            "ontvangen": ontvangen_tekst(h),
            "regels": terug_te_betalen(h),
            "kan_annuleren": h.verwerkt_op is None and kan_annuleren(h),
            "verwerkt_tekst": _verwerkt_tekst(h),
            "deel_instructie": h.verwerkt_op is None
            and h.voor_verzending
            and not h.hele_bestelling,
        }
        for h in herroepingen
    ]


def _verwerkt_tekst(h: Herroeping) -> str:
    """Hele zin, zodat de template hem niet in stukken knipt ("door jan ." op de server)."""
    if h.verwerkt_op is None:
        return ""
    moment = date_format(timezone.localtime(h.verwerkt_op), "j F Y \\o\\m H:i")
    door = h.verwerkt_door
    if door is None:
        return f"Verwerkt op {moment}."
    return f"Verwerkt op {moment} door {door.first_name or door.username}."
