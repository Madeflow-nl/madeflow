"""Maak één levering van een vaste bestelling: de bestelstap van de generator.

Losgetrokken uit `generate.generate_due_order`, zodat een levering ook op een andere
dag dan haar ritmedag gemaakt kan worden met precies dezelfde regels, prijzen,
betaalweg, extra's en idempotency (PLAN_LEVERING_ANDERE_DAG COMMIT_2).

Wat hier NIET gebeurt: kiezen welke dag aan de beurt is, `next_run_date` doorschuiven
en de "staat klaar"-mail. Dat doet de aanroeper.

De bouwstenen (`_build_line_inputs`, de zoektocht met extra's, de meldingen) staan in
`generate.py`, dat deze module importeert; daarom de imports binnen de functies, net
als in `generate_uitzondering`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils import timezone

from accounts.utils import account_for_customer
from core.logging import get_logger
from orders.models import Order, OrderCreatedVia
from recurring_orders.models import OrderSchedule, ScheduleOrderLink, ScheduleTemplate
from recurring_orders.services.extra_lines import consume_extra_lines, lock_open_extra_lines
from recurring_orders.services.fulfilment_kwargs import fulfilment_kwargs_for_template
from recurring_orders.services.generate_uitzondering import (
    meld_niet_ingepland_aan_bakker,
    regels_als_input,
    wat_past,
)
from recurring_orders.services.regels_voor import regels_voor

if TYPE_CHECKING:
    from orders.services.order_create import OrderLineInput

logger = get_logger(__name__)


@dataclass(frozen=True)
class MaakUitkomst:
    """Wat `maak_levering` deed.

    - `order`: de bestelling van deze ritmedag, of None als er geen kwam.
    - `dag_klaar`: de ritmedag is afgehandeld, met of zonder bestelling. False alleen als
      de vaste bestelling zelf geen regels heeft: die dag blijft open staan.
    - `nieuw`: de bestelling is in deze aanroep gemaakt. False bij een herhaalde aanroep,
      dan hoort er geen tweede mail uit.
    """

    order: Order | None
    dag_klaar: bool
    nieuw: bool = False


@transaction.atomic
def maak_levering(
    schedule: OrderSchedule, run_date: date, leverdag: date, *, met_extras: bool = True
) -> MaakUitkomst:
    """Maak de bestelling van ritmedag `run_date`, te leveren op `leverdag`.

    Waarheids-contract:
    - `run_date` bepaalt de regels (weekdag-set, uitzondering), de idempotency-sleutel
      en de link; `leverdag` de afhaal- of bezorgdatum, dus ook besteltijd en capaciteit.
    - Staat er al een link op `run_date`, dan komt die bestelling terug, ook als zij
      vervallen is (de sleutel is verbruikt), en verandert er niets.
    - `met_extras` False laat open extra's staan: ze horen dan bij een andere levering.
    - Toetst niet of `leverdag` open is of al een andere levering heeft: dat doet de
      aanroeper.
    - Schrijft `last_generated_at`, niet `next_run_date`. Een fout van `create_order` op
      de vaste regels gaat omhoog en laat niets achter.
    """
    bestaand = (
        ScheduleOrderLink.objects.filter(schedule=schedule, run_date=run_date)
        .select_related("order")
        .first()
    )
    if bestaand is not None:
        return MaakUitkomst(bestaand.order, dag_klaar=True)
    template = schedule.template
    if template is None:
        return MaakUitkomst(None, dag_klaar=False)

    # Uitzondering op deze datum (fase B): overslaan maakt geen order, afwijkend
    # vervangt de vaste regels. Open extra's blijven bij overslaan staan.
    uitkomst = regels_voor(schedule, run_date)
    if uitkomst.overgeslagen:
        logger.info(
            "generate_due_order_uitzondering_overslaan",
            extra={"schedule_id": schedule.id, "run_date": run_date.isoformat()},
        )
        _markeer_afgehandeld(uitkomst.uitzondering)
        return MaakUitkomst(None, dag_klaar=True)

    from recurring_orders.services.generate import _build_line_inputs

    afwijkend = uitkomst.bron == "afwijkend"
    lines = (
        regels_als_input(uitkomst.regels) if afwijkend else _build_line_inputs(template, run_date)
    )
    if not lines:
        logger.warning(
            "generate_due_order_empty_template",
            extra={"schedule_id": schedule.id, "afwijkend": afwijkend},
        )
        if afwijkend:
            # Een afwijkende levering zonder geldige regels (producten weg) geldt als
            # overgeslagen, nooit als lege order.
            _markeer_afgehandeld(uitkomst.uitzondering)
        return MaakUitkomst(None, dag_klaar=afwijkend)

    order = _bestel(
        schedule, template, uitkomst, list(lines), run_date, leverdag, met_extras=met_extras
    )
    return MaakUitkomst(order, dag_klaar=True, nieuw=order is not None)


def _bestel(
    schedule: OrderSchedule,
    template: ScheduleTemplate,
    uitkomst: Any,
    lines: list[OrderLineInput],
    run_date: date,
    leverdag: date,
    *,
    met_extras: bool,
) -> Order | None:
    """Maak order, link en verbruik van extra's. None: er past niets, of geen betaalweg."""
    from recurring_orders.services.generate import (
        _build_line_inputs,
        _create_order_desnoods_zonder_extras,
        _KostIetsZonderBetaalweg,
        _meld_kost_iets_zonder_betaalweg,
        _meld_tekst_niet_meegenomen,
        _past,
        _zonder_betaalweg,
        _zonder_ongeldige_tekst,
    )

    # Eenmalige extra's (PLAN_EENMALIG_TOEVOEGEN): open regels gaan één keer mee
    # als gewone orderregels en worden na de order verbruikt. De rijen worden
    # gelockt zodat een gelijktijdige toevoeging niet half meegaat. De
    # idempotency-key blijft (schedule, run_date): een extra maakt nooit een
    # tweede order.
    extras = list(lock_open_extra_lines(schedule)) if met_extras else []
    # Per-klant korting: een zakelijke herhaalklant met webshop-account krijgt
    # zijn korting ook op de automatisch gegenereerde order. De generator
    # herberekent prijzen vers (geen bevroren kopie), dus de korting hoort mee.
    account = account_for_customer(schedule.customer)
    kwargs = _order_kwargs(schedule, template, run_date, leverdag)

    niet_ingepland: list[dict[str, int]] = []
    if uitkomst.bron == "afwijkend":
        # Besluit 3a: wat past gaat mee, de rest valt af (`generate_uitzondering`).
        lines, niet_ingepland = wat_past(
            lines,
            _build_line_inputs(template, run_date),
            lambda kandidaat: _past(kwargs, kandidaat, account),
        )
        if not lines:
            _markeer_uitzondering(uitkomst.uitzondering, None, niet_ingepland)
            logger.warning(
                "generate_due_order_uitzondering_past_niet",
                extra={"schedule_id": schedule.id, "run_date": run_date.isoformat()},
            )
            return None

    # Een tekst die niet meer mag (product staat geen tekst meer toe, of te lang): de
    # bestelling komt er zonder die tekst, en de bakker hoort het (koude blik 5, punt 2).
    lines, tekst_weg = _zonder_ongeldige_tekst(schedule.tenant, list(lines))
    zonder_betaalweg = _zonder_betaalweg(schedule, template)
    try:
        # Savepoint: een order die niet op nul uitvalt terwijl er geen betaalweg is,
        # rolt hier terug (ook zijn on_commit-mails), de rest van de run niet.
        with transaction.atomic():
            order, extras = _create_order_desnoods_zonder_extras(
                schedule, extras, list(lines), account=account, **kwargs
            )
            if zonder_betaalweg and order.total > 0:
                raise _KostIetsZonderBetaalweg(order.total)
    except _KostIetsZonderBetaalweg as stop:
        # Zoals de andere overslaan-paden: de uitzondering van deze dag is afgehandeld.
        if uitkomst.uitzondering is not None:
            _markeer_uitzondering(uitkomst.uitzondering, None, niet_ingepland)
        _meld_kost_iets_zonder_betaalweg(schedule, leverdag, stop.bedrag)
        return None
    if uitkomst.uitzondering is not None:
        _markeer_uitzondering(uitkomst.uitzondering, order, niet_ingepland)
        if niet_ingepland:
            meld_niet_ingepland_aan_bakker(order)

    ScheduleOrderLink.objects.create(schedule=schedule, order=order, run_date=run_date)
    consume_extra_lines(schedule, order, extras)
    if tekst_weg:
        _meld_tekst_niet_meegenomen(schedule, leverdag, tekst_weg)

    schedule.last_generated_at = timezone.now()
    schedule.save(update_fields=["last_generated_at", "updated_at"])
    return order


