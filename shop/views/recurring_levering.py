"""Kaart in Mijn herhalingen: welke levering de knoppen raken (states A/B/C).

Eigen module zodat `recurring.py` niet meegroeit (ADR-0007). Alleen lezen en
view-attributen zetten; de keuze zelf komt uit `recurring_orders.services.levering`,
dezelfde bron als de server-acties, zodat kaart en klik niet uit elkaar lopen.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.utils import timezone

from recurring_orders.models import ScheduleExtraLine
from recurring_orders.services.levering import Levering, leveringen_voor, nieuwe_extra_landt_op

if TYPE_CHECKING:
    from core.models import Tenant
    from products.models import PriceCategory


def _extras_in_bestellingen(
    tenant: Tenant, order_ids: list[int], incl_vat: bool
) -> dict[int, list[ScheduleExtraLine]]:
    """Eén query: extra's die via de kaart al in deze bestellingen staan, per order-id."""
    per_order: dict[int, list[ScheduleExtraLine]] = {order_id: [] for order_id in order_ids}
    if not order_ids:
        return per_order
    extras = (
        ScheduleExtraLine.objects.for_tenant(tenant)
        .filter(consumed_order_id__in=order_ids, consumed_order_line__isnull=False)
        .select_related("product", "consumed_order_line")
        .order_by("id")
    )
    for extra in extras:
        assert extra.consumed_order_id is not None
        regel = extra.consumed_order_line
        # Het bedrag van de extra zelf, ook als de regel samengevoegd is met een vaste regel.
        # Incl of excl btw, net als de rest van de kaart (prijscategorie van de klant).
        bedrag = None
        if regel is not None:
            bedrag = regel.line_total_incl_vat if incl_vat else regel.total_price
        extra.regel_totaal = (
            bedrag / regel.quantity * extra.quantity
            if regel is not None and bedrag is not None and regel.quantity
            else None
        )
        per_order[extra.consumed_order_id].append(extra)
    return per_order


def annoteer_levering(
    schedules: list[Any], tenant: Tenant, *, price_category: PriceCategory | None = None
) -> None:
    """Hang per kaart de eerstvolgende levering en de kaart-state aan.

    Zet: `kaart_state` (A/B/C), `volgende_datum` (de eerstvolgende levering, niet
    kaal `next_run_date`), `levering_order_number`, `wijzigen_tot` (lokale tijd of
    None), `nieuwe_extra_datum` (waar een extra die nu wordt toegevoegd landt) en
    `extras_in_bestelling` (alleen in state B, met `regel_totaal`), `extras_in_bestelling_totaal`
    en `levering_totaal` (incl of excl btw zoals de rest van de kaart). Twee queries
    voor de hele pagina. Muteert alleen view-attributen.
    """
    # Zonder prijscategorie incl btw, zoals de webshop standaard toont.
    incl_vat = bool(price_category.display_incl_vat) if price_category is not None else True
    leveringen = leveringen_voor(schedules, tenant)
    # Het doel: de eerste klaarstaande die nog aan te vullen is (ook als de eerste vastligt).
    order_ids = [
        lev.doel.pk
        for lev in leveringen.values()
        if lev.doel is not None and lev.doel_aan_te_vullen
    ]
    per_order = _extras_in_bestellingen(tenant, order_ids, incl_vat)
    for schedule in schedules:
        levering = leveringen[schedule.pk]
        _zet_levering(schedule, levering)
        _zet_doel(schedule, levering, per_order, incl_vat)


def _zet_levering(schedule: Any, levering: Levering) -> None:
    """De eerstvolgende levering zelf: state, datum, afhaalpunt, bestelnummer, cutoff."""
    order = levering.order
    schedule.kaart_state = levering.state
    # Wijzig/Eenmalig raken de klaarstaande bestelling alleen als hij aan te vullen is.
    schedule.levering_aan_te_vullen = order is not None and levering.aan_te_vullen
    schedule.volgende_datum = levering.datum
    # Afhaalpunt van dezelfde bestelling als "Volgende" (koude blik ronde 3): na een
    # Wijzig van het punt kan de klaarstaande nog op het oude punt liggen.
    locatie = order.pickup_location if order is not None else None
    schedule.volgende_locatie = locatie.name if locatie is not None else ""
    schedule.levering_order_number = (order.order_number or "") if order is not None else ""
    schedule.wijzigen_tot = (
        timezone.localtime(levering.wijzigen_tot) if levering.wijzigen_tot else None
    )
    # `_annoteer_extras` rekende de run van open extra's al uit (`gaat_mee_met`).
    schedule.nieuwe_extra_datum = nieuwe_extra_landt_op(
        schedule, levering, gaat_mee_met=getattr(schedule, "gaat_mee_met", None)
    )


def _zet_doel(
    schedule: Any,
    levering: Levering,
    per_order: dict[int, list[ScheduleExtraLine]],
    incl_vat: bool,
) -> None:
    """Het doel van de knoppen: extra's erin, totalen, en vanaf wanneer Wijzig geldt."""
    doel = levering.doel if levering.doel_aan_te_vullen else None
    # view-attribuut `regel_totaal` zit er dynamisch op (zie `_extras_in_bestellingen`).
    extras: list[Any] = per_order.get(doel.pk, []) if doel is not None else []
    schedule.extras_in_bestelling = extras
    schedule.extras_bestelling_datum = levering.doel_datum if doel is not None else None
    # Het bestelnummer dat de Wijzig-melding noemt; de browser stuurt het terug (409-grendel).
    schedule.wijzig_doel_order_number = (doel.order_number or "") if doel is not None else ""
    # Vanaf welke levering een Wijzig van producten of locatie geldt.
    schedule.wijziging_vanaf = levering.doel_datum if doel is not None else schedule.next_run_date
    schedule.extras_in_bestelling_totaal = sum(
        (e.regel_totaal for e in extras if e.regel_totaal is not None), Decimal("0.00")
    )
    schedule.levering_totaal = (
        (doel.total_incl_vat if incl_vat else doel.total_excl_vat) if doel is not None else None
    )
