"""Een afwijkende levering genereren: wat past gaat mee (PLAN_HERHAALBESTELLING_BEGRIJPELIJK stap 8).

De klant vroeg "alleen za 31 okt: 4 croissants". Bij het genereren kan de bakkerij vol
zitten. Besluit (3 okt, 3a): wat past gaat mee, de rest valt af, en de klant
krijgt uitleg plus een keuze (mail in COMMIT_14). Zelfde gedachte als de eenmalige
extra's (`generate._create_order_desnoods_zonder_extras`): `create_order` is de enige
plek die alle grenzen kent, dus we proberen in savepoints en voorspellen niet.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from typing import Any

from orders.services.order_create import OrderLineInput

#: Zoveel verkenningen hoogstens per levering (elke verkenning schrijft alle regels in
#: een savepoint). Daarboven valt de rest af; in de praktijk is het er een tot een paar.
MAX_POGINGEN = 20


def regels_als_input(regels: list[Any]) -> list[OrderLineInput]:
    """Regels (template of uitzondering) als `OrderLineInput`, zonder verzendregel."""
    from recurring_orders.services.generate import _extract_option_ids

    return [
        OrderLineInput(
            product_id=regel.product_id,
            quantity=regel.quantity,
            selected_option_ids=_extract_option_ids(regel.selected_options),
            custom_text=regel.custom_text,
        )
        for regel in regels
        if not regel.product.is_shipping_fee
    ]


def wat_past(
    afwijkend: list[OrderLineInput],
    gewoon: list[OrderLineInput],
    past: Any,
) -> tuple[list[OrderLineInput], list[dict[str, int]]]:
    """De grootste versie van de afwijkende regels die de bakkerij nog kan maken.

    Contract:
        - Past alles, dan alles terug en niets afgevallen (één verkenning).
        - Anders: per product gaat zoveel mee als de gewone vaste bestelling al had
          (`gewoon`, verdeeld over de regels op volgorde; een vermindering past altijd).
          Daarbovenop stuk voor stuk wat de klant eenmalig extra vroeg, zolang `past`
          ja zegt en tot `MAX_POGINGEN`.
        - Afgevallen: per regel met minder dan gevraagd `{product_id, gevraagd,
          ingepland}`. Regels met 0 vallen weg uit de uitkomst.
        - `past(lines) -> bool` verkent zonder sporen (`generate._past`).
    """
    if past(afwijkend):
        return afwijkend, []

    over: Counter[int | None] = Counter()
    for regel in gewoon:
        over[regel.product_id] += regel.quantity
    aantallen: list[int] = []
    for regel in afwijkend:
        basis = min(regel.quantity, over[regel.product_id])
        over[regel.product_id] -= basis
        aantallen.append(basis)

    pogingen = 0
    for i, regel in enumerate(afwijkend):
        while aantallen[i] < regel.quantity and pogingen < MAX_POGINGEN:
            pogingen += 1
            kandidaat = _met_aantallen(
                afwijkend, [*aantallen[:i], aantallen[i] + 1, *aantallen[i + 1 :]]
            )
            if not past(kandidaat):
                break
            aantallen[i] += 1

    afgevallen = [
        {"product_id": int(regel.product_id or 0), "gevraagd": regel.quantity, "ingepland": aantal}
        for regel, aantal in zip(afwijkend, aantallen, strict=True)
        if aantal < regel.quantity
    ]
    return _met_aantallen(afwijkend, aantallen), afgevallen


def _met_aantallen(regels: list[OrderLineInput], aantallen: list[int]) -> list[OrderLineInput]:
    return [
        replace(regel, quantity=aantal)
        for regel, aantal in zip(regels, aantallen, strict=True)
        if aantal > 0
    ]


def meld_niet_ingepland_aan_bakker(order: Any) -> None:
    """Zet na commit de melding aan de bakker klaar dat niet alles paste.

    Contract: één melding per order (idempotency-key op het order-id). Zonder meldadres
    van de bakkerij gebeurt er niets (log). De klant hoort het via de staat-klaar-mail.
    """
    from django.db import transaction

    from core.logging import get_logger
    from notifications.email_queue.enqueue import enqueue

    ontvanger = (order.tenant.notification_email or "").strip()
    if not ontvanger:
        get_logger(__name__).warning("niet_ingepland_bakker_geen_meldadres", order_id=order.pk)
        return
    tenant = order.tenant
    order_id = order.pk
    sleutel = f"niet-ingepland-bakker:{order_id}"

    def _na_commit() -> None:
        from notifications.services.communication_context import context_voor_queue

        # Gedeelde mailbox van de bakkerij: tenantstandaard, nooit de ordertaal (COMMIT_78C003).
        enqueue(
            tenant_id=tenant.pk,
            mail_type="recurring_niet_ingepland_bakker",
            recipient=ontvanger,
            context_ids={"order_id": order_id},
            idempotency_key=sleutel,
            communication_context=context_voor_queue(
                tenant=tenant, event_key=sleutel, recipient=ontvanger
            ),
        )

    transaction.on_commit(_na_commit)


def vervalt_door_sluiting(schedule: Any, run_date: Any) -> bool:
    """Ruim een uitzondering op een gesloten leverdag op. True als er een was.

    Contract: de sluiting gaat voor (`closure_shift`); op die dag komt geen levering,
    dus "alleen die dag anders" heeft geen betekenis meer. Tenant-veilig. True alleen
    voor een eigen eenmalige keuze (eenmalig anders, niet `behoud`): die noemt de
    verschuivingsmail; een overgeslagen of vastgezette dag gaat stil weg.
    """
    # audit: geen gebruikersactie - systeemstap van de cron bij een sluitingsdag; closure_shift logt de verschuiving
    from recurring_orders.models import SOORT_AFWIJKEND, ScheduleRunException

    # Een uitzondering die al op een bestelling is toegepast is historie (ook als die
    # bestelling naar een andere dag verzet is): blijft staan, net als in `uitzondering_opruimen`.
    qs = ScheduleRunException.objects.for_tenant(schedule.tenant).filter(
        schedule=schedule, run_date=run_date, toegepast_op_order__isnull=True
    )
    # Alleen een eigen eenmalige keuze (eenmalig anders, niet vastgezet) is het noemen
    # waard; een overgeslagen of vastgezette dag gaat stil weg (koude blik ronde 2, 5).
    te_melden: bool = qs.filter(soort=SOORT_AFWIJKEND, behoud=False).exists()
    qs.delete()
    return te_melden