def _order_kwargs(
    schedule: OrderSchedule, template: ScheduleTemplate, run_date: date, leverdag: date
) -> dict[str, Any]:
    """De `create_order`-argumenten die niet van de regels afhangen."""
    from recurring_orders.services.generate import (
        _build_idempotency_key,
        _order_payment_method_for,
    )

    return dict(
        customer=schedule.customer,
        payment_method=_order_payment_method_for(template),
        tenant=schedule.tenant,
        # Prijscategorie van de klant zelf, niet de default "retail" (bug-fix
        # 2026-06-07): zakelijke herhaalklanten moeten hun eigen prijzen krijgen,
        # voor zowel gewone producten als optieprijzen-per-categorie.
        price_category_slug=schedule.customer.effective_price_category_slug,
        # Afhalen of bezorgen, plus de datum, de locatie en het adres die daarbij
        # horen. Eén bron, gedeeld met het incassopad.
        **fulfilment_kwargs_for_template(template, leverdag),
        notes=template.notes,
        idempotency_key=str(_build_idempotency_key(schedule.id, run_date)),
        skip_capacity_check=False,
        created_via=OrderCreatedVia.RECURRING_CRON,
        # COMMIT_58: de vastgelegde taal van de afspraak, nooit de taal of locale van de
        # worker; ook als de vrijgave intussen is ingetrokken.
        recorded_language=schedule.language,
    )


def _markeer_afgehandeld(uitzondering: Any) -> None:
    """De generator passeerde deze dag zonder bestelling: geen open keuze meer.

    De opruimstap meldt hem daarna nooit als "vervallen" (koude blik Fase B, bevinding 2).
    """
    if uitzondering is None:
        return
    uitzondering.afgehandeld_op = timezone.now()
    uitzondering.save(update_fields=["afgehandeld_op", "updated_at"])


def _markeer_uitzondering(
    uitzondering: Any, order: Order | None, niet_ingepland: list[dict[str, int]]
) -> None:
    """Leg vast wat de generator met de uitzondering deed (voor mail en agenda, COMMIT_14)."""
    uitzondering.toegepast_op_order = order
    uitzondering.niet_ingepland = niet_ingepland
    if order is None:
        uitzondering.afgehandeld_op = timezone.now()
    uitzondering.save(
        update_fields=["toegepast_op_order", "niet_ingepland", "afgehandeld_op", "updated_at"]
    )
    logger.info(
        "generate_due_order_uitzondering_toegepast",
        extra={
            "schedule_id": uitzondering.schedule_id,
            "run_date": uitzondering.run_date.isoformat(),
            "order_id": order.pk if order is not None else None,
            "niet_ingepland": niet_ingepland,
        },
    )
