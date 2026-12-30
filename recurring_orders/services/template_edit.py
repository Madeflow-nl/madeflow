"""Template-edit services voor recurring schedules (COMMIT_20).

`update_template_lines` vervangt de complete set lines op een ScheduleTemplate.
Geldt vanaf eerstvolgende cron-run; al-gegenereerde Order-records uit eerdere
runs blijven ongewijzigd (template is een snapshot voor toekomstige runs).

Prijs wordt server-side berekend bij order-creatie via `resolve_price`, dus
het service-input-type heeft expliciet *geen* `unit_price` (fail-closed
tegen DevTools-tweak via shop-API).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils import timezone

from core.models.audit_log import ActorType
from recurring_orders.schedule_helpers import calculate_next_run_date
from recurring_orders.services.audit import (
    log_frequency_changed,
    log_next_run_date_changed,
    log_template_lines_changed,
    log_template_location_changed,
)
from recurring_orders.services.extra_open_day import extra_open_day_refusal
from recurring_orders.services.order_link import (
    VERVALLEN_ORDER_STATUSSEN,
    afhaaldag,
    bezette_dagen,
)
from recurring_orders.services.temporary_location import temporary_location_refusal

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from core.models import Tenant
    from orders.models import Order, PickupLocation
    from products.models import Product
    from recurring_orders.models import OrderSchedule, ScheduleOrderLink, ScheduleTemplate


class InactiveScheduleError(Exception):
    """Schedule is gestopt/gepauzeerd; reactiveer voor je regels wijzigt."""


class InvalidProductForTemplateError(Exception):
    """Product hoort niet bij dezelfde tenant of is niet actief."""


class DateInPastError(Exception):
    """De voorgestelde next_run_date ligt vandaag of in het verleden."""


class LocationClosedOnDateError(Exception):
    """Pickup-locatie is gesloten op deze weekdag."""


class TenantClosedOnDateError(Exception):
    """De bakkerij is die dag dicht (tenantbrede sluiting); geldt bij bezorgen."""


class DateNotBookableError(Exception):
    """De dag is niet meer boekbaar: gesloten, of de besteltijd is verstreken."""


class NoLocationOnDeliveryScheduleError(Exception):
    """Deze afspraak wordt bezorgd; er is geen afhaalpunt om te kiezen."""


class CapacityExceededError(Exception):
    """Capaciteit voor minimaal één product op deze datum overschreden."""


class InvalidLocationForTenantError(Exception):
    """Pickup-locatie hoort niet bij dezelfde tenant."""


class TemporaryLocationError(Exception):
    """Nieuwe locatie heeft een beschikbaarheidsperiode: geen vaste bestelling."""


class InvalidFrequencyConfigError(Exception):
    """Combinatie van frequency + weekday_mask + interval_days is ongeldig."""


class FrequencyLocationMismatchError(Exception):
    """`specific_weekdays` mask heeft geen overlap met locatie open_days."""


def _mask_to_iso(weekday_mask: list[int]) -> set[int]:
    """Convert weekday_mask (Python 0=ma..6=zo) naar ISO set (1=ma..7=zo)."""
    return {day + 1 for day in weekday_mask}


def _validate_mask_location_overlap(weekday_mask: list[int], location: PickupLocation) -> None:
    """Raise als specific_weekdays-mask geen overlap heeft met locatie open_days.

    Lege open_days = locatie altijd open = skip check.
    """
    open_days = list(location.open_days or [])
    if not open_days:
        return
    mask_iso = _mask_to_iso(weekday_mask)
    if not (mask_iso & set(open_days)):
        raise FrequencyLocationMismatchError(
            f"De gekozen weekdagen passen niet op locatie '{location.name}'. "
            f"Kies minimaal 1 weekdag waarop deze locatie open is."
        )


def update_template_lines(
    schedule: OrderSchedule,
    new_lines: list[dict[str, Any]],
    actor_user: User | None = None,
    actor_type: str = ActorType.CUSTOMER,
    toepassen_op_klaarstaande: bool = True,
    regels_op_id: bool = False,
) -> ScheduleTemplate:
    """Vervang de regels op de template van deze schedule.

    Args:
        schedule: actieve OrderSchedule met een gekoppelde template.
        new_lines: lijst van dicts met keys `product_id` (int) en `quantity` (int), optioneel
            `selected_option_ids` en `custom_text` (weggelaten = bestaande behouden,
            zie `template_regels.nieuwe_regels`).
        actor_user / actor_type: voor audit-log.

    Raises:
        InactiveScheduleError: schedule is niet actief.
        ValueError: schedule heeft geen template (data-integriteit).
        InvalidProductForTemplateError: product bestaat niet in tenant of inactief.
    """
    from products.models import Product
    from recurring_orders.services.template_regels import nieuwe_regels, regels_snapshot

    if not schedule.is_active:
        raise InactiveScheduleError(f"Schedule {schedule.pk} is niet actief; reactiveer eerst.")
    template = schedule.template
    if template is None:
        raise ValueError(f"Schedule {schedule.pk} heeft geen ScheduleTemplate.")

    product_ids = [int(line["product_id"]) for line in new_lines]
    if product_ids:
        valid_ids = set(
            Product.objects.for_tenant(template.tenant)
            .filter(id__in=product_ids, is_active=True)
            .values_list("id", flat=True)
        )
        for pid in product_ids:
            if pid not in valid_ids:
                raise InvalidProductForTemplateError(
                    f"Product {pid} bestaat niet in tenant {template.tenant_id} of is inactief."
                )
        # Anders slaat de vaste bestelling op en faalt elke generatie daarna stil.
        from products.services.bestelbaar import weiger_hoofdproduct_met_varianten

        try:
            weiger_hoofdproduct_met_varianten(template.tenant, product_ids)
        except ValueError as err:
            raise InvalidProductForTemplateError(str(err)) from err
        # Dezelfde productregels als de checkout, alleen voor producten die er nieuw bij komen.
        from orders.services.product_rules import ensure_customer_products_allowed

        bestaand = set(template.lines.values_list("product_id", flat=True))
        try:
            ensure_customer_products_allowed(
                template.tenant,
                [pid for pid in product_ids if pid not in bestaand],
                template.payment_method,
            )
        except ValueError as err:
            raise InvalidProductForTemplateError(str(err)) from err

    with transaction.atomic():
        audit_oud = regels_snapshot(template)
        nieuwe_regels(template, new_lines, op_id=regels_op_id)
        audit_nieuw = regels_snapshot(template)
        log_template_lines_changed(
            template=template,
            actor_user=actor_user,
            actor_type=actor_type,
            old_lines=audit_oud,
            new_lines=audit_nieuw,
        )
        # Klaarstaande bestelling vóór de cutoff verandert mee (beslissing 8, 29 sep),
        # per regel met opties en tekst (3b, 3 okt). `levering_wijzig.wijzig_regels`
        # doet dit zelf (met terugmelding) en zet de vlag uit.
        if toepassen_op_klaarstaande:
            from recurring_orders.services.levering_wijzig import pas_regels_toe_op_klaarstaande

            pas_regels_toe_op_klaarstaande(
                schedule,
                audit_oud,
                audit_nieuw,
                actor_user=actor_user,
                actor_type=actor_type,
            )

    return template


def _validate_capacity_for_lines(
    lines: list[tuple[Product, int]], on_date: date, tenant: Tenant
) -> None:
    """Check of losse regels `(product, aantal)` op `on_date` binnen de dagcap passen.

    Telt per capaciteits-root (parent voor varianten) op en vergelijkt met
    `get_capacity` minus `get_ordered_quantity`. Gedeeld door de template-check
    en door de eenmalige extra's (`services/extra_lines.py`).
    """
    from products.services.availability import get_capacity, get_ordered_quantity

    requested_per_root: dict[int, int] = {}
    root_by_id: dict[int, Product] = {}
    for product, quantity in lines:
        root = product.capacity_root
        requested_per_root[root.pk] = requested_per_root.get(root.pk, 0) + quantity
        root_by_id[root.pk] = root

    for root_id, requested in requested_per_root.items():
        root = root_by_id[root_id]
        capacity = get_capacity(root, on_date, tenant)
        if capacity is None:
            continue  # onbeperkt
        already_ordered = get_ordered_quantity(root, on_date, tenant)
        available = capacity - already_ordered
        if requested > available:
            raise CapacityExceededError(
                f"Voor product '{root}' is op {on_date.isoformat()} nog {max(available, 0)} "
                f"beschikbaar, je hebt er {requested} nodig."
            )


def _validate_recurring_capacity(template: ScheduleTemplate, on_date: date) -> None:
    """Check of de template-regels op `on_date` binnen de capaciteit passen.

    Geen delta: er is GEEN eigen-order op next_run_date (cron genereert pas
    OP die datum). De dag-check staat apart in `_validate_day_is_open`.

    De capaciteit is niet per afhaalpunt maar per tenant en per datum, dus deze
    functie kent geen locatie. Ze is dus gelijk voor afhalen en bezorgen; dat is
    dezelfde regel als in het losse bestelpad, waar de productie-cap sinds juli
    2026 gedeeld is tussen de twee vormen.
    """
    from recurring_orders.services.regels_voor import vaste_regels_voor

    regels = vaste_regels_voor(template.lines.select_related("product__parent").all(), on_date)
    lines = [(line.product, line.quantity) for line in regels.regels]
    _validate_capacity_for_lines(lines, on_date, template.tenant)


def _validate_open_day(location: PickupLocation, on_date: date) -> None:
    """Raise als de locatie dicht is op on_date: weekdag of beschikbaarheidsperiode.

    Een extra open dag telt hier als dicht: een vaste bestelling valt daar niet op
    (`recurring_orders/services/extra_open_day.py`).
    """
    weigering = extra_open_day_refusal(location, on_date)
    if weigering:
        raise LocationClosedOnDateError(weigering)
    if not location.is_open_on(on_date):
        raise LocationClosedOnDateError(
            f"Locatie '{location.name}' is gesloten op deze dag ({on_date.isoformat()})."
        )


def _validate_tenant_open_on(tenant: Tenant, on_date: date) -> None:
    """Raise als de bakkerij die dag tenantbreed gesloten is.

    De bezorgtegenhanger van `_validate_open_day`. Er zijn geen bezorgdagen in
    het systeem, dus de enige dag-vraag die bij bezorgen te stellen valt is of er
    een tenantbrede sluiting op die datum ligt. Dat is dezelfde bron als de cron
    en `closure_shift` gebruiken.
    """
    from announcements.services import blocking_period_end_for

    if blocking_period_end_for(tenant, None, on_date) is not None:
        raise TenantClosedOnDateError(
            f"De bakkerij is gesloten op deze dag ({on_date.isoformat()})."
        )


def _validate_day_is_open(template: ScheduleTemplate, on_date: date) -> None:
    """Toets de dag tegen de vorm van de afspraak: afhaalpunt of tenantbreed."""
    location = template.pickup_location
    if location is None:
        _validate_tenant_open_on(template.tenant, on_date)
        return
    _validate_open_day(location, on_date)


def _validate_boekbaar(template: ScheduleTemplate, on_date: date) -> None:
    """Toets `on_date` zoals het gewone wijzigpad een nieuwe afhaaldag toetst.

    `_validate_day_is_open` kijkt alleen naar de weekdag van het afhaalpunt.
    Zodra er een klaarstaande bestelling meeverhuist gelden dezelfde grenzen als
    op `/api/orders/<id>/pickup-date/`: ook de concrete sluitingen (feestdag,
    vakantie) en de besteltijd. Zonder deze toets kon een directe POST een
    bestelling naar een dag schuiven waarvoor de bakkerij al dicht was, terwijl
    het gewone pad diezelfde verzetting weigert.
    """
    from orders.services.available_dates import is_pickup_date_available
    from pricing.services import get_effective_cutoff

    cutoff = get_effective_cutoff(template.tenant)
    if not is_pickup_date_available(
        on_date,
        template.pickup_location,
        template.tenant,
        cutoff.cutoff_time,
        cutoff.order_cutoff_days,
    ):
        raise DateNotBookableError(
            f"Op {on_date.isoformat()} kan niet meer besteld worden: de bakkerij is "
            "dan gesloten of de besteltijd is verstreken."
        )


@dataclass(frozen=True)
class RescheduleOutcome:
    """Wat het verzetten van de eerstvolgende afhaal heeft opgeleverd.

    `moved_order` is de bestelling die al klaarstond en met de nieuwe dag is
    meeverhuisd. `stuck_order` is de bestelling die niet meer kon verhuizen
    omdat hij zijn cutoff voorbij is of in productie zit, en dus op de oude dag
    blijft staan. Hoogstens een van beide is gevuld: per ritme-periode staat er
    maar een afhaal klaar.
    """

    schedule: OrderSchedule
    moved_order: Order | None = None
    stuck_order: Order | None = None


def klaarstaande_afhalen(schedule: OrderSchedule) -> list[ScheduleOrderLink]:
    """De al gegenereerde afhalen die nog moeten komen, oplopend op datum.

    Alleen vanaf vandaag: wat eerder ligt is geleverd. Vervallen bestellingen
    tellen niet mee, want daar komt niets van.
    """
    links = schedule.links.filter(run_date__gte=timezone.localdate())
    return [
        link
        for link in links.select_related("order").order_by("run_date")
        if link.order.status not in VERVALLEN_ORDER_STATUSSEN
    ]


def dichtstbijzijnde_afhaal(schedule: OrderSchedule, new_date: date) -> ScheduleOrderLink | None:
    """De klaarstaande afhaal die het dichtst bij `new_date` ligt.

    Bij gelijke afstand wint de vroegste; die komt als eerste aan de beurt.
    """
    afhalen = klaarstaande_afhalen(schedule)
    if not afhalen:
        return None
    # De echte afhaaldag, niet de ritmedag: een bestelling die de bakker al
    # verzette ligt voor de klant op die nieuwe dag.
    return min(afhalen, key=lambda link: (abs((afhaaldag(link) - new_date).days), afhaaldag(link)))


def verhuist_mee(schedule: OrderSchedule, link: ScheduleOrderLink, new_date: date) -> bool:
    """Bedoelt de klant deze bestelling, of de eerstvolgende geplande keer?

    Hij verzet de levering die het dichtst bij zijn keuze ligt. Ligt de gekozen
    dag dichter bij een bestelling die al klaarstaat dan bij de eerstvolgende
    geplande keer, dan bedoelt hij die bestelling en verhuist die mee.

    Deze afstandsregel verving een model dat met ritme-periodes werkte. Dat
    model ankerde de periode op de vroegste van twee datums, en dat klopt alleen
    als die datum op het ritme-raster ligt. Bij een afspraak op alleen zaterdag
    en een klant die donderdag koos, rekende het een te korte periode en miste
    het de bestelling volledig; bij een maandelijkse afspraak verhuisde het juist
    een bestelling mee die had moeten blijven staan. Afstand kent dat onderscheid
    niet en is bovendien uit te leggen aan een klant.
    """
    naar_bestelling = abs((afhaaldag(link) - new_date).days)
    naar_geplande_keer = abs((schedule.next_run_date - new_date).days)
    return naar_bestelling < naar_geplande_keer


def _eerste_vrije_run(
    schedule: OrderSchedule,
    vanaf: date,
    *,
    ritme_bepaald: bool,
    verbruikt: date | None = None,
) -> date:
    """De eerste geplande afhaal vanaf `vanaf` die niet botst met wat al klaarstaat.

    `ritme_bepaald` zegt wie die datum koos. Leidde het systeem hem af, omdat er
    een bestelling meeverhuisde of juist bleef staan, dan mag hij ook niet vlak
    naast een bestaande levering landen: dat is de dubbele week waarvoor deze
    hele functie bestaat.

    "Vlak naast" is minder dan een HALVE stap van het ritme. Een hele stap is te
    streng, want de afstand naar achteren en de stap naar voren zijn niet gelijk
    zodra het ritme ongelijke stappen kent. Bij maandelijks is de maand na de
    kandidaat soms een dag langer dan die ervoor, en dan gooide een hele stap een
    kandidaat weg die precies op het ritme lag: een maandelijkse klant verloor
    stil zijn julilevering. Bij een afspraak op alleen maandag kostte diezelfde
    strengheid een week na een eenmalige verzetting naar dinsdag. Een halve stap
    laat het ritme met een verschoven levering intact en vangt nog steeds de
    leveringen die echt tegen elkaar aan liggen.

    Wees de klant de dag zelf aan, dan telt zijn keuze en weren we alleen een
    exacte botsing: op een dag waar al een bestelling op staat maakt de cron
    niets en schuift hij door naar de volgende keer (tot 21 sep 2026 liep de
    afspraak daar vast). Verder doorschuiven zou hem stil een hele periode kosten, en dat was precies de
    fout die een ritmewijziging naar maandelijks een maand liet overslaan.

    `verbruikt` is de dag die een meeverhuisde bestelling ZOJUIST verliet. Daar
    staat niets meer, maar de order houdt de idempotency-sleutel die op die dag
    is gebouwd (`recurring-<schedule>-<datum>`, met een unique constraint). Landt
    de afspraak er alsnog op, dan botst de cron elke run op die sleutel zonder de
    datum te verhogen, of maakt hij bij het incassopad, dat een andere sleutel
    gebruikt, een tweede bestelling met een tweede incasso. Die dag is dus
    verbruikt, ook al is hij leeg.
    """
    # Ritmedag en echte afhaaldag: allebei bezet (zie `order_link`).
    bezet = [dag for link in klaarstaande_afhalen(schedule) for dag in bezette_dagen(link)]
    if verbruikt is not None and verbruikt not in bezet:
        bezet.append(verbruikt)
    if not bezet:
        return vanaf
    run = vanaf
    for _ in range(366):
        volgende = calculate_next_run_date(
            frequency=schedule.frequency,
            weekday_mask=list(schedule.weekday_mask or []),
            interval_days=schedule.interval_days,
            from_date=run,
        )
        if ritme_bepaald:
            ruimte = (volgende - run).days / 2
            botst = any(abs((datum - run).days) < ruimte for datum in bezet)
        else:
            botst = run in bezet
        # De verbruikte dag is altijd hard, ongeacht de maat: daar ligt een
        # sleutel die de cron laat stuklopen.
        if verbruikt is not None and run == verbruikt:
            botst = True
        if not botst:
            return run
        run = volgende
    raise ValueError(
        f"Geen vrije afhaal gevonden voor schedule {schedule.pk} vanaf {vanaf.isoformat()}; "
        "vermoedelijk een kapotte frequentie-config."
    )


def _move_pending_run(
    schedule: OrderSchedule,
    link: ScheduleOrderLink,
    new_date: date,
    actor_user: User | None,
    actor_type: str,
    mail: bool = True,
) -> tuple[Order | None, Order | None]:
    """Verhuis de al klaarstaande bestelling van deze afhaal naar `new_date`.

    Retourneert `(verhuisd, blijft staan)`. Kan de bestelling niet meer
    gewijzigd worden (na de cutoff, in productie, of met een lopende
    bijbetaling), dan blijft hij staan waar hij staat en leest de klant dat
    terug; de afspraak zelf verzet wel. Lukt het, dan schuift
    `ScheduleOrderLink.run_date` mee, zodat de idempotency-guard van de cron op
    de nieuwe dag kijkt en er geen tweede bestelling voor dezelfde afhaal
    ontstaat.

    Een gesloten dag of een volle cap laat `update_pickup_date` hard opgooien:
    dat is een onmogelijke keuze, geen bestelling die vastzit.
    """
    from core.services.activity_log import log_activity
    from orders.services.order_edit import (
        OrderEditNotAllowed,
        OrderEditService,
        update_pickup_date,
    )

    order = link.order
    if not OrderEditService.can_edit(order):
        return None, order

    # `fulfilment_date` en niet `pickup_date`: bij een bezorgafspraak is
    # `pickup_date` altijd None, en dan viel het "van <oude datum>" stil weg uit
    # de mail.
    old_date = order.fulfilment_date
    try:
        changed = update_pickup_date(
            order,
            new_date,
            schedule.tenant,
            actor_user=actor_user,
            actor_type=actor_type,
            # De mail gaat synchroon de deur uit (Postmark-call met retries en
            # sleep) en wij draaien in een open transactie. Faalt daarna de
            # link- of schedule-save, dan rolt de datumwijziging terug terwijl de
            # klant de mail al heeft. Daarom pas na commit, zoals het cron-pad.
            send_customer_mail=False,
        )
    except OrderEditNotAllowed:
        # Tussen de can_edit-check en nu is de bestelling alsnog onaanraakbaar
        # geworden. Dat is geen fout van de klant: zijn afspraak verzet, deze ene
        # bestelling blijft staan waar hij staat.
        return None, order
    except ValueError as exc:
        # `validate_capacity_delta`. De cap op de nieuwe dag draagt deze
        # bestelling niet; de template-check ervoor keek naar de afspraak-regels,
        # maar op de order kan een eenmalige extra staan.
        raise CapacityExceededError(str(exc)) from exc
    if not changed:
        return None, None

    link.run_date = new_date
    link.save(update_fields=["run_date"])
    log_activity(
        tenant=schedule.tenant,
        actor=actor_user,
        action="recurring_order_moved_by_reschedule",
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or "",
    )
    if mail:
        transaction.on_commit(lambda: _mail_verhuisde_bestelling(order, old_date))
    return order, None


def _mail_verhuisde_bestelling(order: Order, old_date: date | None) -> None:
    """Stuur de datum-gewijzigd-mail nadat de verhuizing echt vaststaat.

    Dezelfde eenmalig-guard als `update_pickup_date` zelf gebruikt: wie de datum
    twee keer verzet voor de mail eruit is, krijgt er een. Faalt het versturen,
    dan mag dat de al doorgevoerde wijziging niet omgooien.
    """
    from orders.models import Order as OrderModel

    if order.tenant.is_demo:
        return  # demo-tenants mailen nooit naar buiten
    verstuurd = OrderModel.objects.filter(
        pk=order.pk, pickup_date_changed_sent_at__isnull=True
    ).update(pickup_date_changed_sent_at=timezone.now())
    if not verstuurd:
        return
    from notifications.services import send_pickup_date_changed

    send_pickup_date_changed(order, old_date=old_date)


def update_next_run_date(
    schedule: OrderSchedule,
    new_date: date,
    actor_user: User | None = None,
    actor_type: str = ActorType.CUSTOMER,
    mail: bool = True,
) -> RescheduleOutcome:
    """Verplaats de eerstvolgende afhaal van de afspraak naar `new_date`.

    Staat de afhaal van die ritme-periode al als bestelling klaar, dan verhuist
    die bestelling mee en gaat de afspraak door naar de periode erna. Zonder dat
    meeverhuizen blijft de oude bestelling naast de nieuwe staan en krijgt de
    klant twee leveringen in een week: dat gebeurde bij een bakkerij op 5 sep 2026
    (za 12 en zo 13 sep) en eerder op 1 jul 2026.

    Valt `new_date` buiten de periode van wat er klaarstaat, dan verzet alleen
    de afspraak, precies zoals voorheen. De ritmiek zelf verandert nooit: na de
    run schuift `next_run_date` weer regulier op via `calculate_next_run_date`.

    `mail=False`: geen losse datum-mail; `wijzig_vaste_bestelling` stuurt één mail
    voor de hele wijziging.
    """
    if not schedule.is_active:
        raise InactiveScheduleError(f"Schedule {schedule.pk} is niet actief; reactiveer eerst.")
    if new_date <= timezone.localdate():
        raise DateInPastError(f"Nieuwe datum {new_date.isoformat()} moet in de toekomst liggen.")
    # Een volgende keer binnen de pauze pakt de cron nooit op (`paused_until <=
    # next_run_date`): de afspraak zou stil blijven staan (koude blik ronde 4).
    if schedule.paused_until is not None and new_date <= schedule.paused_until:
        raise DateNotBookableError(
            f"Op {new_date.isoformat()} is je vaste bestelling gepauzeerd. "
            "Kies een dag na de pauze."
        )
    template = schedule.template
    if template is None:
        raise ValueError(f"Schedule {schedule.pk} heeft geen ScheduleTemplate.")

    dichtstbij = dichtstbijzijnde_afhaal(schedule, new_date)
    pending = (
        dichtstbij
        if dichtstbij is not None and verhuist_mee(schedule, dichtstbij, new_date)
        else None
    )
    _validate_day_is_open(template, new_date)
    if pending is not None:
        _validate_boekbaar(template, new_date)
    # Staat de klaarstaande bestelling al op de gekozen dag, dan claimt de
    # afspraak daar niets nieuws: die plek is al van deze klant. Wel checken
    # zou de eigen bestelling als bezetting meetellen en een volle dag melden
    # terwijl er niets verandert (`_validate_recurring_capacity` kent geen delta).
    if pending is None or afhaaldag(pending) != new_date:
        _validate_recurring_capacity(template, new_date)

    with transaction.atomic():
        moved_order: Order | None = None
        stuck_order: Order | None = None
        vrijgekomen_dag: date | None = None
        if pending is None:
            vanaf = new_date
        else:
            oude_run_date = pending.run_date
            moved_order, stuck_order = _move_pending_run(
                schedule, pending, new_date, actor_user, actor_type, mail=mail
            )
            if moved_order is not None:
                vrijgekomen_dag = oude_run_date
            # De levering van deze keer is vergeven, dus de afspraak wijst naar
            # de keer erna, gerekend vanaf de dag die de klant koos. Ligt die
            # keer te dicht op iets wat al klaarstaat, dan schuift
            # `_eerste_vrije_run` hem verder door; bij een afspraak op vaste
            # weekdagen gebeurt dat, omdat het ritme daar de mask volgt en niet
            # de keuze.
            vanaf = calculate_next_run_date(
                frequency=schedule.frequency,
                weekday_mask=list(schedule.weekday_mask or []),
                interval_days=schedule.interval_days,
                from_date=new_date,
            )
        # En dan langs alles wat al klaarstaat, inclusief de zojuist verhuisde
        # bestelling: de afspraak wijst naar wat na die leveringen komt.
        effective_next = _eerste_vrije_run(
            schedule,
            vanaf,
            ritme_bepaald=pending is not None,
            verbruikt=vrijgekomen_dag,
        )

        old_date = schedule.next_run_date
        schedule.next_run_date = effective_next
        schedule.save(update_fields=["next_run_date", "updated_at"])
        log_next_run_date_changed(
            schedule=schedule,
            old_date=old_date,
            new_date=effective_next,
            actor_user=actor_user,
            actor_type=actor_type,
            requested_date=new_date,
        )
        # Uitzonderingen die niet meer op een levering vallen vervallen mee (COMMIT_15).
        from recurring_orders.services.uitzondering_opruimen import ruim_uitzonderingen_op

        ruim_uitzonderingen_op(schedule)

    return RescheduleOutcome(schedule=schedule, moved_order=moved_order, stuck_order=stuck_order)


def update_template_location(
    schedule: OrderSchedule,
    new_location: PickupLocation,
    actor_user: User | None = None,
    actor_type: str = ActorType.CUSTOMER,
    toepassen_op_klaarstaande: bool = True,
    op_datum: date | None = None,
    ritme_volgt: bool = False,
) -> ScheduleTemplate:
    """Wijzig de pickup-locatie op de template; een klaarstaande bestelling vóór de cutoff verhuist mee.

    `op_datum`: toets het nieuwe punt op die dag in plaats van de huidige volgende
    keer (de dag die in dezelfde wijziging gekozen wordt, keuze 3 okt, 2a).
    `ritme_volgt`: het ritme wijzigt in dezelfde actie; dan toetst `update_frequency`
    open dag en weekdagen tegen dit nieuwe punt en slaan we die checks hier over.
    """
    if not schedule.is_active:
        raise InactiveScheduleError(f"Schedule {schedule.pk} is niet actief; reactiveer eerst.")
    template = schedule.template
    if template is None:
        raise ValueError(f"Schedule {schedule.pk} heeft geen ScheduleTemplate.")
    if template.fulfilment_type == "delivery":
        raise NoLocationOnDeliveryScheduleError(
            "Deze vaste bestelling wordt bezorgd, dus er is geen afhaalpunt te kiezen. "
            "Het bezorgadres pas je aan op de klantkaart."
        )
    old_location_id = template.pickup_location_id
    if old_location_id is None:
        raise ValueError(f"Template {template.pk} heeft geen pickup-locatie.")
    if new_location.tenant_id != template.tenant_id:
        raise InvalidLocationForTenantError(
            f"Locatie {new_location.pk} hoort niet bij tenant {template.tenant_id}."
        )
    if new_location.pk == old_location_id:
        return template  # no-op
    location_refusal = temporary_location_refusal(new_location)
    if location_refusal is not None:
        raise TemporaryLocationError(location_refusal)

    dag = op_datum or schedule.next_run_date
    if not ritme_volgt and (
        not new_location.is_open_on(dag) or extra_open_day_refusal(new_location, dag)
    ):
        from recurring_orders.services.levering_preview import dag_datum

        # Zonder gekozen dag: zeg wat er moet gebeuren, niet alleen dat het niet kan.
        raise LocationClosedOnDateError(
            f"{new_location.name} is op {dag_datum(dag)} dicht. Kies ook een nieuwe volgende "
            "keer waarop dit afhaalpunt open is."
            if op_datum is None
            else f"Locatie '{new_location.name}' is gesloten op deze dag ({dag.isoformat()})."
        )
    _validate_recurring_capacity(template, dag)

    # Bij specific_weekdays-schedule: nieuwe locatie moet open zijn op minimaal
    # één van de mask-dagen (anders zou cron eeuwig op dichte dagen willen genereren).
    from recurring_orders.models import FREQUENCY_SPECIFIC_WEEKDAYS

    if schedule.frequency == FREQUENCY_SPECIFIC_WEEKDAYS and not ritme_volgt:
        _validate_mask_location_overlap(list(schedule.weekday_mask or []), new_location)

    with transaction.atomic():
        template.pickup_location = new_location
        template.save(update_fields=["pickup_location", "updated_at"])
        log_template_location_changed(
            template=template,
            old_location_id=old_location_id,
            new_location_id=new_location.pk,
            actor_user=actor_user,
            actor_type=actor_type,
        )
        # Klaarstaande bestelling vóór de cutoff verhuist mee (beslissing 8, 29 sep).
        if toepassen_op_klaarstaande:
            from recurring_orders.services.levering_wijzig import verhuis_klaarstaande_naar

            verhuis_klaarstaande_naar(
                schedule, new_location, actor_user=actor_user, actor_type=actor_type
            )

    return template


def update_frequency(
    schedule: OrderSchedule,
    new_frequency: str,
    new_weekday_mask: list[int],
    new_interval_days: int | None,
    actor_user: User | None = None,
    actor_type: str = ActorType.CUSTOMER,
    eerste: date | None = None,
) -> OrderSchedule:
    """Wijzig frequency-tuple op de schedule en herbereken next_run_date (COMMIT_22).

    Validatie (fail-closed, ook als serializer wordt overgeslagen):
    - `specific_weekdays` vereist minimaal 1 weekdag in mask
    - `custom_interval` vereist interval_days in [1, 365]

    Nieuwe `next_run_date`: `ritme_start.eerste_dag_nieuw_ritme` (keuze 3 okt,
    1a). Wat al klaarstaat blijft op zijn dag; het nieuwe ritme begint daarna, op
    `eerste` als die gekozen is, anders op de eerste geldige dag waarop het
    afhaalpunt open is. Een ongeldige `eerste` is een `InvalidFrequencyConfigError`.
    """
    from recurring_orders.models import (
        FREQUENCY_CHOICES,
        FREQUENCY_CUSTOM_INTERVAL,
        FREQUENCY_SPECIFIC_WEEKDAYS,
    )

    if not schedule.is_active:
        raise InactiveScheduleError(f"Schedule {schedule.pk} is niet actief; reactiveer eerst.")

    valid_choices = {choice[0] for choice in FREQUENCY_CHOICES}
    if new_frequency not in valid_choices:
        raise InvalidFrequencyConfigError(f"Onbekende frequency {new_frequency!r}.")

    if new_frequency == FREQUENCY_SPECIFIC_WEEKDAYS and not new_weekday_mask:
        raise InvalidFrequencyConfigError(
            "Bij 'specifieke weekdagen' moet je minimaal 1 weekdag kiezen."
        )
    if new_frequency == FREQUENCY_CUSTOM_INTERVAL and (
        new_interval_days is None or new_interval_days < 1 or new_interval_days > 365
    ):
        raise InvalidFrequencyConfigError(
            "Bij 'eigen interval' moet je een aantal dagen tussen 1 en 365 kiezen."
        )

    # Overlap-check: specific_weekdays mask MOET overlap met locatie open_days
    # hebben (anders genereert cron orders voor dagen waarop de bakkerij dicht is).
    if new_frequency == FREQUENCY_SPECIFIC_WEEKDAYS:
        # Alleen bij afhalen: de open dagen van het afhaalpunt begrenzen de mask.
        # Een bezorgafspraak heeft geen afhaalpunt en dus geen open dagen om
        # tegen te toetsen; er bestaat geen bezorgdagen-instelling. Wat daar
        # overblijft is de sluitingscheck bij het genereren zelf.
        template = schedule.template
        mask_location = template.pickup_location if template is not None else None
        if mask_location is not None:
            _validate_mask_location_overlap(new_weekday_mask, mask_location)

    # Voor non-mask/non-interval frequencies: forceer mask=[] / interval=None
    # zodat we geen stale waarden meeslepen.
    if new_frequency != FREQUENCY_SPECIFIC_WEEKDAYS:
        new_weekday_mask = []
    if new_frequency != FREQUENCY_CUSTOM_INTERVAL:
        new_interval_days = None

    # Keuze 3 okt (1a): wat klaarstaat blijft op zijn dag, het nieuwe ritme
    # begint daarna (op `eerste` als die gekozen is), op een dag dat het afhaalpunt
    # open is. Zie `ritme_start.eerste_dag_nieuw_ritme`.
    from recurring_orders.services.ritme_start import GeenStartdagError, eerste_dag_nieuw_ritme

    try:
        new_next_run = eerste_dag_nieuw_ritme(
            schedule, new_frequency, new_weekday_mask, new_interval_days, gekozen=eerste
        )
    except GeenStartdagError as err:
        raise InvalidFrequencyConfigError(str(err)) from err

    with transaction.atomic():
        old_frequency = schedule.frequency
        old_mask = list(schedule.weekday_mask or [])
        old_interval = schedule.interval_days
        old_next_run = schedule.next_run_date

        schedule.frequency = new_frequency
        schedule.weekday_mask = new_weekday_mask
        schedule.interval_days = new_interval_days
        schedule.next_run_date = new_next_run
        schedule.save(
            update_fields=[
                "frequency",
                "weekday_mask",
                "interval_days",
                "next_run_date",
                "updated_at",
            ]
        )

        log_frequency_changed(
            schedule=schedule,
            old_frequency=old_frequency,
            new_frequency=new_frequency,
            old_weekday_mask=old_mask,
            new_weekday_mask=new_weekday_mask,
            old_interval_days=old_interval,
            new_interval_days=new_interval_days,
            old_next_run_date=old_next_run,
            new_next_run_date=new_next_run,
            actor_user=actor_user,
            actor_type=actor_type,
        )
        # Uitzonderingen en weekdag-sets buiten het nieuwe ritme vervallen mee (COMMIT_15).
        from recurring_orders.services.uitzondering_opruimen import ruim_uitzonderingen_op

        ruim_uitzonderingen_op(schedule)

    return schedule
