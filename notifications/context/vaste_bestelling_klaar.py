"""Mail "Je bestelling van ... staat klaar" (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_05).

Gaat uit als de generator een bestelling uit de vaste bestelling heeft gemaakt.
De klant leest over één levering ("je bestelling van za 10 okt"), niet over de
afspraak; woordenset in `docs/features/herhaalde-bestellingen.md`. Eigen module
zodat `recurring_orders.py` niet verder groeit.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext

from branding.models import BrandKit

from ._brand import _get_base_context, build_email_context
from ._helpers import (
    _build_order_lines,
    _format_price,
    _get_delivery_context,
    _get_pickup_context,
    _in_mailtaal,
)
from .kaart_taal import _dagnamen
from .uitzondering_vervallen import _dag_kort_taal

if TYPE_CHECKING:
    from datetime import date

    from orders.models import Order
    from recurring_orders.models import OrderSchedule


def ritme_tekst(schedule: OrderSchedule, dag: date | None) -> str:
    """Het ritme in klantwoorden: "elke zaterdag", "om de week op zaterdag", "elke maand".

    De weekdag komt van de leverdag van deze bestelling. Zonder dag of bij een
    onbekend ritme: "op vaste momenten" (nooit een verzonnen dag). In de actieve taal
    (mail: de mailtaal, agenda: de paginataal; 78T019); NL ongewijzigd.
    """
    if schedule.frequency == "specific_weekdays" and schedule.weekday_mask:
        dagen = tuple(d for d in sorted(schedule.weekday_mask) if 0 <= d <= 6)
        if dagen:
            return gettext("elke %(dagen)s") % {"dagen": _dagnamen(dagen)}
    if schedule.frequency == "monthly":
        return gettext("elke maand")
    if schedule.frequency == "custom_interval" and schedule.interval_days == 1:
        return gettext("elke dag")
    if schedule.frequency == "custom_interval" and schedule.interval_days:
        return gettext("elke %(aantal)s dagen") % {"aantal": schedule.interval_days}
    if dag is not None and schedule.frequency == "weekly":
        return gettext("elke %(dagen)s") % {"dagen": _dagnamen((dag.weekday(),))}
    if dag is not None and schedule.frequency == "biweekly":
        return gettext("om de week op %(dag)s") % {"dag": _dagnamen((dag.weekday(),))}
    return gettext("op vaste momenten")


def _kort(dag: date) -> str:
    """Dag als "za 10 okt" (onderwerp en banner)."""
    with translation.override("nl"):
        return str(date_format(dag, "D j b"))


def _lang(dag: date) -> str:
    """Dag als "zaterdag 10 oktober" (lopende tekst), in de actieve taal (78T019)."""
    from recurring_orders.services.levering_preview import _DAG_DATUM_FORMAAT

    return str(date_format(dag, _DAG_DATUM_FORMAAT.get(translation.get_language(), "l j F")))


@_in_mailtaal
def build_vaste_bestelling_klaar_context(order: Order, schedule: OrderSchedule) -> dict[str, Any]:
    """Context voor de mail die zegt dat een bestelling uit de vaste bestelling klaarstaat.

    Contract: onderwerp "Je bestelling van {za 10 okt} staat klaar"; de
    wijzig-deadline is `levering.wijzigen_tot_voor` (zelfde grens als de schermen),
    leeg als er geen grens is of hij al voorbij is (nooit verzonnen). Knop "Bekijk
    deze bestelling" gaat naar order_edit van deze order (toegang daar: eigen
    klant); klein "Je vaste bestelling beheren" naar Mijn herhalingen. Paste een
    afwijkende levering niet helemaal, dan zegt het onderwerp dat en staat de uitleg
    erin (`niet_ingepland.niet_ingepland_zinnen`): nog steeds één mail per order. Leest
    alleen.
    """
    from notifications.context.recurring_orders import (
        _herhalingen_url,
        _markeer_eenmalige_regels,
    )
    from notifications.context.shop_links import bestelling_url
    from recurring_orders.services.levering import wijzigen_tot_voor
    from shop.services.klant_status import moment_tekst_taal

    tenant = order.tenant
    context = (
        build_email_context(order, tenant, BrandKit.load(tenant)) if tenant else _get_base_context()
    )
    shop_domain = tenant.get_shop_domain() if tenant else ""
    order_lines = _build_order_lines(order, shop_domain)
    _markeer_eenmalige_regels(order, order_lines)

    dag = order.fulfilment_date
    tot = wijzigen_tot_voor(order)
    if tot is not None and timezone.now() >= tot:
        tot = None  # al voorbij: geen belofte die niet meer klopt
    from notifications.context.niet_ingepland import niet_ingepland_zinnen

    stukken = {"dag": _dag_kort_taal(dag) if dag else ""}
    moment = moment_tekst_taal(tot) if tot else ""
    # De uitleg in de mailtaal (78T020), met dezelfde dag en hetzelfde moment.
    uitleg = niet_ingepland_zinnen(order, stukken["dag"], moment)
    if uitleg:
        onderwerp = (
            gettext("Je bestelling van %(dag)s staat klaar, maar niet alles paste") % stukken
            if dag
            else gettext("Je bestelling staat klaar, maar niet alles paste")
        )
    else:
        onderwerp = (
            gettext("Je bestelling van %(dag)s staat klaar") % stukken
            if dag
            else gettext("Je bestelling staat klaar")
        )
    fulfilment = (
        _get_delivery_context(order)
        if order.fulfilment_type == "delivery"
        else _get_pickup_context(order)
    )
    context.update(
        {
            "subject": onderwerp,
            "banner_tekst": onderwerp,
            "preheader": (
                gettext("Iets erbij of eraf kan tot %(moment)s.") % {"moment": moment}
                if tot
                else onderwerp + "."
            ),
            "dag_lang": _lang(dag) if dag else "",
            "order_number": order.order_number or "",
            "customer_name": order.customer.name if order.customer else "",
            "order_lines": order_lines,
            "total": _format_price(order.total_incl_vat),
            "fulfilment_type": order.fulfilment_type,
            **fulfilment,
            "wijzigen_tot_tekst": moment,
            "ritme_tekst": ritme_tekst(schedule, dag),
            "order_url": bestelling_url(shop_domain, order.id),
            "manage_url": _herhalingen_url(shop_domain),
            "schedule_id": schedule.id,
            # Niet alles paste (COMMIT_13/14): uitleg in hele zinnen, anders leeg.
            "niet_ingepland_zinnen": uitleg,
            "in_plaats_van": _in_plaats_van(order, schedule, dag),
        }
    )
    return context


def _in_plaats_van(order: Order, schedule: OrderSchedule, dag: date | None) -> str:
    """ "Deze levering komt in plaats van za 26 dec." als de klant hem naar een andere dag zette.

    Contract (PLAN_LEVERING_ANDERE_DAG COMMIT_6): afgeleid uit de link van deze bestelling bij
    deze vaste bestelling; ligt de ritmedag (`run_date`) op een andere dag dan de leverdag, dan
    noemt de zin de ritmedag, in de mailtaal. Anders leeg. Alleen datums, geen sluitingstekst.
    """
    from recurring_orders.models import ScheduleOrderLink

    link = ScheduleOrderLink.objects.filter(order=order, schedule=schedule).first()
    if link is None or dag is None or link.run_date == dag:
        return ""
    return gettext("Deze levering komt in plaats van %(dag)s.") % {
        "dag": _dag_kort_taal(link.run_date)
    }
