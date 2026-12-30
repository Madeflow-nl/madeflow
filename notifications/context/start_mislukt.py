"""Melding aan de bakker: een betaalde vaste bestelling kon niet starten (keuze 5 okt, 1a).

Tussen afrekenen en het aanmaken van de afspraak verviel elke dag die kon (product uit, afhaalpunt
op die weekdag dicht). De wens is afgewezen; de bestelling zelf gaat door. De bakker belt de klant.
Context uit ids (`intent_id`) plus eventueel een bakkerstekst als reden; zonder reden opnieuw
berekend. Geen klantgegevens in de wachtrij.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from recurring_orders.models import RecurringCheckoutIntent


def build_start_mislukt_bakker_context(
    intent: RecurringCheckoutIntent, reden: str = ""
) -> dict[str, Any]:
    """Context voor `templates/emails/recurring_start_mislukt_bakker.html`.

    `reden`: een andere weigering bij het aanmaken (bakkerstekst uit de service); leeg = geen
    dag kon meer, dan wordt de reden hier opnieuw berekend.
    """
    from recurring_orders.services.eerste_dag import fout_eerste_dag

    klant = intent.customer.name if intent.customer else "Een klant"
    order = intent.source_order
    andere_weigering = bool(reden)
    reden = reden or (
        fout_eerste_dag(order, intent.start_date, intent.frequency, list(intent.weekday_mask))
        or "De gekozen dag kan niet meer, en er is geen andere dag in het ritme die wel kan."
    )
    # Alleen de feitelijke eerste zin: wat erna komt ("Kies een dag ...", "via Mijn
    # herhalingen") is voor de klant geschreven (koude blik 5 okt).
    reden = reden.split(". ")[0].rstrip(".") + "."
    return {
        "subject": f"Vaste bestelling kon niet starten: {klant}",
        "klant": klant,
        "order_number": order.order_number or "",
        "reden": reden,
        "advies": (
            "Kijk wat er nodig is (bijvoorbeeld je Mollie-instellingen) en neem contact op met "
            "de klant om de vaste bestelling opnieuw te starten."
            if andere_weigering
            else "Neem contact op met de klant om samen een andere dag of een ander product "
            "te kiezen."
        ),
        "machtiging_zin": _machtiging_zin(intent),
    }


def _machtiging_zin(intent: RecurringCheckoutIntent) -> str:
    """Wat er met de incasso-machtiging gebeurde (stand bij het renderen), of ""."""
    from payments.models import DirectDebitMandate
    from payments.services_direct_debit_revoke import mandate_for_intent

    mandate = mandate_for_intent(intent)
    if mandate is None:
        return ""
    if mandate.status == DirectDebitMandate.STATUS_REVOKED:
        return (
            "De machtiging voor automatische incasso is ingetrokken; er wordt niets afgeschreven."
        )
    if mandate.status == DirectDebitMandate.STATUS_VALID:
        return (
            "De machtiging voor automatische incasso staat nog. Wil de klant geen vaste "
            "bestelling meer, trek hem dan in bij de klant in de backoffice."
        )
    return ""
