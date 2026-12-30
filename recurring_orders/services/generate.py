"""Generate-pad voor recurring runs: cron roept `generate_due_order` aan.

`generate_due_order` beslist of er voor een due schedule iets te maken is en schuift
de afspraak door; `levering_maken.maak_levering` maakt de bestelling zelf:
- UUID5 deterministic idempotency-key op Order, zodat dubbele cron-runs niet
  twee orders aanmaken (DB-constraint vangt af).
- ScheduleOrderLink unique constraint op (schedule, run_date) als 2e vangnet.
- `transaction.atomic` zodat order + link + schedule-update consistent zijn.
- Mail-enqueue via email-queue, niet via notifications/services.py.
- `next_run_date` wordt geupdate via `schedule_helpers.calculate_next_run_date`.
- Verleden-datum-guard: ligt de afhaaldatum vóór vandaag, dan komt er geen order
  maar schuift de afspraak door naar de eerstvolgende afhaal vanaf vandaag.

Reads in deze module gaan nog via de oude `OrderSchedule.template_order`-FK.
COMMIT_7 zet dat om naar de nieuwe `OrderSchedule.template`-FK.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from core.logging import get_logger
from notifications.email_queue.enqueue import enqueue
from orders.models import Order
from orders.services.capacity_error import CapacityError
from orders.services.order_create import OrderLineInput, create_order
from recurring_orders.models import OrderSchedule, ScheduleTemplate
from recurring_orders.schedule_helpers import calculate_next_run_date, first_run_after
from recurring_orders.services.audit import log_next_run_date_changed
from recurring_orders.services.extra_lines import regels_met_extras
from recurring_orders.services.levering_maken import maak_levering
from recurring_orders.services.order_link import dag_is_gedekt

logger = get_logger(__name__)

_IDEMPOTENCY_NAMESPACE = uuid.NAMESPACE_DNS


def _build_idempotency_key(schedule_id: int, run_date: date) -> uuid.UUID:
    """Deterministische UUID5 voor een (schedule, run_date) combinatie.

    Telkens dezelfde input geeft dezelfde UUID. Wordt geplakt op Order's
    `idempotency_key` veld zodat de DB-constraint dubbele creatie blokkeert.
    """
    name = f"recurring-{schedule_id}-{run_date.isoformat()}"
    return uuid.uuid5(_IDEMPOTENCY_NAMESPACE, name)


def _extract_option_ids(selected_options: list[dict[str, Any]] | None) -> list[int]:
    """Pak de option-IDs uit een OrderLine.selected_options snapshot.

    Het snapshot-formaat (zie orders.services.order_create._resolve_selected_options)
    is `[{"id": str, "name": str, "price": str}, ...]`. Snapshots zonder "id"-key
    (mogelijk legacy data) worden stilzwijgend overgeslagen zodat cron niet stuk
    gaat op data-anomalie; prijzen worden bij `_resolve_selected_options` opnieuw
    server-side opgehaald.
    """
    if not selected_options:
        return []
    ids: list[int] = []
    for opt in selected_options:
        raw = opt.get("id") if isinstance(opt, dict) else None
        if raw is None:
            continue
        try:
            ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    return ids


def _order_payment_method_for(template: ScheduleTemplate) -> str:
    """De betaalwijze waarmee de cron-order wordt aangemaakt.

    Waarheids-contract:
    - ``direct_debit`` op de template levert altijd een ``on_account``-order op.
      De machtiging hangt aan de klant, niet aan de losse bestelling: het geld
      loopt via de maandfactuur, dus de order moet het gewone factuurspoor
      volgen (``billable()``, verzamelfactuur, herinneringen, boekhouding).
    - Elke andere waarde gaat ongewijzigd door.
    - Een lege betaalwijze valt terug op ``on_account`` (bestaand gedrag).

    Gevolg van de vertaling: de order gaat direct naar ``processing``
    (``_DIRECT_TRANSITION_METHODS`` in ``orders/services/order_creation_flow.py``)
    en er ontstaat nooit een onbetaalbare ``pending`` Mollie-order.
    """
    if template.payment_method == "direct_debit":
        return "on_account"
    return template.payment_method or "on_account"


def _build_line_inputs(
    template: ScheduleTemplate, run_date: date | None = None
) -> list[OrderLineInput]:
    """Reconstrueer OrderLineInput-lijst uit `ScheduleTemplate.lines`.

    Welke regels: `regels_voor.vaste_regels_voor` op `run_date` (de weekdag-set van
    die dag, anders de gedeelde regels). Zonder `run_date` de gedeelde regels.
    Uitzonderingen per datum past de generator hier nog niet toe (COMMIT_13).

    Sinds COMMIT_7: leest uit `ScheduleTemplateLine`, niet meer uit
    `OrderLine` via de oude `template_order`-FK. Opties worden meegenomen op
    basis van de snapshot-IDs; prijzen en namen worden bij ordercreatie
    opnieuw opgehaald via `_resolve_selected_options` (Product/ProductOption
    blijft source of truth).

    Een verzendregel op het sjabloon slaan we over (vangnet voor oude
    sjablonen): `create_order` zet die zelf bij een bezorgorder, anders
    betaalt de klant de bezorgkosten twee keer.
    """
    return [
        OrderLineInput(
            product_id=line.product_id,
            quantity=line.quantity,
            selected_option_ids=_extract_option_ids(line.selected_options),
            custom_text=line.custom_text,
        )
        for line in _vaste_regels(template, run_date)
        if not line.product.is_shipping_fee
    ]


def _vaste_regels(template: ScheduleTemplate, run_date: date | None) -> list[Any]:
    from recurring_orders.services.regels_voor import alleen_gedeeld, vaste_regels_voor

    regels = template.lines.select_related("product").order_by("id")
    if run_date is None:
        return alleen_gedeeld(regels)
    return vaste_regels_voor(regels, run_date).regels


#: Waarop een bestelling met extra's mag stuklopen zonder dat de vaste bestelling
#: sneuvelt. `ValidationError` hoort er bewust bij: `_get_product_price` gooit die
#: als een product geen prijs heeft in de prijscategorie van de klant of daar op
#: niet-beschikbaar staat. Zonder die klasse liep de hele run stuk op een extra,
#: bleef die extra open en klapte elke volgende run opnieuw.
_EXTRA_PAST_NIET = (ValueError, CapacityError, ValidationError)

#: Zoveel extra's nemen we hoogstens mee in de zoektocht naar wat past. De
#: zoektocht kost een poging per extra en elke poging schrijft alle regels, dus
#: het werk groeit kwadratisch. In de praktijk zijn het er een tot drie; deze rem
#: is er voor de afspraak waar iemand er dertig klaarzet. Wat erbuiten valt blijft
#: gewoon open staan voor de volgende run.
MAX_EXTRAS_IN_ZOEKTOCHT = 10


def _probeer_en_houd(
    kwargs: dict[str, Any], lines: list[OrderLineInput], account: Any
) -> Order | None:
    """Maak de bestelling met deze regels. Lukt het, dan blijft hij staan.

    Weigert `create_order`, dan rolt het savepoint terug: geen halve order, geen
    reserveringen, en de wachtrij-taken die onderweg gezet waren vervallen mee.
    """
    try:
        with transaction.atomic():
            order, _token = create_order(lines=lines, account=account, **kwargs)
    except _EXTRA_PAST_NIET:
        return None
    return order


def _past(kwargs: dict[str, Any], lines: list[OrderLineInput], account: Any) -> bool:
    """Zou de bestelling met deze regels mogen? Rolt altijd terug, ook bij succes.

    Alleen voor het zoeken naar de grootste set die past; het echte maken gebeurt
    daarna een keer met de winnende set.
    """

    class _Verkennen(Exception):
        pass

    try:
        with transaction.atomic():
            create_order(lines=lines, account=account, **kwargs)
            raise _Verkennen
    except _Verkennen:
        return True
    except _EXTRA_PAST_NIET:
        return False


def _create_order_desnoods_zonder_extras(
    schedule: OrderSchedule,
    extras: list[Any],
    template_lines: list[OrderLineInput],
    account: Any,
    **kwargs: Any,
) -> tuple[Order, list[Any]]:
    """Maak de bestelling met zoveel mogelijk extra's erbij, maar altijd de vaste regels.

    Waarom proberen en niet voorspellen: `create_order` is de enige plek die alle
    grenzen kent (beschikbaarheid, besteltijd, dag-, week- en periodecap, de
    deegpot als GROEP, voorraad) en die de capaciteitsrij grendelt. Elke poging om
    dat oordeel hier na te bouwen liep uiteen op een detail, en zo'n afwijking is
    fail-open: de extra glipt door en de HELE vaste bestelling wordt geweigerd,
    waarna de klant die week niets krijgt.

    Werkwijze: eerst alles in een keer, want dat is verreweg het gewone geval en
    kost dan precies een poging. Lukt dat niet, dan zoeken we met verkenningen
    (elk in een savepoint, dus zonder sporen) welke extra's samen wel passen, en
    maken we daarna de bestelling met die set. Wat niet past blijft open staan
    voor de eerstvolgende run. Klapt zelfs de kale template, dan gaat de fout
    omhoog: dan is er iets met de vaste bestelling zelf, en dat hoort niet stil
    te blijven.

    Returns: de order plus de extra's die er daadwerkelijk in zitten.
    """
    if not extras:
        order, _token = create_order(lines=template_lines, account=account, **kwargs)
        return order, []

    met_extras = _probeer_en_houd(kwargs, regels_met_extras(template_lines, extras), account)
    if met_extras is not None:
        return met_extras, extras

    # Volgorde is die waarin de klant ze klaarzette: de eerste keuze houdt voorrang.
    passend: list[Any] = []
    regels = list(template_lines)
    for extra in extras[:MAX_EXTRAS_IN_ZOEKTOCHT]:
        kandidaat = regels_met_extras(regels, [extra])
        if _past(kwargs, kandidaat, account):
            passend.append(extra)
            regels = kandidaat

    logger.info(
        "extras_gedeeltelijk_meegenomen",
        extra={
            "schedule_id": schedule.pk,
            "meegegaan": [e.pk for e in passend],
            "blijven_staan": [e.pk for e in extras if e not in passend],
        },
    )
    order, _token = create_order(lines=regels, account=account, **kwargs)
    return order, passend


@transaction.atomic
def generate_due_order(schedule: OrderSchedule) -> Order | None:
    """Maak een nieuwe order aan op basis van de schedule template.

    next_run_date semantiek (Beslissing 2026-05-12): `schedule.next_run_date`
    is de PICKUP-datum die de klant verwacht. Order krijgt `pickup_date` gelijk
    aan `next_run_date` zonder offset.

    Een afhaaldatum die al voorbij is levert nooit een order op: de afspraak
    schuift dan door naar de eerstvolgende afhaal vanaf vandaag en deze run
    wordt overgeslagen. Zie `_shift_stale_run_date`.

    Returns:
        De aangemaakte Order, of None als generatie is overgeslagen
        (delivery/counter niet ondersteund in v1, dubbele run, of een
        afhaaldatum in het verleden).
    """
    if _shift_stale_run_date(schedule) is not None:
        return None

    run_date = schedule.next_run_date

    # Sinds COMMIT_7: lees uit de nieuwe ScheduleTemplate-FK. Schedules zonder
    # template (non-pickup of dual-write-fail) worden fail-closed overgeslagen.
    template = schedule.template
    if template is None:
        logger.warning(
            "generate_due_order_no_template",
            extra={"schedule_id": schedule.id, "tenant": schedule.tenant_id},
        )
        return None

    # Eerste vangnet: is deze dag al gedekt, door een link op deze ritmedag of
    # door een bestelling die de bakker, de balie of de klant hierheen verzette
    # (`order_link.dag_is_gedekt`), dan geen tweede bestelling. Schuif de
    # afspraak door naar de volgende keer; anders blijft hij tot deze dag
    # voorbij is elk kwartier op dezelfde datum hangen.
    #
    # Behalve zolang de eerste incassobetaling nog loopt: mislukt die, dan hoort
    # de nieuwe poging op dezelfde dag te landen (`first_confirmable_run_date`
    # start bij `next_run_date`), en na de betaling zet
    # `activate_schedule_after_mandate` de datum zelf goed.
    if dag_is_gedekt(schedule, run_date):
        logger.info(
            "generate_due_order_already_linked",
            extra={"schedule_id": schedule.id, "run_date": run_date.isoformat()},
        )
        if not _wacht_op_eerste_betaling(schedule):
            _advance_past(schedule, run_date)
        return None

    uitkomst = maak_levering(schedule, run_date, run_date)
    if uitkomst.dag_klaar:
        _advance_past(schedule, run_date)
    order = uitkomst.order
    if order is None:
        return None

    plan_klaar_mail(schedule, order, run_date)
    return order


def plan_klaar_mail(schedule: OrderSchedule, order: Order, run_date: date) -> None:
    """Zet na commit de "staat klaar"-mail klaar; één per (schedule, ritmedag)."""
    # audit: geen gebruikersactie - mail bij een order die de aanroeper maakte

    def _na_commit() -> None:
        from notifications.services.communication_context import context_voor_queue

        # Taal van de gemaakte order (= vastgelegde taal van de afspraak, COMMIT_78C002).
        sleutel = f"auto-recurring:{schedule.id}:{run_date.isoformat()}"
        enqueue(
            tenant_id=schedule.tenant_id,
            mail_type="auto_recurring_order_created",
            recipient=schedule.customer.email,
            context_ids={"order_id": order.id, "schedule_id": schedule.id},
            idempotency_key=sleutel,
            communication_context=context_voor_queue(
                tenant=schedule.tenant,
                event_key=sleutel,
                recipient=schedule.customer.email,
                order=order,
                schedule=schedule,
            ),
        )

    transaction.on_commit(_na_commit)


def _zonder_ongeldige_tekst(
    tenant: Any,
    lines: list[OrderLineInput],
) -> tuple[list[OrderLineInput], list[tuple[str, str]]]:
    """Haal een persoonlijke tekst weg die het product niet (meer) toelaat.

    Waarheids-contract: dezelfde toets als het wijzigpad (``schone_custom_text``). Een
    regel met een ongeldige tekst blijft staan, zonder tekst; de rest is ongewijzigd.
    Geeft ook (productnaam, tekst) terug van wat er weg is, voor de melding aan de
    bakker. Zonder teksten: geen query.
    """
    from dataclasses import replace

    from orders.services.custom_text_pricing import CustomTextPricingError, schone_custom_text
    from products.models import Product

    met_tekst = {line.product_id for line in lines if line.custom_text and line.product_id}
    if not met_tekst:
        return lines, []
    producten = Product.objects.for_tenant(tenant).in_bulk(list(met_tekst))
    uit: list[OrderLineInput] = []
    weg: list[tuple[str, str]] = []
    for line in lines:
        product = producten.get(line.product_id or 0)
        if line.custom_text and product is not None:
            try:
                schone_custom_text(product, line.custom_text)
            except CustomTextPricingError:
                weg.append((product.name, line.custom_text))
                line = replace(line, custom_text=None)
        uit.append(line)
    return uit, weg


def _meld_tekst_niet_meegenomen(
    schedule: OrderSchedule, run_date: date, weg: list[tuple[str, str]]
) -> None:
    """Meld de bakker dat een persoonlijke tekst niet op de bestelling kon.

    Contract: één melding per gegenereerde bestelling (backoffice, ``AlertService``),
    in een eigen savepoint; faalt nooit de cron. Noemt product en tekst, zodat de
    bakker hem met de hand kan toevoegen of de klant kan bellen.
    """
    # audit: geen gebruikersactie - cron-melding; de bestelling zelf is gemaakt
    from django.urls import reverse

    from alerts.models import Alert
    from alerts.services import AlertService

    naam = schedule.customer.name if schedule.customer else "een klant"
    regels = "; ".join(f'{product}: "{tekst}"' for product, tekst in weg)
    try:
        with transaction.atomic():
            AlertService.create(
                tenant=schedule.tenant,
                alert_type="recurring_tekst_niet_meegenomen",
                title=f"Persoonlijke tekst niet op vaste bestelling van {naam}"[
                    : Alert._meta.get_field("title").max_length
                ],
                message=(
                    f"De bestelling voor {run_date.strftime('%d-%m-%Y')} is gemaakt zonder "
                    f"deze tekst, omdat het product hem niet (meer) toelaat of hij te lang is: "
                    f"{regels}. Voeg hem zelf toe of neem contact op met de klant."
                ),
                link=reverse("customers:detail", args=[schedule.customer_id]) + "?tab=bestellingen",
                related_object_type="order_schedule",
                related_object_id=schedule.pk,
            )
    except Exception:  # noqa: BLE001 - een melding mag de cron nooit meenemen
        logger.exception("tekst_niet_meegenomen_alert_failed", schedule_id=schedule.pk)


class _KostIetsZonderBetaalweg(Exception):
    """Interne stop: deze order kost iets, maar de afspraak heeft geen betaalweg."""

    def __init__(self, bedrag: Any) -> None:
        super().__init__(str(bedrag))
        self.bedrag = bedrag


def _zonder_betaalweg(schedule: OrderSchedule, template: ScheduleTemplate) -> bool:
    """Is dit een afspraak die alleen mag lopen zolang hij niets kost?

    Waarheids-contract (besluiten van de productowner 14 nov 2026, 2a, en koude blik 3, 1a): True
    als de afspraak het kenmerk ``zonder_betaalweg_bedoeld`` draagt en de template op
    rekening staat. Het kenmerk is gezet toen hij bewust zonder betaalweg op rekening
    ging, omdat de bestelling de klant niets kostte (klant of bakker, zie
    ``create._zet_op_rekening_als_klant_niets_betaalt`` en
    ``create.kenmerk_na_betaalwijze``); het gaat uit bij incasso of als de bakker het
    rekening-vinkje aanzet. Bewust geen blik op de huidige accountstand of op wie de
    afspraak maakte: zonder kenmerk volgt een afspraak op rekening het gewone gedrag
    (order op rekening, factuur). Muteert niets, geen query.
    """
    return bool(schedule.zonder_betaalweg_bedoeld) and template.payment_method == "on_account"


def _meld_kost_iets_zonder_betaalweg(schedule: OrderSchedule, run_date: date, bedrag: Any) -> None:
    """Meld de bakker dat een levering is overgeslagen omdat hij iets kost.

    Contract: een melding in de backoffice (``AlertService``, hetzelfde patroon als
    ``mandate._meld_botsing_aan_de_bakker``), één open melding per afspraak: staat
    er al een ongelezen, dan komt er geen tweede bij. Faalt nooit de cron.
    """
    # audit: geen gebruikersactie - cron-melding; de overgeslagen dag zelf schuift door
    logger.warning(
        "generate_due_order_kost_iets_zonder_betaalweg",
        extra={"schedule_id": schedule.pk, "run_date": run_date.isoformat(), "bedrag": str(bedrag)},
    )
    alert_type = "recurring_kost_iets_zonder_betaalweg"
    try:
        # Eigen savepoint: een databasefout hier (Postgres breekt dan de transactie)
        # mag de rest van de cron-run niet meenemen.
        with transaction.atomic():
            _maak_melding_kost_iets(schedule, run_date, bedrag, alert_type)
    except Exception:  # noqa: BLE001 - een melding mag de cron nooit meenemen
        logger.exception("kost_iets_zonder_betaalweg_alert_failed", schedule_id=schedule.pk)


def _maak_melding_kost_iets(
    schedule: OrderSchedule, run_date: date, bedrag: Any, alert_type: str
) -> None:
    """Maak de melding, tenzij er al een ongelezen voor deze afspraak staat."""
    from django.urls import reverse

    from alerts.models import Alert
    from alerts.services import AlertService

    if (
        Alert.objects.for_tenant(schedule.tenant)
        .filter(
            alert_type=alert_type,
            related_object_type="order_schedule",
            related_object_id=schedule.pk,
            is_read=False,
        )
        .exists()
    ):
        return
    naam = schedule.customer.name if schedule.customer else "een klant"
    AlertService.create(
        tenant=schedule.tenant,
        alert_type=alert_type,
        # Afgekapt op de veldlengte van Alert.title: een lange klantnaam mag de
        # melding niet laten mislukken.
        title=f"Vaste bestelling van {naam} overgeslagen: er valt iets te betalen"[
            : Alert._meta.get_field("title").max_length
        ],
        message=(
            f"De levering van {run_date.strftime('%d-%m-%Y')} kost EUR {bedrag}. Deze vaste "
            "bestelling loopt op rekening zonder betaalweg, omdat hij bij het instellen "
            "niets kostte (100% korting). Er is geen bestelling gemaakt. Zet het "
            "rekening-vinkje van de klant aan als hij op factuur mag betalen, zet de "
            "korting terug, of laat de vaste bestelling opnieuw starten met "
            "automatische incasso."
        ),
        # Doorklikken naar de vaste bestellingen van de klant (tab Bestellingen).
        link=reverse("customers:detail", args=[schedule.customer_id]) + "?tab=bestellingen",
        related_object_type="order_schedule",
        related_object_id=schedule.pk,
    )


def _wacht_op_eerste_betaling(schedule: OrderSchedule) -> bool:
    """Staat er voor deze herhaling een machtiging die nog op de eerste betaling wacht?"""
    from payments.models import DirectDebitMandate

    wacht: bool = (
        DirectDebitMandate.objects.for_tenant(schedule.tenant)
        .filter(schedule=schedule, status=DirectDebitMandate.STATUS_PENDING)
        .exists()
    )
    return wacht


def _advance_past(schedule: OrderSchedule, run_date: date) -> None:
    """Zet next_run_date op de eerstvolgende ritmedag na `run_date`.

    Berekend vanaf `run_date` en niet vanaf de huidige waarde, zodat twee
    gelijktijdige runs op dezelfde uitkomst landen.
    """
    schedule.next_run_date = calculate_next_run_date(
        frequency=schedule.frequency,
        weekday_mask=schedule.weekday_mask,
        interval_days=schedule.interval_days,
        from_date=run_date,
    )
    schedule.save(update_fields=["next_run_date", "updated_at"])


def _shift_stale_run_date(schedule: OrderSchedule) -> date | None:
    """Verzet een afhaaldatum die al voorbij is naar de eerstvolgende afhaal.

    Er is geen inhaalorder: een gepasseerde afhaal is verlopen, punt. Zonder deze
    guard maakt de cron gewoon een order met een `pickup_date` in het verleden -
    `create_order` toetst de besteltijd alleen voor producten met een eigen
    ondergrens (`orders/services/order_create.py`), dus voor de meeste producten
    is dit de enige bescherming.

    Waarheids-contract:

    - Een afhaaldatum op of ná vandaag wordt niet aangeraakt; dan komt `None`
      terug en gaat de generatie gewoon door. De grens is "vóór vandaag", niet
      "vandaag".
    - Komt er een datum terug, dan is die weggeschreven én in `core.AuditLog`
      vastgelegd, en moet de caller deze run overslaan.
    - Deactiveert de afspraak nooit; hij verzet alleen de datum.
    - Fail-closed: gooit de frequentie-engine, dan blijft de datum staan en komt
      er `None` terug. De generatie eronder valt dan alsnog terug op de bestaande
      besteltijd-checks van `create_order`.
    """
    today = timezone.localdate()
    old_date = schedule.next_run_date
    if old_date >= today:
        return None

    try:
        new_date = first_run_after(
            frequency=schedule.frequency,
            weekday_mask=schedule.weekday_mask,
            interval_days=schedule.interval_days,
            from_date=old_date,
            # "tot en met gisteren": vandaag is een geldige afhaaldag.
            until_date=today - timedelta(days=1),
        )
    except ValueError:
        logger.exception(
            "generate_due_order_stale_date_shift_failed",
            extra={"schedule_id": schedule.id, "run_date": old_date.isoformat()},
        )
        return None

    schedule.next_run_date = new_date
    schedule.save(update_fields=["next_run_date", "updated_at"])
    log_next_run_date_changed(schedule=schedule, old_date=old_date, new_date=new_date)
    logger.info(
        "generate_due_order_stale_date_shifted",
        extra={
            "schedule_id": schedule.id,
            "tenant": schedule.tenant.slug,
            "old_run_date": old_date.isoformat(),
            "new_run_date": new_date.isoformat(),
        },
    )
    return new_date
