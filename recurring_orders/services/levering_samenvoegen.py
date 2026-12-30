"""Eén levering van een vaste bestelling bij een losse bestelling voegen (COMMIT_8).

Verzet een klant een levering naar een dag waarop al een losse bestelling van hem staat,
dan vraagt de lade: erbij voegen of toch apart. Samenvoegen zet de regels van de levering
in die losse bestelling, langs hetzelfde pad als een eenmalige extra (`_regel_erbij`:
klantprijs, assortiment, leverbaar, capaciteit). De ritmedag wordt een overgeslagen dag
met `samengevoegd_met`; de losse bestelling blijft los, zodat een sluiting of de
sluitingsmail haar nooit als vaste levering behandelt.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from django.utils import timezone
from django.utils.translation import gettext

from core.logging import get_logger
from recurring_orders.services.levering_datum import NieuweDagError
from recurring_orders.services.levering_preview import dag_datum_taal

if TYPE_CHECKING:
    from orders.models import Order, PickupLocation
    from recurring_orders.models import OrderSchedule

logger = get_logger(__name__)

#: Een losse bestelling in deze staat is af of vervallen: daar voegen we niets bij.
_NIET_OPEN = frozenset({"cancelled", "failed", "refunded", "completed", "delivered"})


class SamenvoegVraag(NieuweDagError):
    """Op de nieuwe dag staat al een losse bestelling; de klant kiest: erbij of apart.

    `kan_erbij` False: alleen apart kan (de losse bestelling is al betaald of gefactureerd).
    """

    def __init__(self, order: Order, dag: date, *, kan_erbij: bool) -> None:
        self.order = order
        self.dag = dag
        self.kan_erbij = kan_erbij
        super().__init__(
            gettext("Op %(dag)s heb je al een bestelling. Wil je deze levering erbij voegen?")
            % {"dag": dag_datum_taal(dag)}
        )

    def uitleg(self) -> str:
        """Waarom alleen apart kan; voor de lade."""
        return gettext(
            "Die bestelling is al betaald of gefactureerd. Je levering komt dan als aparte "
            "bestelling."
        )


def losse_bestelling_op(
    schedule: OrderSchedule, locatie: PickupLocation | None, dag: date
) -> Order | None:
    """De open losse afhaalbestelling van deze klant op `dag` en dit afhaalpunt, of None.

    Alleen afhalen: bij bezorgen is er geen afhaalpunt om op te vergelijken.
    """
    from orders.models import Order

    template = schedule.template
    if locatie is None or template is None or template.fulfilment_type == "delivery":
        return None
    losse: Order | None = (
        Order.objects.for_tenant(schedule.tenant)
        .filter(
            customer=schedule.customer,
            pickup_date=dag,
            pickup_location=locatie,
            schedule_link__isnull=True,
            is_split_parent=False,
        )
        .exclude(fulfilment_type="delivery")
        .exclude(status__in=_NIET_OPEN)
        .order_by("pk")
        .first()
    )
    return losse


def kan_erbij(order: Order) -> bool:
    """Op rekening, niet gefactureerd en geen lopende bijbetaling: dan verandert alleen de som.

    Beide lopen dan via dezelfde verzamelfactuur (en incasso); bij een betaalde of
    gefactureerd bestelling zou samenvoegen een bijbetaling of creditnota vragen.
    """
    return (
        order.payment_method == "on_account"
        and order.invoice_id is None
        and not order.has_pending_modification
    )


def kies_bij_losse(
    schedule: OrderSchedule,
    locatie: PickupLocation | None,
    dag: date,
    samenvoegen: bool | None,
) -> Order | None:
    """De losse bestelling om bij te voegen, of None om apart te verzetten.

    `samenvoegen` None en er staat een losse bestelling: `SamenvoegVraag`. True terwijl het
    niet (meer) kan: ook de vraag, nu met `kan_erbij` False. False: altijd apart.
    """
    if samenvoegen is False:
        return None
    losse = losse_bestelling_op(schedule, locatie, dag)
    if losse is None:
        return None
    if samenvoegen is None or not kan_erbij(losse):
        raise SamenvoegVraag(losse, dag, kan_erbij=kan_erbij(losse))
    return losse


def voeg_geplande_samen(
    schedule: OrderSchedule, run_date: date, losse: Order, actor_user: Any | None, actor_type: str
) -> Order:
    """Zet de regels van geplande ritmedag `run_date` (en zijn open extra's) in `losse`.

    Contract: de aanroeper houdt de grendel op de vaste bestelling en toetste beide dagen.
    Alles of niets (savepoint). De ritmedag wordt overgeslagen met `samengevoegd_met`;
    was hij de volgende keer, dan schuift `next_run_date` door.
    """
    # audit: geen gebruikersactie - helper; wijzig_alleen_deze logt recurring_levering_alleen_deze
    from django.db import transaction

    from recurring_orders.services.extra_lines import (
        consume_extra_lines,
        extra_gaat_mee_met,
        lock_open_extra_lines,
    )
    from recurring_orders.services.generate import _advance_past
    from recurring_orders.services.regels_voor import regels_voor

    met_extras = extra_gaat_mee_met(schedule) == run_date
    with transaction.atomic():
        vers = _vergrendel(losse)
        uitkomst = regels_voor(schedule, run_date)
        extras = list(lock_open_extra_lines(schedule)) if met_extras else []
        regels = [_als_regel(r) for r in uitkomst.regels]
        regels += [(e.product, e.quantity, [], None) for e in extras]
        _zet_erbij(schedule, vers, regels, actor_user, actor_type)
        consume_extra_lines(schedule, vers, extras)
        _markeer_samengevoegd(schedule, run_date, vers, actor_type)
    plan_samenvoeg_mail(schedule, vers, run_date)
    if schedule.next_run_date == run_date:
        _advance_past(schedule, run_date)
    return vers


def voeg_klaarstaande_samen(
    schedule: OrderSchedule,
    order: Order,
    run_date: date,
    losse: Order,
    actor_user: Any | None,
    actor_type: str,
) -> Order:
    """Zet de regels van klaarstaande `order` in `losse` en annuleer `order` (zonder mail).

    Contract: de aanroeper vergrendelde en toetste `order` (te wijzigen, niet betaald). De
    extra's die in `order` zaten, horen daarna bij `losse`. Alles of niets. `run_date` is de
    leverdag die de klant zag (die noemt de mail); de overgeslagen dag komt op de ritmedag uit de
    link, ook als de bestelling eerder verzet was (koude blik COMMIT_8).
    """
    # audit: geen gebruikersactie - helper; wijzig_alleen_deze logt recurring_levering_alleen_deze
    from django.db import transaction

    from orders.services.order_cancel import OrderCancelService
    from recurring_orders.models import ScheduleExtraLine

    with transaction.atomic():
        vers = _vergrendel(losse)
        regels = [
            _als_regel(r)
            for r in order.lines.select_related("product")
            if r.product is not None and not r.product.is_shipping_fee
        ]
        _zet_erbij(schedule, vers, regels, actor_user, actor_type)
        ScheduleExtraLine.objects.for_tenant(schedule.tenant).filter(consumed_order=order).update(
            consumed_order=vers
        )
        OrderCancelService().cancel(
            order,
            actor=actor_user,
            reason=f"Samengevoegd met {vers.order_number}",
            notify_customer=False,
        )
        _markeer_samengevoegd(schedule, order.schedule_link.run_date, vers, actor_type)
    plan_samenvoeg_mail(schedule, vers, run_date)
    return vers


def _vergrendel(losse: Order) -> Order:
    """De losse bestelling onder een rijlock, opnieuw getoetst."""
    from orders.models import Order

    vers: Order | None = (
        Order.objects.for_tenant(losse.tenant).select_for_update().filter(pk=losse.pk).first()
    )
    if vers is None or vers.status in _NIET_OPEN or not kan_erbij(vers):
        assert losse.pickup_date is not None  # `losse_bestelling_op` zocht op afhaaldag
        raise NieuweDagError(
            gettext("Je bestelling van %(dag)s kan er niets meer bij. Kies Toch apart.")
            % {"dag": dag_datum_taal(losse.pickup_date)}
        )
    return vers


def _als_regel(regel: Any) -> tuple[Any, int, list[int], str | None]:
    """(product, aantal, optie-ids, tekst) uit een template-, uitzonderings- of orderregel."""
    from recurring_orders.services.generate import _extract_option_ids

    return (
        regel.product,
        int(regel.quantity),
        list(_extract_option_ids(regel.selected_options)),
        regel.custom_text or None,
    )


def _zet_erbij(
    schedule: OrderSchedule,
    order: Order,
    regels: list[tuple[Any, int, list[int], str | None]],
    actor_user: Any | None,
    actor_type: str,
) -> None:
    """Elke regel via het extra-pad erbij; een weigering wordt een klanttekst."""
    from orders.services.kleine_bestelling import herreken_toeslag
    from recurring_orders.services.extra_in_order import _regel_erbij
    from recurring_orders.services.extra_lines import (
        ProductNietLeverbaarError,
        _ensure_product_heeft_prijs,
        _ensure_product_in_assortment,
        _ensure_product_leverbaar_op,
    )
    from recurring_orders.services.template_edit import (
        CapacityExceededError,
        InvalidProductForTemplateError,
    )

    dag = order.pickup_date
    assert dag is not None  # `losse_bestelling_op` zocht op afhaaldag
    try:
        for product, aantal, optie_ids, tekst in regels:
            if product.is_shipping_fee:
                continue
            # Dezelfde deur als een extra: zonder prijs voor deze klant zou `add_order_line`
            # er stil een regel van 0,00 van maken (E2E test, 4 dec 2026).
            _ensure_product_in_assortment(schedule, product)
            _ensure_product_heeft_prijs(schedule, product)
            _ensure_product_leverbaar_op(schedule, product, dag)
            _regel_erbij(
                order,
                product,
                aantal,
                actor_user,
                actor_type,
                option_ids=optie_ids,
                custom_text=tekst,
            )
    except (
        CapacityExceededError,
        InvalidProductForTemplateError,
        ProductNietLeverbaarError,
    ) as exc:
        logger.warning("levering_samenvoegen_geweigerd", order_id=order.pk, reden=str(exc))
        raise NieuweDagError(
            gettext("Op %(dag)s past deze levering er niet meer bij. Kies Toch apart.")
            % {"dag": dag_datum_taal(dag)}
        ) from exc
    herreken_toeslag(order)
    order.recalculate_totals()


def _markeer_samengevoegd(
    schedule: OrderSchedule, run_date: date, losse: Order, actor_type: str
) -> None:
    """De ritmedag is overgeslagen en verwijst naar de losse bestelling."""
    from recurring_orders.models import SOORT_OVERSLAAN, ScheduleRunException

    uitzondering = ScheduleRunException.objects.for_tenant(schedule.tenant).filter(
        schedule=schedule, run_date=run_date
    ).first() or ScheduleRunException(tenant=schedule.tenant, schedule=schedule, run_date=run_date)
    uitzondering.soort, uitzondering.regels = SOORT_OVERSLAAN, []
    uitzondering.behoud = False
    uitzondering.created_by_actor = actor_type
    uitzondering.samengevoegd_met = losse
    uitzondering.afgehandeld_op = timezone.now()
    uitzondering.full_clean()
    uitzondering.save()


def plan_samenvoeg_mail(schedule: OrderSchedule, losse: Order, run_date: date) -> None:
    """Na commit: "Je levering van ... is toegevoegd aan je bestelling van ..."; één per ritmedag."""
    # audit: geen gebruikersactie - mail bij een samenvoeging die wijzig_alleen_deze logt
    from django.db import transaction

    def _na_commit() -> None:
        from notifications.email_queue.enqueue import enqueue
        from notifications.services.communication_context import context_voor_queue

        sleutel = f"levering-samengevoegd:{schedule.id}:{run_date.isoformat()}"
        enqueue(
            tenant_id=schedule.tenant_id,
            mail_type="recurring_levering_samengevoegd",
            recipient=schedule.customer.email,
            context_ids={
                "order_id": losse.id,
                "schedule_id": schedule.id,
                "run_date": run_date.isoformat(),
            },
            idempotency_key=sleutel,
            communication_context=context_voor_queue(
                tenant=schedule.tenant,
                event_key=sleutel,
                recipient=schedule.customer.email,
                order=losse,
                schedule=schedule,
            ),
        )

    transaction.on_commit(_na_commit)
