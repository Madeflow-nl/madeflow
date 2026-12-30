"""Eenmalige extra direct in de bestelling die al klaarstaat.

Staat de bestelling voor de eerstvolgende afhaal al klaar en mag hij nog
veranderen, dan hoort een extra dáár in, niet een week later
(PLAN_EENMALIG_IN_KLAARSTAANDE_BESTELLING, beslissing 1 bijgesteld 29 sep 2026).

Er komt hier geen tweede oordeel over cutoff, capaciteit of prijs: de cutoff is
`OrderEditService.can_edit`, de regel komt via `OrderEditService.add_order_line`
(prijs, btw, capaciteit, samenvoegen met een gelijke regel), de cadeauregels via
`ensure_customer_lines_allowed`. `add_order_line` is het balie-pad en slaat de
klant-cutoff over; daarom toetst deze module `can_edit` zelf, onder een grendel.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils import timezone

from core.models.audit_log import ActorType
from gifts.services.order_policy import ensure_customer_lines_allowed
from recurring_orders.models import OrderSchedule, ScheduleExtraLine
from recurring_orders.services.extra_lines import (
    _ensure_product_heeft_prijs,
    _ensure_product_in_assortment,
    _ensure_product_leverbaar_op,
    _ensure_quantity_in_range,
    _ensure_schedule_accepts_extra,
    log_extra_activity,
)
from recurring_orders.services.template_edit import (
    CapacityExceededError,
    InvalidProductForTemplateError,
)

if TYPE_CHECKING:
    from orders.models import Order
    from orders.models.order_line import OrderLine
    from products.models import Product
    from recurring_orders.services.levering import Levering


def _enqueue_aanpassing(
    schedule: OrderSchedule,
    order: Order,
    product: Product,
    quantity: int,
    richting: str,
    sleutel: str,
) -> None:
    """Eén mail "eenmalig aangepast" per aanpassing, na de commit in de wachtrij.

    De sleutel draagt order, extra-id, richting, aantal en het totaal erna: twee
    keer dezelfde klik geeft één mail, een bewuste tweede aanpassing een nieuwe.
    Geen e-mailadres betekent geen mail (fail-safe).
    """
    from notifications.email_queue.enqueue import enqueue

    recipient = schedule.customer.email if schedule.customer else ""
    if not recipient:
        return
    idempotency_key = f"recurring-order-adjusted:{order.pk}:{sleutel}"

    def _na_commit() -> None:
        from notifications.services.communication_context import context_voor_queue

        # Taal van de aangepaste order, niet van wie hem aanpast (COMMIT_78C002).
        enqueue(
            tenant_id=schedule.tenant_id,
            mail_type="recurring_order_adjusted",
            recipient=recipient,
            context_ids={
                "order_id": order.pk,
                "schedule_id": schedule.pk,
                "product_id": product.pk,
                "quantity": quantity,
                "richting": richting,
            },
            idempotency_key=idempotency_key,
            communication_context=context_voor_queue(
                tenant=schedule.tenant,
                event_key=idempotency_key,
                recipient=recipient,
                order=order,
                schedule=schedule,
            ),
        )

    transaction.on_commit(_na_commit)


class BestellingLigtVastError(Exception):
    """De klaarstaande bestelling kan (niet meer) door de klant worden aangevuld."""


def _vergrendel(schedule: OrderSchedule, order: Order) -> Order:
    """Grendel eerst het schedule, dan de order, en toets of de order nog aan te vullen is.

    Zelfde volgorde als de generator. Onder de grendel opnieuw: tussen het lezen
    van de kaart en deze klik kan de cutoff verstreken zijn, de order afgerond,
    of de koppeling met dit schedule weg. Fail-closed.
    """
    from orders.models import Order as OrderModel
    from recurring_orders.services.levering import levering_te_wijzigen

    OrderSchedule.objects.for_tenant(schedule.tenant).select_for_update().get(pk=schedule.pk)
    vers: Order | None = (
        OrderModel.objects.for_tenant(schedule.tenant)
        .select_for_update()
        .filter(pk=order.pk, schedule_link__schedule=schedule)
        .first()
    )
    if vers is None or not levering_te_wijzigen(vers) or vers.payment_method == "mollie":
        raise BestellingLigtVastError(
            "Deze bestelling kun je niet meer aanvullen. Wat je toevoegt gaat mee met de keer erna."
        )
    return vers


def _regel_erbij(
    order: Order,
    product: Product,
    quantity: int,
    actor_user: Any | None,
    actor_type: str,
    *,
    option_ids: list[int] | None = None,
    custom_text: str | None = None,
) -> OrderLine:
    """Zet de regel in de order via het bestaande pad; vertaal een weigering naar de extra-fouten.

    `option_ids` en `custom_text`: van de vaste regel (Wijzig, 3b); een eenmalige
    extra heeft ze niet.
    """
    from orders.models.order_line import OrderLine as OrderLineModel
    from orders.services.order_edit import OrderEditNotAllowed, OrderEditService

    # Vrije regels (zonder product) doen niet mee in de cadeau- en productregels.
    gewenst = [
        (line.product_id, line.quantity)
        for line in order.lines.all()
        if line.product_id is not None
    ]
    gewenst.append((product.pk, quantity))
    try:
        ensure_customer_lines_allowed(order, gewenst)
    except OrderEditNotAllowed as err:
        raise InvalidProductForTemplateError(str(err)) from err
    try:
        resultaat = OrderEditService().add_order_line(
            order,
            product.pk,
            quantity,
            actor_user=actor_user,
            actor_type=actor_type,
            selected_option_ids=option_ids or None,
            custom_text=custom_text,
        )
    except ValueError as err:
        raise CapacityExceededError(str(err)) from err
    return OrderLineModel.objects.get(pk=resultaat["line"]["id"], order=order)


def voeg_extra_toe_aan_bestelling(
    schedule: OrderSchedule,
    product: Product,
    quantity: int,
    *,
    actor_user: Any | None,
    actor_type: str = ActorType.CUSTOMER,
    levering: Levering,
) -> ScheduleExtraLine:
    """Zet `quantity` x `product` eenmalig in de klaarstaande bestelling van `levering`.

    Contract:
        - Alleen als `levering` een klaarstaande order heeft die nog aan te vullen
          is; onder de grendel opnieuw getoetst. Anders `BestellingLigtVastError`
          en er verandert niets.
        - Dezelfde deur-checks als een gewone extra (assortiment, leverbaar op die
          dag, prijs, aantal 1 t/m 20, ook opgeteld), op de datum van die order.
        - De regel komt via `add_order_line`; die voegt samen met een gelijke
          regel (zelfde product, prijs en opties). Capaciteit vol:
          `CapacityExceededError`, cadeau: `InvalidProductForTemplateError`.
        - De extra staat daarna als verbruikt met order en orderregel; nog een
          keer hetzelfde product hoogt die extra op.
        - Logt `recurring_extra_added_to_order`. Alles in één transactie.
    """
    if levering.doel is None or not levering.doel_aan_te_vullen or levering.doel_datum is None:
        raise BestellingLigtVastError(
            "Deze bestelling kun je niet meer aanvullen. Wat je toevoegt gaat mee met de keer erna."
        )
    _ensure_schedule_accepts_extra(schedule)
    _ensure_quantity_in_range(quantity)
    _ensure_product_in_assortment(schedule, product)
    _ensure_product_leverbaar_op(schedule, product, levering.doel_datum)
    _ensure_product_heeft_prijs(schedule, product)
    from orders.services.kleine_bestelling import herreken_toeslag

    with transaction.atomic():
        order = _vergrendel(schedule, levering.doel)
        extra: ScheduleExtraLine | None = (
            ScheduleExtraLine.objects.for_tenant(schedule.tenant)
            .select_for_update()
            # Alleen een eerdere kaart-extra (met orderregel) optellen; een extra die de
            # generator al in deze order zette blijft zijn eigen rij (koude blik 5).
            .filter(
                schedule=schedule,
                product=product,
                consumed_order=order,
                consumed_order_line__isnull=False,
            )
            .first()
        )
        if extra is not None:
            _ensure_quantity_in_range(extra.quantity + quantity)
        regel = _regel_erbij(order, product, quantity, actor_user, actor_type)
        if herreken_toeslag(order):
            order.recalculate_totals()
        if extra is None:
            extra = ScheduleExtraLine.objects.create(
                tenant=schedule.tenant,
                schedule=schedule,
                product=product,
                quantity=quantity,
                created_by_actor=actor_type,
                consumed_at=timezone.now(),
                consumed_order=order,
                consumed_order_line=regel,
            )
        elif extra.consumed_order_line_id == regel.pk:
            extra.quantity += quantity
            extra.save(update_fields=["quantity"])
        else:
            # Andere orderregel (bijv. de prijs veranderde tussendoor, dus geen
            # samenvoegen): eigen extra-rij, zodat elk kruisje precies zijn eigen regel
            # raakt (koude blik ronde 2, bevinding 5).
            extra = ScheduleExtraLine.objects.create(
                tenant=schedule.tenant,
                schedule=schedule,
                product=product,
                quantity=quantity,
                created_by_actor=actor_type,
                consumed_at=timezone.now(),
                consumed_order=order,
                consumed_order_line=regel,
            )
        log_extra_activity(
            schedule,
            extra,
            actor_user,
            "recurring_extra_added_to_order",
            details={"order_number": order.order_number or ""},
        )
        _enqueue_aanpassing(
            schedule,
            order,
            product,
            quantity,
            "erbij",
            f"{extra.pk}:erbij:{quantity}:{extra.quantity}",
        )
    return extra


def _verlaag_of_verwijder(
    order: Order, regel: OrderLine, aantal: int, actor_user: Any | None, actor_type: str
) -> None:
    """Haal `aantal` stuks van de regel af; is er niets meer over, dan gaat de regel weg.

    De regel kan samengevoegd zijn met een vaste regel (R8.3-dedup in
    `add_order_line`), dus nooit de hele regel weghalen als er meer op staat dan
    de extra. De prijs per stuk blijft; het totaal volgt dezelfde berekening als
    het samenvoeg-pad van `add_order_line`.
    """
    from recurring_orders.services.extra_regel_bewaking import eigen_regelwijziging

    # Extra en regel gaan hier samen; de bewaking van de orderregel kijkt niet mee.
    with eigen_regelwijziging():
        _verlaag_of_verwijder_stil(order, regel, aantal, actor_user, actor_type)


def _verlaag_of_verwijder_stil(
    order: Order, regel: OrderLine, aantal: int, actor_user: Any | None, actor_type: str
) -> None:
    from orders.services.audit import log_order_line_quantity_changed, log_order_line_removed
    from orders.services.order_line_pricing import _calculate_line_prices

    if regel.quantity <= aantal:
        log_order_line_removed(
            order,
            removed_line_data={
                "id": regel.pk,
                "product_id": regel.product_id,
                "quantity": regel.quantity,
                "unit_price": str(regel.unit_price),
            },
            actor_user=actor_user,
            actor_type=actor_type,
        )
        regel.delete()
        return
    oud = regel.quantity
    categorie = getattr(order.customer, "price_category", None)
    incl = categorie.display_incl_vat if categorie is not None else True
    _, totaal, btw = _calculate_line_prices(
        price=regel.unit_price,
        quantity=oud - aantal,
        vat_rate=regel.tax_rate or Decimal("0.00"),
        display_incl_vat=incl,
    )
    regel.quantity = oud - aantal
    regel.total_price = totaal
    regel.total_tax = btw
    regel.save(update_fields=["quantity", "total_price", "total_tax"])
    log_order_line_quantity_changed(
        order, regel, oud, regel.quantity, actor_user=actor_user, actor_type=actor_type
    )


def haal_extra_weg_uit_bestelling(
    extra: ScheduleExtraLine,
    *,
    actor_user: Any | None,
    actor_type: str = ActorType.CUSTOMER,
) -> None:
    """Haal een extra die al in de klaarstaande bestelling zit er weer uit.

    Contract:
        - Alleen zolang die bestelling nog aan te vullen is; onder de grendel
          (schedule, order, extra) getoetst. Anders `BestellingLigtVastError`
          en er verandert niets.
        - Precies `extra.quantity` stuks van `consumed_order_line` af, nooit een
          vaste regel met hetzelfde product. Is die regel intussen weg, dan
          verdwijnt alleen de extra.
        - Logt `recurring_extra_removed_from_order`; de extra-rij verdwijnt.
    """
    from orders.models.order_line import OrderLine as OrderLineModel

    schedule = extra.schedule
    if extra.consumed_order is None:
        raise BestellingLigtVastError("Deze eenmalige regel zit niet in een bestelling.")
    with transaction.atomic():
        order = _vergrendel(schedule, extra.consumed_order)
        vers = (
            ScheduleExtraLine.objects.for_tenant(schedule.tenant)
            .select_for_update()
            .filter(pk=extra.pk, schedule=schedule, consumed_order=order)
            .first()
        )
        if vers is None:
            raise BestellingLigtVastError("Deze eenmalige regel bestaat niet meer.")
        regel = (
            OrderLineModel.objects.select_for_update()
            .filter(pk=vers.consumed_order_line_id, order=order)
            .first()
            if vers.consumed_order_line_id is not None
            else None
        )
        if regel is not None:
            from orders.services.kleine_bestelling import herreken_toeslag

            _verlaag_of_verwijder(order, regel, vers.quantity, actor_user, actor_type)
            herreken_toeslag(order)
            order.recalculate_totals()
        log_extra_activity(
            schedule,
            vers,
            actor_user,
            "recurring_extra_removed_from_order",
            details={"order_number": order.order_number or ""},
        )
        _enqueue_aanpassing(
            schedule,
            order,
            vers.product,
            vers.quantity,
            "eraf",
            f"{vers.pk}:eraf:{vers.quantity}",
        )
        vers.delete()


def probeer_in_klaarstaande_bestelling(
    schedule: OrderSchedule,
    product: Product,
    quantity: int,
    *,
    actor_user: Any | None,
    actor_type: str,
) -> ScheduleExtraLine | None:
    """Zet de extra in de klaarstaande bestelling als dat kan; anders None.

    Voor `add_extra_line`: None betekent "hang hem aan de eerstvolgende run die
    nog gemaakt moet worden", ook als de cutoff tussen het lezen van de kaart en
    deze klik verstreek (de server beslist, niet de kaart).
    """
    from recurring_orders.services.levering import eerstvolgende_levering

    levering = eerstvolgende_levering(schedule)
    if levering.doel is None or not levering.doel_aan_te_vullen:
        return None
    try:
        return voeg_extra_toe_aan_bestelling(
            schedule,
            product,
            quantity,
            actor_user=actor_user,
            actor_type=actor_type,
            levering=levering,
        )
    except BestellingLigtVastError:
        return None


def haal_weg_als_in_bestelling(
    extra: ScheduleExtraLine, *, actor_user: Any | None, actor_type: str
) -> bool:
    """Voor `remove_extra_line`: haal een extra uit zijn bestelling; False als hij daar niet zit.

    Alleen extra's die via de kaart in een klaarstaande bestelling kwamen hebben
    een `consumed_order_line`. Ligt die bestelling vast, dan dezelfde fout als
    bij een door de generator verbruikte extra (`ExtraLineConsumedError`).
    """
    from recurring_orders.services.extra_lines import ExtraLineConsumedError

    if extra.consumed_order_line_id is None:
        return False
    try:
        haal_extra_weg_uit_bestelling(extra, actor_user=actor_user, actor_type=actor_type)
    except BestellingLigtVastError as err:
        raise ExtraLineConsumedError(
            f"{extra.quantity}x {extra.product.name} staat al op je bestelling en die ligt vast, "
            f"dus die gaat mee. Neem contact met ons op als dat niet klopt."
        ) from err
    return True
