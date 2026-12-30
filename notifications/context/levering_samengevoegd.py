"""Mail "Je levering van za 26 dec is toegevoegd aan je bestelling van do 24 dec" (COMMIT_8).

Gaat uit als de klant een levering van zijn vaste bestelling bij een losse bestelling op een
andere dag voegde (`levering_samenvoegen`). De mail gaat over de losse bestelling, met al haar
regels; de oude dag noemt hij alleen als datum.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.utils import timezone
from django.utils.translation import gettext

from branding.models import BrandKit

from ._brand import _get_base_context, build_email_context
from ._helpers import (
    _build_order_lines,
    _format_price,
    _get_pickup_context,
    _in_mailtaal,
)
from .uitzondering_vervallen import _dag_kort_taal
from .vaste_bestelling_klaar import _lang

if TYPE_CHECKING:
    from datetime import date

    from orders.models import Order
    from recurring_orders.models import OrderSchedule


@_in_mailtaal
def build_levering_samengevoegd_context(
    order: Order, schedule: OrderSchedule, run_date: date
) -> dict[str, Any]:
    """Context voor de samenvoegmail, in de mailtaal.

    Contract: `order` is de losse bestelling (afhalen, met afhaaldag). Onderwerp en banner met
    korte dagen ("za 26 dec"), de lopende tekst met lange dagen. De wijzig-deadline is die van
    de losse bestelling (`wijzigen_tot_voor`), leeg als hij voorbij is. Leest alleen.
    """
    from notifications.context.recurring_orders import _herhalingen_url
    from notifications.context.shop_links import bestelling_url
    from recurring_orders.services.levering import wijzigen_tot_voor
    from shop.services.klant_status import moment_tekst_taal

    tenant = order.tenant
    context = (
        build_email_context(order, tenant, BrandKit.load(tenant)) if tenant else _get_base_context()
    )
    shop_domain = tenant.get_shop_domain() if tenant else ""
    dag = order.pickup_date or run_date
    tot = wijzigen_tot_voor(order)
    moment = moment_tekst_taal(tot) if tot is not None and timezone.now() < tot else ""
    kort = {"oud": _dag_kort_taal(run_date), "dag": _dag_kort_taal(dag)}
    onderwerp = (
        gettext("Je levering van %(oud)s is toegevoegd aan je bestelling van %(dag)s") % kort
    )
    context.update(
        {
            "subject": onderwerp,
            "banner_tekst": gettext("Toegevoegd aan je bestelling"),
            "preheader": onderwerp + ".",
            "samen_tekst": gettext(
                "Je levering van %(oud)s uit je vaste bestelling is toegevoegd aan je bestelling "
                "van %(dag)s (bestelling %(nummer)s). Op %(oud)s komt er niets."
            )
            % {"oud": _lang(run_date), "dag": _lang(dag), "nummer": order.order_number or ""},
            "tot_tekst": (
                gettext("Iets erbij of eraf kan tot %(moment)s.") % {"moment": moment}
                if moment
                else ""
            ),
            "order_number": order.order_number or "",
            "customer_name": order.customer.name if order.customer else "",
            "order_lines": _build_order_lines(order, shop_domain),
            "total": _format_price(order.total_incl_vat),
            "fulfilment_type": order.fulfilment_type,
            **_get_pickup_context(order),
            "order_url": bestelling_url(shop_domain, order.id),
            "manage_url": _herhalingen_url(shop_domain),
            "schedule_id": schedule.id,
        }
    )
    return context
