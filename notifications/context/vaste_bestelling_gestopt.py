"""Mail "Je vaste bestelling is gestopt" (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_06).

Stoppen stuurde geen mail; de klant wist niet zeker of het gelukt was en wat er
nog kwam. Deze mail zegt het, met de bestellingen die nog doorgaan.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext

from branding.models import BrandKit
from core.services.host_urls import host_url

from ._brand import _build_brand_context, _get_base_context
from ._footer import build_footer_context
from ._helpers import _in_mailtaal
from .uitzondering_vervallen import _dag_kort_taal

if TYPE_CHECKING:
    from recurring_orders.models import OrderSchedule


@_in_mailtaal
def build_vaste_bestelling_gestopt_context(schedule: OrderSchedule) -> dict[str, Any]:
    """Context voor de stopmail.

    Contract: `doorgaand` zijn de bestellingen van deze vaste bestelling die nog
    komen (`levering.klaarstaande_links`: niet vervallen, leverdag vandaag of
    later), gelezen op verzendmoment, dus wat er echt nog gebakken wordt. Elke
    regel als hele zin "Je bestelling van do 8 okt gaat nog door (nummer)."
    Teksten en dagen in de mailtaal (78T011); NL ongewijzigd. Leest alleen.
    """
    from recurring_orders.services.levering import klaarstaande_links
    from recurring_orders.services.order_link import afhaaldag

    tenant = schedule.tenant
    customer = schedule.customer
    context = _build_brand_context(tenant, BrandKit.load(tenant)) if tenant else _get_base_context()
    context.update(build_footer_context(customer, tenant, afmeld_soort=None))
    doorgaand = []
    for link in klaarstaande_links(schedule):
        dag = _dag_kort_taal(afhaaldag(link))
        nummer = link.order.order_number or ""
        doorgaand.append(
            gettext("Je bestelling van %(dag)s gaat nog door (%(nummer)s).")
            % {"dag": dag, "nummer": nummer}
            if nummer
            else gettext("Je bestelling van %(dag)s gaat nog door.") % {"dag": dag}
        )
    full_name = customer.name if customer else ""
    shop_domain = tenant.get_shop_domain() if tenant else ""
    context.update(
        {
            "subject": gettext("Je vaste bestelling is gestopt"),
            "preheader": (
                gettext("Er komen geen nieuwe bestellingen meer. Wat al klaarstond gaat nog door.")
                if doorgaand
                else gettext("Er komen geen nieuwe bestellingen meer.")
            ),
            "voornaam": full_name.split()[0] if full_name else "",
            "doorgaand": doorgaand,
            "shop_url": f"{host_url(shop_domain)}/" if shop_domain else "",
        }
    )
    return context
