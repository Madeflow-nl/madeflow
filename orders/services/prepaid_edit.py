"""Klantwijziging van een online vooruitbetaalde bestelling (koude blik BakteamROOD golf A).

Een met Mollie of bitcoin betaalde bestelling mag de klant via het wijzigpad niet
verlagen (er is geen automatische terugbetaling) en alleen ophogen met een verschil
onder de online-grens (dat rekent hij af bij het ophalen). De grens geldt per
wijziging, zoals ``requires_online_payment`` altijd deed; dat kleine stapjes optellen
is een bekend restpunt, ook bij Mollie (vault). Een groter verschil gaat bij Mollie via
een bijbetaling (``create_modification_payment``, afgerond met ``cutoff_exempt``);
bitcoin kent geen bijbetaling, dus daar blijft het bij contact met de bakker.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db.models import Max
from django.utils.translation import gettext, gettext_noop

from payments.helpers.payment_threshold import requires_online_payment

if TYPE_CHECKING:
    from orders.models import Order

ONLINE_PREPAID_METHODS = frozenset({"mollie", "bitcoin"})

# Klantteksten (51T012): msgid hier, vertaald op het moment van weigeren.
LOWER_REFUSED = gettext_noop(
    "Verlaging via wijzigen is niet mogelijk voor online betaalde "
    "bestellingen. Annuleer de bestelling en plaats een nieuwe."
)
RAISE_REFUSED = gettext_noop(
    "Deze bestelling is al online betaald. Wil je er meer bij bestellen, "
    "neem dan contact op met de bakker."
)


def is_online_prepaid(order: Order) -> bool:
    """Is dit een bestelling die de klant online (vooruit) betaalt?

    Ook een "nog niet betaald"-bestelling die via de betaallink betaald is (koude blik
    M3): die mag de klant niet verlagen, want er is geen automatische terugbetaling.
    """
    pm = (order.payment_method or "").strip()
    if pm in ONLINE_PREPAID_METHODS:
        return True
    return pm in ("not_paid", "") and order.betaald_via_betaalverzoek


def ensure_prepaid_edit_allowed(order: Order, diff: Decimal) -> None:
    """Vangnet: weiger een klantwijziging die het online betaalde bedrag ondergraaft.

    Contract: geen effect bij een bestelling die niet online wordt betaald. Bij
    mollie/bitcoin een ``ValueError`` als *diff* (nieuw totaal min huidig totaal)
    negatief is, of positief en op of boven de online-grens van de bakkerij.
    Het afrondpad na een betaalde bijbetaling roept dit niet aan.
    """
    if not is_online_prepaid(order):
        return
    if diff < 0:
        raise ValueError(gettext(LOWER_REFUSED))
    if diff > 0 and requires_online_payment(open_after_raise(order, diff), order.tenant):
        raise ValueError(gettext(RAISE_REFUSED))


def open_after_raise(order: Order, diff: Decimal) -> Decimal:
    """Wat er na deze ophoging in totaal nog niet online betaald is.

    De online-grens gold per wijziging, zodat een klant in stapjes onder de grens
    onbeperkt kon ophogen zonder te betalen (beveiligingscheck 16 nov 2026). Is er al
    betaald, dan telt daarom het hele onbetaalde deel: nieuw totaal min wat binnen is.
    Staat er nog een eerste betaling open, dan ligt het bedrag daarvan al vast bij de
    aanbieder en telt alleen dat als gedekt (beveiligingscheck 23 nov 2026: anders
    betaalt de klant de oude link en gaat de opgehoogde order in productie). Zonder
    enige betaling blijft het de losse wijziging; de volgende betaling krijgt het
    nieuwe totaal.
    """
    gedekt = order.amount_paid
    if order.paid_via_split_parent:
        # Kind van een betaalde gesplitste bestelling: voldaan via de moeder.
        gedekt += order.split_covered_amount or Decimal("0")
    if gedekt <= 0:
        from payments.models import Payment

        open_bedrag = (
            order.payments.filter(status="pending")
            .exclude(purpose=Payment.PURPOSE_MODIFICATION)
            .aggregate(m=Max("amount"))["m"]
        )
        if open_bedrag is not None:
            return order.total + diff - Decimal(open_bedrag)
        return diff
    return order.total + diff - gedekt


def ensure_plan_allowed(
    order: Order,
    plan: dict[str, Any],
    new_lines: list[tuple[int, int]],
    *,
    cutoff_exempt: bool,
) -> None:
    """Vangnet van ``update_order_lines_for_customer`` vóór het muteren.

    Contract: ``ValueError`` als het prijsplan niet bij *new_lines* past, of (buiten
    het afrondpad na betaling, ``cutoff_exempt``) als de wijziging het online
    betaalde bedrag ondergraaft (``ensure_prepaid_edit_allowed``).
    """
    if [(row["product_id"], row["quantity"]) for row in plan["lines"]] != new_lines:
        raise ValueError("Het prijsplan past niet bij de gewenste regels.")
    if not cutoff_exempt:
        ensure_prepaid_edit_allowed(order, Decimal(plan["total"]) - order.total)
