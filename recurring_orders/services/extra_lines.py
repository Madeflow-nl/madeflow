"""Eenmalig iets extra's bij de eerstvolgende run van een vaste bestelling.

Een `ScheduleExtraLine` hangt aan "de eerstvolgende run", niet aan een datum
(PLAN_EENMALIG_TOEVOEGEN). Enige schrijflaag; fail-closed (ADR-0002 regel 2)
met dezelfde foutklassen als `template_edit`. De generator verbruikt open regels.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from django.db import IntegrityError, transaction
from django.db.models import QuerySet
from django.utils import timezone

from accounts.utils import account_for_customer
from core.logging import get_logger
from core.models.audit_log import ActorType
from notifications.email_queue.enqueue import enqueue
from recurring_orders.models import (
    EXTRA_LINE_MAX_QUANTITY,
    EXTRA_LINE_MIN_QUANTITY,
    ScheduleExtraLine,
)
from recurring_orders.schedule_helpers import first_run_after
from recurring_orders.services.order_link import dag_is_gedekt
from recurring_orders.services.template_edit import (
    InactiveScheduleError,
    InvalidProductForTemplateError,
)

if TYPE_CHECKING:
    from orders.models import Order, OrderLine
    from orders.services.order_create import OrderLineInput
    from products.models import Product
    from recurring_orders.models import OrderSchedule

logger = get_logger(__name__)


class InvalidExtraQuantityError(Exception):
    """Aantal valt buiten 1 t/m 20, ook na optellen bij een open regel."""


class ExtraLineConsumedError(Exception):
    """De regel zit al in een gemaakte bestelling en is niet meer weg te halen."""


class ProductNietLeverbaarError(Exception):
    """Product kan niet op de afhaaldag waar deze extra aan hangt."""


def open_extra_lines(schedule: OrderSchedule) -> QuerySet[ScheduleExtraLine]:
    """Open (nog niet verbruikte) extra's van dit schedule, tenant-gescoopt, op id.

    Leesvariant: haalt het product en zijn parent mee, want de bellers tonen
    namen en rekenen met de capaciteits-root. NIET gebruiken om te locken: zie
    `lock_open_extra_lines`.
    """
    qs: QuerySet[ScheduleExtraLine] = (
        ScheduleExtraLine.objects.for_tenant(schedule.tenant)
        .filter(schedule=schedule, consumed_at__isnull=True)
        .select_related("product__parent")
        .order_by("id")
    )
    return qs


def lock_open_extra_lines(schedule: OrderSchedule) -> QuerySet[ScheduleExtraLine]:
    """Zelfde rijen als `open_extra_lines`, maar gelockt en zonder joins.

    Waarom apart: `Product.parent` is nullable, dus `select_related("product__parent")`
    wordt een LEFT OUTER JOIN, en PostgreSQL weigert `FOR UPDATE` op de nullable
    kant daarvan ("cannot be applied to the nullable side of an outer join"). De
    testsuite draait op SQLite, waar `select_for_update` niets doet, dus die fout
    komt pas in productie boven en legt dan de hele generator stil. Deze variant
    lockt alleen de extra-rijen zelf; de bellers hebben aan `product_id` genoeg.
    """
    qs: QuerySet[ScheduleExtraLine] = (
        ScheduleExtraLine.objects.for_tenant(schedule.tenant)
        .filter(schedule=schedule, consumed_at__isnull=True)
        .order_by("id")
        .select_for_update()
    )
    return qs


def extra_gaat_mee_met(schedule: OrderSchedule) -> date:
    """Afhaaldatum waar een nieuwe extra aan hangt.

    Contract: `next_run_date` zolang die dag nog niet gedekt is; anders de
    eerste geplande afhaal erna. "Gedekt" is dezelfde vraag die de cron stelt
    (`order_link.dag_is_gedekt`), zodat de belofte op het moment van klaarzetten
    klopt met wat de cron dan zou maken. Raakt die dag daarna alsnog gedekt
    (bakker verzet een bestelling erheen), dan schuift de extra mee naar de
    volgende run, net als bij Sla over en Pauzeer (beslissing 1, 4 sep 2026).
    Een overgeslagen levering telt niet: de extra gaat naar de eerste die wel
    doorgaat (COMMIT_18). Geen klok, geen mutatie.
    """
    from recurring_orders.services.overgeslagen import (
        overgeslagen_dagen,
        volgende_niet_overgeslagen,
    )

    overgeslagen = overgeslagen_dagen(schedule)
    target = volgende_niet_overgeslagen(schedule, schedule.next_run_date, overgeslagen)
    if not dag_is_gedekt(schedule, target):
        return target
    erna = first_run_after(
        frequency=schedule.frequency,
        weekday_mask=list(schedule.weekday_mask or []),
        interval_days=schedule.interval_days,
        from_date=target,
        until_date=target,
    )
    return volgende_niet_overgeslagen(schedule, erna, overgeslagen)


def _gevraagd_per_root(lines: list[tuple[Product, int]]) -> dict[int, tuple[Product, int]]:
    """Tel de gevraagde aantallen op per capaciteits-root (parent voor varianten)."""
    per_root: dict[int, tuple[Product, int]] = {}
    for product, aantal in lines:
        root = product.capacity_root
        _, eerder = per_root.get(root.pk, (root, 0))
        per_root[root.pk] = (root, eerder + aantal)
    return per_root


def _valideer_volledige_capaciteit(
    lines: list[tuple[Product, int]], run_date: date, tenant: Any
) -> None:
    """Toets de gevraagde regels tegen ALLE capaciteitslagen op `run_date`.

    Waarom niet de dag-check uit `template_edit`: die kent alleen de dag-laag
    (dag-override en `daily_capacity`). `create_order` toetst straks via
    `check_and_reserve` ook de week-cap, de periode-limiet, de deegpot en de
    voorraad-muur. Een extra die alleen door de dag-check komt, laat de order
    daarna alsnog klappen; dan is de zeef fail-open en krijgt de klant niets.
    `get_effective_available` is de read-only kant van precies die lagen.

    De planningslagen tellen per root (de familie samen), de voorraad per
    product: een variant met een eigen pot wordt daarna apart getoetst, net als
    in `create_order` (`aantallen_per_pot` + `voorraad_tekorten`).
    """
    from products.services.availability import get_effective_available
    from products.services.stock_layer import aantallen_per_pot, voorraad_tekorten
    from recurring_orders.services.template_edit import CapacityExceededError

    tekorten = [
        (str(root), gevraagd, beschikbaar)
        for root, gevraagd in _gevraagd_per_root(lines).values()
        if (beschikbaar := get_effective_available(root, run_date, tenant)) is not None
        and gevraagd > beschikbaar
    ]
    tekorten.extend(
        (t.naam, t.gevraagd, t.beschikbaar)
        for t in voorraad_tekorten(aantallen_per_pot(lines), tenant)
    )
    if tekorten:
        naam, gevraagd, beschikbaar = tekorten[0]
        raise CapacityExceededError(
            f"Voor product '{naam}' is op {run_date.isoformat()} nog {max(beschikbaar, 0)} "
            f"beschikbaar, je hebt er {gevraagd} nodig."
        )


def _ensure_schedule_accepts_extra(schedule: OrderSchedule) -> None:
    """Alleen een lopende afspraak met template neemt een extra aan."""
    if not schedule.is_active or schedule.awaiting_confirmation:
        raise InactiveScheduleError(
            f"Schedule {schedule.pk} loopt niet; eerst hervatten of bevestigen."
        )
    if schedule.template is None:
        raise ValueError(f"Schedule {schedule.pk} heeft geen ScheduleTemplate.")


def _ensure_product_in_assortment(schedule: OrderSchedule, product: Product) -> None:
    """Product moet bij dezelfde tenant horen en actief zijn (zelfde regel als Wijzig)."""
    from products.models import Product as ProductModel

    in_assortment = (
        product.tenant_id == schedule.tenant_id
        and ProductModel.objects.for_tenant(schedule.tenant)
        .filter(pk=product.pk, is_active=True)
        .exists()
    )
    if not in_assortment:
        raise InvalidProductForTemplateError(
            f"Product {product.pk} bestaat niet in tenant {schedule.tenant_id} of is inactief."
        )
    # Anders wordt de extra opgeslagen en bij elke generatie weggelaten.
    from products.services.bestelbaar import weiger_hoofdproduct_met_varianten

    try:
        weiger_hoofdproduct_met_varianten(schedule.tenant, [product.pk])
    except ValueError as err:
        raise InvalidProductForTemplateError(str(err)) from err
    # Dezelfde productregels als de checkout: geen alleen-kassa, geen workshop op rekening.
    from orders.services.product_rules import ensure_customer_products_allowed

    betaalwijze = schedule.template.payment_method if schedule.template else ""
    try:
        ensure_customer_products_allowed(schedule.tenant, [product.pk], betaalwijze)
    except ValueError as err:
        raise InvalidProductForTemplateError(str(err)) from err


def _ensure_product_heeft_prijs(schedule: OrderSchedule, product: Product) -> None:
    """Weiger een product zonder bruikbare prijs voor deze klant.

    `create_order` gooit hier een `ValidationError` (geen prijs in de categorie,
    of daar op niet-beschikbaar gezet). De generator vangt die af en laat de extra
    dan vallen, elke run opnieuw: de regel blijft eeuwig staan terwijl de klant een
    bevestigingsmail heeft die iets anders belooft. Zelfde reden als bij de
    besteltijd: wat structureel niet kan, hoort de deur niet binnen te laten.
    """
    from recurring_orders.services.mandate_overview import amount_for_line

    proef = ScheduleExtraLine(
        tenant=schedule.tenant, schedule=schedule, product=product, quantity=1
    )
    if amount_for_line(proef, schedule.customer) is None:
        raise ProductNietLeverbaarError(
            f"{product.name} heeft op dit moment geen prijs voor jouw account. "
            f"Neem contact met ons op, dan zetten we het voor je klaar."
        )


def _ensure_product_leverbaar_op(schedule: OrderSchedule, product: Product, op_datum: date) -> None:
    """Weiger een product dat op die afhaaldag niet gebakken of niet meer besteld kan worden.

    Waarom aan de deur: `create_order` weigert hetzelfde verderop, maar daar telt
    het voor de HELE bestelling. Een product dat op die dag niet kan, zou de vaste
    bestelling van die week dus meeslepen; de klant krijgt dan niets. Zelfde bron
    als de order-creatie (`is_available_on` plus de besteltijd-ondergrens), zodat
    de twee lagen niet uit elkaar lopen.
    """
    from orders.services.cutoff import is_pickup_date_too_early
    from pricing.services import get_effective_cutoff

    if not product.is_available_on(op_datum):
        raise ProductNietLeverbaarError(
            f"{product.name} is niet leverbaar op {op_datum.strftime('%d-%m-%Y')}."
        )

    customer = schedule.customer
    account = account_for_customer(customer) if customer else None
    cutoff = get_effective_cutoff(schedule.tenant, customer.price_category, account)
    product_min = product.effective_min_order_cutoff_days()
    if product_min is None:
        return

    # De bestelling van een herhaling wordt niet vandaag gemaakt maar
    # `recurring_order_advance_days` voor de afhaal. Een product met een langere
    # besteltijd dan dat venster haalt het dus NOOIT, hoe ver vooruit de klant
    # het ook klaarzet: de generator zou hem elke run opnieuw laten vallen en de
    # extra bleef eeuwig staan, met een bevestigingsmail die iets anders beloofde.
    venster = getattr(schedule.tenant, "recurring_order_advance_days", 7) or 7
    if product_min > venster:
        raise ProductNietLeverbaarError(
            f"{product.name} heeft {product_min} dagen besteltijd. Vaste bestellingen maken we "
            f"{venster} dagen vooraf, dus dit product kan niet eenmalig mee."
        )

    if is_pickup_date_too_early(
        op_datum,
        timezone.localtime(),
        cutoff.cutoff_time,
        cutoff.order_cutoff_days,
        product_min,
    ):
        raise ProductNietLeverbaarError(
            f"{product.name} moet je eerder bestellen; voor {op_datum.strftime('%d-%m-%Y')} "
            f"lukt het niet meer."
        )


def _ensure_quantity_in_range(quantity: int) -> None:
    if not EXTRA_LINE_MIN_QUANTITY <= quantity <= EXTRA_LINE_MAX_QUANTITY:
        raise InvalidExtraQuantityError(
            f"Aantal moet tussen {EXTRA_LINE_MIN_QUANTITY} en {EXTRA_LINE_MAX_QUANTITY} liggen, "
            f"niet {quantity}."
        )


def _requested_lines_with_extra(
    schedule: OrderSchedule, product: Product, quantity: int, afhaaldatum: date
) -> list[tuple[Product, int]]:
    """Template-regels plus open extra's plus de nieuwe extra: wat de volgende run vraagt.

    De vaste regels zijn die van `afhaaldatum` (`regels_voor.vaste_regels_voor`).
    """
    from recurring_orders.services.regels_voor import vaste_regels_voor

    template = schedule.template
    assert template is not None  # bewaakt door _ensure_schedule_accepts_extra
    regels = vaste_regels_voor(template.lines.select_related("product__parent").all(), afhaaldatum)
    lines: list[tuple[Product, int]] = [(line.product, line.quantity) for line in regels.regels]
    lines.extend((extra.product, extra.quantity) for extra in open_extra_lines(schedule))
    lines.append((product, quantity))
    return lines


def log_extra_activity(
    schedule: OrderSchedule,
    extra: ScheduleExtraLine,
    actor_user: Any | None,
    action: str,
    *,
    details: dict[str, Any] | None = None,
) -> None:
    """Support-snapshot van een extra-mutatie; faalt nooit de mutatie zelf."""
    from core.services.activity_log import log_activity

    try:
        log_activity(
            tenant=schedule.tenant,
            actor=actor_user,
            action=action,
            target_type="order_schedule",
            target_id=schedule.pk,
            target_label=schedule.customer.name,
            changes={"product_id": extra.product_id, "quantity": extra.quantity, **(details or {})},
        )
    except Exception:
        logger.exception("extra_line_activity_log_failed", schedule_id=schedule.pk, action=action)


def _enqueue_extra_confirmation(schedule: OrderSchedule, extra: ScheduleExtraLine) -> None:
    """Eén bevestiging per klaargezette hoeveelheid, na de commit in de wachtrij.

    De idempotency-key draagt schedule, extra EN het aantal. Dezelfde knop twee
    keer indrukken (netwerk, dubbelklik) levert dezelfde sleutel en dus één mail;
    telt de klant er bewust eentje bij, dan is het aantal anders en krijgt hij een
    nieuwe bevestiging met het juiste bedrag. Zonder het aantal in de sleutel bleef
    de klant zitten met een mail die te weinig noemt terwijl er meer wordt
    afgerekend. Geen e-mailadres betekent geen mail (fail-safe, geen crash).
    """
    recipient = schedule.customer.email if schedule.customer else ""
    if not recipient:
        logger.info("extra_confirmation_skipped_no_email", schedule_id=schedule.pk)
        return
    sleutel = f"recurring-extra:{schedule.pk}:{extra.pk}:{extra.quantity}"

    def _na_commit() -> None:
        from notifications.services.communication_context import context_voor_queue

        # Taal van de vaste bestelling, niet van wie het extraatje klaarzet (COMMIT_78C002).
        enqueue(
            tenant_id=schedule.tenant_id,
            mail_type="recurring_extra_added",
            recipient=recipient,
            context_ids={"extra_id": extra.pk},
            idempotency_key=sleutel,
            communication_context=context_voor_queue(
                tenant=schedule.tenant, event_key=sleutel, recipient=recipient, schedule=schedule
            ),
        )

    transaction.on_commit(_na_commit)


def add_extra_line(
    schedule: OrderSchedule,
    product: Product,
    quantity: int,
    *,
    actor_user: Any | None = None,
    actor_type: str = ActorType.CUSTOMER,
) -> ScheduleExtraLine:
    """Zet `quantity` x `product` eenmalig klaar voor de eerstvolgende run.

    Contract:
        - Bestaat er al een open regel voor dit product, dan telt het aantal op;
          er ontstaat nooit een tweede open regel (partial unique in de DB).
        - Weigert fail-closed: schedule gestopt of wachtend (`InactiveScheduleError`),
          product niet in het assortiment (`InvalidProductForTemplateError`), aantal
          of opgetelde som buiten 1 t/m 20 (`InvalidExtraQuantityError`), dagcap
          van de run waar de extra aan hangt vol (`CapacityExceededError`, template
          plus open extra's plus deze samen).
        - Schrijft `recurring_extra_added` in de activity-log.
    """
    from recurring_orders.services.extra_in_order import probeer_in_klaarstaande_bestelling

    _ensure_schedule_accepts_extra(schedule)
    _ensure_quantity_in_range(quantity)
    _ensure_product_in_assortment(schedule, product)
    in_bestelling = probeer_in_klaarstaande_bestelling(
        schedule, product, quantity, actor_user=actor_user, actor_type=actor_type
    )
    if in_bestelling is not None:
        return in_bestelling
    afhaaldatum = extra_gaat_mee_met(schedule)
    _ensure_product_leverbaar_op(schedule, product, afhaaldatum)
    _ensure_product_heeft_prijs(schedule, product)

    with transaction.atomic():
        # De capaciteitscheck hoort binnen dezelfde transactie als het lezen en
        # schrijven van de rijen: buiten de transactie is het check-then-act en
        # kunnen twee gelijktijdige verzoeken samen over de dagcap heen.
        extra = lock_open_extra_lines(schedule).filter(product=product).first()
        _valideer_volledige_capaciteit(
            _requested_lines_with_extra(schedule, product, quantity, afhaaldatum),
            afhaaldatum,
            schedule.tenant,
        )
        if extra is None:
            # Twee gelijktijdige eerste keuzes vinden allebei geen rij om te
            # grendelen; de partial unique laat er maar een door. De verliezer
            # telt alsnog op in plaats van de klant een 500 te tonen.
            try:
                with transaction.atomic():
                    extra = ScheduleExtraLine.objects.create(
                        tenant=schedule.tenant,
                        schedule=schedule,
                        product=product,
                        quantity=quantity,
                        created_by_actor=actor_type,
                    )
            except IntegrityError:
                extra = lock_open_extra_lines(schedule).filter(product=product).first()
                if extra is None:
                    raise
                _ensure_quantity_in_range(extra.quantity + quantity)
                extra.quantity += quantity
                extra.save(update_fields=["quantity"])
        else:
            _ensure_quantity_in_range(extra.quantity + quantity)
            extra.quantity += quantity
            extra.save(update_fields=["quantity"])
        log_extra_activity(schedule, extra, actor_user, "recurring_extra_added")
        _enqueue_extra_confirmation(schedule, extra)
    return extra


def remove_extra_line(
    extra: ScheduleExtraLine,
    *,
    actor_user: Any | None = None,
    actor_type: str = ActorType.CUSTOMER,
) -> None:
    """Haal een open extra weer weg; een verbruikte regel is historiek en blijft.

    Contract: `ExtraLineConsumedError` als `consumed_at` gevuld is (met een eigen
    melding als hij al uit zijn bestelling gehaald was). Schrijft
    `recurring_extra_removed` in de activity-log. Geen mail (beslissing 2).
    Zit de extra via de kaart al in een klaarstaande bestelling, dan haalt
    `extra_in_order` hem daar uit (zolang die niet vastligt).
    """
    from recurring_orders.services.extra_in_order import haal_weg_als_in_bestelling

    if haal_weg_als_in_bestelling(extra, actor_user=actor_user, actor_type=actor_type):
        return
    with transaction.atomic():
        # Binnen de transactie opnieuw lezen MET grendel: tussen het ophalen door
        # de view en dit moment kan de generator de regel verbruikt hebben. Op de
        # oude staat afgaan zou hem verwijderen terwijl het product al op de
        # gemaakte en gefactureerde bestelling staat.
        vers = (
            ScheduleExtraLine.objects.for_tenant(extra.tenant)
            .select_for_update()
            .filter(pk=extra.pk)
            .first()
        )
        if vers is None:
            raise ExtraLineConsumedError("Deze eenmalige regel bestaat niet meer.")
        if vers.consumed_at is not None and vers.consumed_order_id is None:
            # Verbruikt maar losgemaakt: de klant of balie haalde hem al uit de
            # bestelling (`extra_regel_bewaking`); een oude kaart ziet dat nog niet.
            raise ExtraLineConsumedError(
                f"{vers.quantity}x {vers.product.name} is al uit je bestelling gehaald."
            )
        if vers.consumed_at is not None:
            raise ExtraLineConsumedError(
                f"{vers.quantity}x {vers.product.name} staat al op de bestelling die we voor je "
                f"hebben klaargezet, dus die gaat mee. Neem contact met ons op als dat niet klopt."
            )
        schedule = vers.schedule
        log_extra_activity(schedule, vers, actor_user, "recurring_extra_removed")
        vers.delete()
        extra = vers
    logger.info("recurring_extra_removed", schedule_id=schedule.pk, actor_type=actor_type)


def regels_met_extras(
    regels: list[OrderLineInput], extras: list[ScheduleExtraLine]
) -> list[OrderLineInput]:
    """Tel open extra's op bij de invoerregels voor `create_order` (prijs komt live).

    Contract: een extra van een product dat al als gewone regel (zonder opties of
    eigen tekst) in `regels` staat, telt op bij die regel; anders komt er een
    nieuwe regel bij. Zo krijgt een bestelling nooit twee regels van hetzelfde
    product, want die kan de klant in Mijn bestellingen niet meer wijzigen
    (`price_customer_lines` weigert dat). Zelfde samenvoeging als een extra via de
    kaart (`add_order_line`, R8.3). `regels` zelf blijft ongewijzigd.
    """
    from dataclasses import replace

    from orders.services.order_create import OrderLineInput

    uit = list(regels)
    for extra in extras:
        plek = next(
            (
                i
                for i, regel in enumerate(uit)
                if regel.product_id == extra.product_id
                and not regel.selected_option_ids
                and not regel.custom_text
            ),
            None,
        )
        if plek is None:
            uit.append(OrderLineInput(product_id=extra.product_id, quantity=extra.quantity))
        else:
            uit[plek] = replace(uit[plek], quantity=uit[plek].quantity + extra.quantity)
    return uit


def _regels_van_extras(order: Order, extras: list[ScheduleExtraLine]) -> dict[int, OrderLine]:
    """Welke orderregel de generator voor elke extra gebruikte, per extra-id.

    Door `regels_met_extras` staat elk extra-product op precies één gewone regel
    (zonder opties of eigen tekst): samengevoegd met de vaste regel of een eigen
    nieuwe. Dat is de regel van de extra.
    """
    gewoon = [r for r in order.lines.order_by("id") if not r.selected_options and not r.custom_text]
    gekoppeld: dict[int, OrderLine] = {}
    for extra in extras:
        regel = next((r for r in gewoon if r.product_id == extra.product_id), None)
        if regel is not None:
            gekoppeld[extra.pk] = regel
    return gekoppeld


def consume_extra_lines(
    schedule: OrderSchedule, order: Order, extras: list[ScheduleExtraLine]
) -> int:
    """Markeer precies de extra's die in `order` zijn meegegaan als verbruikt.

    Contract: alleen `extras` (de rijen die de generator in de regels stopte),
    nooit "alle open extra's op dit moment": een extra die tussen bouwen en
    verbruiken erbij kwam blijft open voor de run erna. Idempotent per rij:
    een al verbruikte rij wordt overgeslagen. Hoort in dezelfde transactie als
    de order. Logt `recurring_extra_consumed` met het ordernummer (systeemactie).

    Elke extra krijgt ook zijn eigen orderregel (`consumed_order_line`), net als
    een extra die via de kaart in een klaarstaande bestelling kwam. Zo toont de
    kaart hem, kan het kruisje hem eruit halen en blijft Wijzig eraf (koude blik
    ronde 4, bevinding 2). Geen passende regel gevonden: dan blijft het veld leeg.
    """
    now = timezone.now()
    consumed = 0
    regels = _regels_van_extras(order, [e for e in extras if e.consumed_at is None])
    for extra in extras:
        if extra.consumed_at is not None:
            continue
        extra.consumed_at = now
        extra.consumed_order = order
        extra.consumed_order_line = regels.get(extra.pk)
        extra.save(update_fields=["consumed_at", "consumed_order", "consumed_order_line"])
        log_extra_activity(
            schedule,
            extra,
            None,
            "recurring_extra_consumed",
            details={"order_number": order.order_number},
        )
        consumed += 1
    return consumed


def remove_extra_lines_for_stop(schedule: OrderSchedule, actor_user: Any | None) -> int:
    """Ruim alle open extra's op als de afspraak stopt; verbruikte blijven historiek.

    Contract: logt per regel `recurring_extra_removed` met reden `stopped`.
    Geen mail (de stop-mail dekt de hele afspraak).
    """
    removed = 0
    with transaction.atomic():
        for extra in list(lock_open_extra_lines(schedule)):
            log_extra_activity(
                schedule,
                extra,
                actor_user,
                "recurring_extra_removed",
                details={"reason": "stopped"},
            )
            extra.delete()
            removed += 1
    return removed
