"""Volgstappen van een post-bestelling voor de klant (docs/features/verzendkoppeling.md).

Vier stappen als tekst: Besteld, Ingepakt, Onderweg, Bezorgd. Bepaald uit de
orderstatus, ``Order.ingepakt_op`` en de heen-zending; Ingepakt komt alleen van de bakker
(dezelfde bron als de backoffice en de ingepakt-mail), een label alleen zegt dat niet. Fail-closed: bij twijfel minder tonen, nooit een
stap "Bezorgd" verzinnen. Alleen ``https://``-volglinks gaan naar buiten.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from django.utils.translation import pgettext

STAPPEN = ("besteld", "ingepakt", "onderweg", "bezorgd")


def _stap_labels() -> tuple[str, ...]:
    """Staplabels in de actieve taal (81T007); de sleutels in `STAPPEN` blijven vast."""
    return (
        pgettext("verzendstap", "Besteld"),
        pgettext("verzendstap", "Ingepakt"),
        pgettext("verzendstap", "Onderweg"),
        pgettext("verzendstap", "Bezorgd"),
    )


_ZENDING_STAP = {"onderweg": 2, "bezorgd": 3}
_ORDER_STAP = {"processing": 0, "ready_shipping": 2, "completed": 3}


@dataclass(frozen=True)
class Volgstand:
    stappen: list[dict[str, Any]] = field(default_factory=list)
    soort: str = ""
    track_trace_code: str = ""
    track_trace_url: str = ""


def _veilige_url(url: str | None) -> str:
    return url if url and url.startswith("https://") else ""


def volgstappen(order: Any) -> Volgstand | None:
    """De stappen voor een post-order, of ``None`` (afhalen, gewoon bezorgen, geannuleerd)."""
    # audit: geen gebruikersactie - readonly weergave voor de klant
    if order.fulfilment_type != "delivery" or not order.shipping_method:
        return None
    if order.status not in _ORDER_STAP:
        return None
    from integrations.models import Zending

    # Lookup via de order (tenant van de order), nooit een losse zending.
    zending = Zending.objects.filter(
        tenant_id=order.tenant_id, order=order, richting="heen"
    ).first()
    huidig = max(
        _ORDER_STAP[order.status],
        1 if getattr(order, "ingepakt_op", None) else 0,
        _ZENDING_STAP.get(zending.status, 0) if zending else 0,
    )
    stappen = [
        {
            "sleutel": sleutel,
            "label": label,
            "klaar": i < huidig or huidig == 3,
            "huidig": i == huidig,
        }
        for i, (sleutel, label) in enumerate(zip(STAPPEN, _stap_labels(), strict=True))
    ]
    code = order.track_trace_code or (zending.barcode if zending else "") or ""
    url = order.track_trace_url or (zending.track_url if zending else "")
    return Volgstand(
        stappen=stappen,
        soort="brievenbuspakje" if order.shipping_method == "brievenbuspakje" else "pakket",
        track_trace_code=code if huidig >= 2 else "",
        track_trace_url=_veilige_url(url) if huidig >= 2 else "",
    )
