"""Uitleg als een afwijkende levering niet helemaal paste (PLAN_HERHAALBESTELLING_BEGRIJPELIJK stap 8).

De generator legt op de uitzondering vast wat afviel (`niet_ingepland`, COMMIT_13). Deze
module maakt daar de zinnen van, voor de klantmail ("staat klaar") en de melding aan de
bakker. Hele zinnen met placeholders (ADR-0010). Leest alleen.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from orders.models import Order


def afgevallen_voor(order: Order) -> list[dict[str, Any]]:
    """Wat er van de afwijkende regels voor deze order afviel, met productnaam.

    Contract: uit de uitzondering die op deze order is toegepast
    (`ScheduleRunException.toegepast_op_order`), binnen de tenant van de order. Leeg als
    er geen uitzondering is of alles paste.
    """
    from products.models import Product
    from recurring_orders.models import ScheduleRunException

    uitzondering = (
        ScheduleRunException.objects.for_tenant(order.tenant)
        .filter(toegepast_op_order=order)
        .first()
    )
    if uitzondering is None or not uitzondering.niet_ingepland:
        return []
    ids = [regel["product_id"] for regel in uitzondering.niet_ingepland]
    namen = dict(
        Product.objects.for_tenant(order.tenant).filter(pk__in=ids).values_list("pk", "name")
    )
    return [
        {
            "naam": namen.get(regel["product_id"], "product"),
            "gevraagd": int(regel["gevraagd"]),
            "ingepland": int(regel["ingepland"]),
        }
        for regel in uitzondering.niet_ingepland
    ]


def niet_ingepland_zinnen(order: Order, dag_tekst: str, kiezen_tot: str) -> list[str]:
    """De uitleg in hele zinnen, of een lege lijst als alles paste.

    Bijvoorbeeld: "Op za 31 okt konden we 2 van je 4x Croissant niet meer inplannen,
    de bakkerij zit vol." / "Je bestelling is nu 2x Croissant, 1x Desem." / "Wil je iets
    anders? Kies het tot vr 30 okt 12:00." De laatste zin alleen met een deadline.
    In de actieve taal (mail: mailtaal, agenda: paginataal; 78T020); NL ongewijzigd.
    """
    from functools import reduce

    from django.utils.translation import gettext, pgettext

    afgevallen = afgevallen_voor(order)
    if not afgevallen:
        return []
    delen = [
        gettext("%(aantal)s van je %(gevraagd)sx %(naam)s")
        % {"aantal": a["gevraagd"] - a["ingepland"], "gevraagd": a["gevraagd"], "naam": a["naam"]}
        for a in afgevallen
    ]
    # "a en b en c", zoals vroeger met " en ".join.
    opsomming = reduce(
        lambda reeks, laatste: pgettext("opsomming", "%(reeks)s en %(laatste)s")
        % {"reeks": reeks, "laatste": laatste},
        delen,
    )
    nu = ", ".join(
        f"{regel.quantity}x {regel.product.name}"
        for regel in order.lines.select_related("product").order_by("id")
        if regel.product is not None
    )
    zinnen = [
        gettext("Op %(dag)s konden we %(delen)s niet meer inplannen, de bakkerij zit vol.")
        % {"dag": dag_tekst, "delen": opsomming},
        (
            gettext("Je bestelling is nu %(regels)s.") % {"regels": nu}
            if nu
            else gettext("Er kon deze keer niets mee.")
        ),
    ]
    if kiezen_tot:
        zinnen.append(
            gettext("Wil je iets anders? Kies het tot %(moment)s.") % {"moment": kiezen_tot}
        )
    return zinnen


def build_niet_ingepland_bakker_context(order: Order) -> dict[str, Any]:
    """Context voor de melding aan de bakker (zie `templates/emails/recurring_niet_ingepland_bakker.html`)."""
    from notifications.context.vaste_bestelling_klaar import _kort

    dag = order.fulfilment_date
    dag_tekst = _kort(dag) if dag else "de volgende levering"
    klant = order.customer.name if order.customer else "Een klant"
    return {
        "subject": f"Niet alles paste: {klant}, {dag_tekst}",
        "klant": klant,
        "dag_tekst": dag_tekst,
        "order_number": order.order_number or "",
        "afgevallen": afgevallen_voor(order),
    }
