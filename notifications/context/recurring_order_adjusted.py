"""Context voor de mail "Je bestelling van {dag datum} is eenmalig aangepast".

Verstuurd als een klant via de kaart in Mijn herhalingen iets eenmalig in een al
klaarstaande bestelling zet, of er weer uit haalt (PLAN_EENMALIG_IN_KLAARSTAANDE_
BESTELLING, beslissingen 5 en 9). Eigen module: `recurring_orders.py` is al groot.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from django.utils.formats import date_format
from django.utils.translation import gettext, pgettext
from django.utils.translation import override as translation_override

from branding.models import BrandKit

from ._brand import _build_brand_context, _get_base_context
from ._helpers import _build_order_lines, _format_price, _in_mailtaal
from .shop_links import vaste_bestelling_url

if TYPE_CHECKING:
    from datetime import date

    from orders.models import Order
    from products.models import Product
    from recurring_orders.models import OrderSchedule

Richting = Literal["erbij", "eraf"]


def dag_datum_nl(value: date) -> str:
    """Datum als "donderdag 01 oktober": dag voluit, dag van de maand met voorloopnul."""
    with translation_override("nl"):
        return str(date_format(value, "l d F"))


def _kaart_regels(order: Order, shop_domain: str) -> list[dict[str, Any]]:
    """De regels van de bestelling, met "(eenmalig)" of "(waarvan N eenmalig)" erachter.

    Bron voor het label: `ScheduleExtraLine.consumed_order_line`, geen gok. Een
    regel die samengevoegd is met een vaste regel toont hoeveel ervan eenmalig is.
    """
    from recurring_orders.models import ScheduleExtraLine

    eenmalig: dict[int, int] = {}
    for extra in ScheduleExtraLine.objects.for_tenant(order.tenant).filter(
        consumed_order=order, consumed_order_line__isnull=False
    ):
        assert extra.consumed_order_line_id is not None
        eenmalig[extra.consumed_order_line_id] = (
            eenmalig.get(extra.consumed_order_line_id, 0) + extra.quantity
        )
    regels = []
    for regel in _build_order_lines(order, shop_domain):
        naam = regel["product_name"]
        aantal_eenmalig = eenmalig.get(regel["line_id"], 0)
        if aantal_eenmalig and aantal_eenmalig >= regel["quantity"]:
            naam = f"{naam} ({pgettext('regel', 'eenmalig')})"
        elif aantal_eenmalig:
            label = gettext("waarvan %(aantal)s eenmalig") % {"aantal": aantal_eenmalig}
            naam = f"{naam} ({label})"
        regels.append(
            {
                "quantity": regel["quantity"],
                "product_name": naam,
                "bedrag": regel["line_total"],
                "product_image_url": regel["product_image_url"],
            }
        )
    return regels


def _wijzigen_tot_tekst(order: Order) -> str:
    """ "dinsdag 29 september, 18:00": tot wanneer de klant nog iets kan aanpassen, of leeg.

    Zelfde moment als de kaart (`recurring_orders.services.levering.wijzigen_tot_voor`:
    strengste van bakkerij- en klant-cutoff). Leeg zonder leverdag of cutoff-tijd.
    """
    from django.utils import timezone

    from recurring_orders.services.levering import wijzigen_tot_voor

    tot = wijzigen_tot_voor(order)
    if tot is None:
        return ""
    from recurring_orders.services.levering_preview import dag_datum_taal

    lokaal = timezone.localtime(tot)
    return f"{dag_datum_taal(lokaal.date())}, {lokaal:%H:%M}"


def _toont_incl_btw(customer: Any) -> bool:
    """Ziet deze klant prijzen incl btw (prijscategorie); zonder categorie wel."""
    categorie = getattr(customer, "price_category", None)
    return bool(categorie.display_incl_vat) if categorie is not None else True


@_in_mailtaal
def build_recurring_order_adjusted_context(
    order: Order,
    schedule: OrderSchedule,
    product: Product,
    quantity: int,
    richting: Richting,
) -> dict[str, Any]:
    """Bouw de mail bij een eenmalige aanpassing van een klaarstaande bestelling.

    Waarheids-contract: de regels en het totaal komen uit de bestelling zelf (na
    de aanpassing); het bedrag van de aanpassing uit `amount_for_line`, dezelfde
    bron als de kaart. Hele zinnen met placeholders (ADR-0010), in de mailtaal (78T013);
    NL ongewijzigd. Muteert niets.
    """
    from notifications.templatetags.mail_taal import mail_bedrag
    from recurring_orders.models import ScheduleExtraLine
    from recurring_orders.services.levering_preview import dag_datum_taal
    from recurring_orders.services.mandate_overview import amount_for_line

    tenant = order.tenant
    customer = schedule.customer
    context = _build_brand_context(tenant, BrandKit.load(tenant)) if tenant else _get_base_context()
    shop_domain = tenant.get_shop_domain() if tenant else ""
    dag = order.fulfilment_date
    dag_tekst = dag_datum_taal(dag) if dag is not None else ""
    proef = ScheduleExtraLine(tenant=tenant, schedule=schedule, product=product, quantity=quantity)
    bedrag = amount_for_line(proef, customer)
    stukken = {"aantal": quantity, "product": product.name, "dag": dag_tekst}
    preheader = (
        gettext("%(aantal)sx %(product)s erbij voor %(dag)s")
        if richting == "erbij"
        else gettext("%(aantal)sx %(product)s eraf voor %(dag)s")
    )
    full_name = customer.name if customer else ""
    context.update({"wijzigen_tot_tekst": _wijzigen_tot_tekst(order)})
    context.update(
        {
            "subject": gettext("Je bestelling van %(dag)s is eenmalig aangepast")
            % {"dag": dag_tekst},
            "preheader": preheader % stukken,
            "voornaam": full_name.split()[0] if full_name else "",
            "customer_name": full_name,
            "dag_tekst": dag_tekst,
            "richting": richting,
            "aantal": quantity,
            "product_naam": product.name,
            "bedrag": mail_bedrag(_format_price(bedrag), "€ ") if bedrag is not None else "",
            "order_number": order.order_number or "",
            "kaart_kop": gettext("Je bestelling"),
            "kaart_regels": _kaart_regels(order, shop_domain),
            "kaart_ritme_label": order.order_number or "",
            "kaart_period_label": dag_tekst[:1].upper() + dag_tekst[1:],
            # Zelfde btw-weergave als de regels (`_build_order_lines` volgt de klant):
            # anders tellen de regels bij een zakelijke klant niet op (koude blik 7).
            "kaart_totaal": _format_price(
                order.total_incl_vat if _toont_incl_btw(customer) else order.total_excl_vat
            ),
            "prijs_bekend": True,
            "manage_url": vaste_bestelling_url(shop_domain),
        }
    )
    return context
