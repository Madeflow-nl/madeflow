"""Het statuswoord dat de klant ziet, los van het bakkerswoord.

De backoffice zegt "In behandeling" (`Order.display_status`); de klant heeft daar
niets aan. Hij wil weten wat hij nog kan doen: wijzigen, ophalen, of niets meer
(PLAN_HERHAALBESTELLING_BEGRIJPELIJK stap 0, woordenset in
`docs/features/herhaalde-bestellingen.md`). Deze module leest alleen.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext, gettext_noop, pgettext

from core.constants import (
    ORDER_STATUS_CANCELLED,
    ORDER_STATUS_COMPLETED,
    ORDER_STATUS_FAILED,
    ORDER_STATUS_PENDING,
    ORDER_STATUS_PROCESSING,
    ORDER_STATUS_READY_PICKUP,
    ORDER_STATUS_READY_SHIPPING,
    ORDER_STATUS_REFUNDED,
)

if TYPE_CHECKING:
    from orders.models import Order

# Agendawoorden van een geplande levering (NL-bron); `_agenda_rij.html` vertaalt bij tonen (61T005).
GEPLAND = gettext_noop("Gepland")
OVERGESLAGEN = gettext_noop("Overgeslagen")
GEPAUZEERD = gettext_noop("Gepauzeerd")
GESLOTEN = gettext_noop("Bakkerij dicht")
ALLEEN_DEZE_KEER = gettext_noop("Alleen deze keer anders")
SAMENGEVOEGD = gettext_noop("Samengevoegd")

# NL-bron; `klant_statuslabel` vertaalt bij het lezen naar de actieve taal (81T007).
_VASTE_LABELS: dict[str, str] = {
    ORDER_STATUS_PENDING: gettext_noop("Wacht op betaling"),
    ORDER_STATUS_READY_PICKUP: gettext_noop("Klaar om op te halen"),
    ORDER_STATUS_READY_SHIPPING: gettext_noop("Klaar voor bezorging"),
    ORDER_STATUS_CANCELLED: gettext_noop("Geannuleerd"),
    ORDER_STATUS_REFUNDED: gettext_noop("Terugbetaald"),
    ORDER_STATUS_FAILED: gettext_noop("Betaling mislukt"),
}

#: Moment per taal; NL blijft `moment_tekst` ("vr 9 okt 12:00").
_MOMENT_FORMAAT = {"en": "D j M H:i", "de": "D j. M H:i", "fr": "D j b H:i"}


def moment_tekst(moment: datetime) -> str:
    """Moment als "vr 9 okt 12:00", in de lokale tijd van de bakkerij."""
    with translation.override("nl"):
        return str(date_format(timezone.localtime(moment), "D j b H:i"))


def moment_tekst_taal(moment: datetime) -> str:
    """Moment in de actieve taal (EN "Fri 9 Oct 12:00"); NL en mails: `moment_tekst`."""
    formaat = _MOMENT_FORMAAT.get(translation.get_language() or "nl")
    if formaat is None:
        return moment_tekst(moment)
    return str(date_format(timezone.localtime(moment), formaat))


#: "Nog niet berekend": `klant_statuslabel` rekent de deadline dan zelf uit.
_ZELF = object()


def klant_statuslabel(
    order: Order, now: datetime | None = None, *, wijzigen_tot: Any = _ZELF
) -> str:
    """Wat de klant ziet als status van deze bestelling.

    Contract: tabel in PLAN_HERHAALBESTELLING_BEGRIJPELIJK stap 0. Een lopende
    bestelling (processing) toont tot wanneer hij nog kan wijzigen; de grens is
    `levering.wijzigen_tot_voor` (strengste van bakkerij en klant). Na die grens
    "Ligt vast". Fail-closed: zonder grens (geen cutoff-tijd, geen leverdag) alleen
    "Besteld", nooit een verzonnen datum. Onbekende status: het bakkerswoord.
    `wijzigen_tot`: de deadline als de aanroeper hem al uitrekende (lijsten, geen
    query per rij); anders `levering.wijzigen_tot_voor`. Het woord staat in de actieve
    taal (81T007); Besteld, Onderweg en Bezorgd delen het woord van de verzendstappen.
    """
    if order.status == ORDER_STATUS_READY_SHIPPING and order.shipping_method:
        # post: na de eerste scan van PostNL (verzendkoppeling.md)
        return pgettext("verzendstap", "Onderweg")
    if order.status in _VASTE_LABELS:
        return gettext(_VASTE_LABELS[order.status])
    if order.status == ORDER_STATUS_COMPLETED:
        if order.is_digital:
            return gettext("Gemaild")
        return (
            pgettext("verzendstap", "Bezorgd")
            if order.fulfilment_type == "delivery"
            else gettext("Opgehaald")
        )
    if order.status != ORDER_STATUS_PROCESSING:
        return str(order.display_status)

    from recurring_orders.services.levering import wijzigen_tot_voor

    tot = wijzigen_tot_voor(order) if wijzigen_tot is _ZELF else wijzigen_tot
    if tot is None:
        return pgettext("verzendstap", "Besteld")
    if (now or timezone.now()) >= tot:
        return gettext("Ligt vast")
    return gettext("Besteld, wijzigen kan tot %(moment)s") % {"moment": moment_tekst_taal(tot)}
