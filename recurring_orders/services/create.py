"""Create/update/pause/resume/stop services voor OrderSchedule.

Dwingt business rules fail-closed af (ADR-0002 regel 2): callers die de
Serializer-laag overslaan (management commands, shell, toekomstige code)
kunnen de regels niet omzeilen.

Sinds COMMIT_8: bij `create_schedule` wordt altijd een `ScheduleTemplate`
aangemaakt en aan de `OrderSchedule.template`-FK gekoppeld via
`_ensure_schedule_template_link`. De feature-flag uit COMMIT_6 is verwijderd:
de dual-write-fase is voltooid, het nieuwe template-pad is standaard.

De oude `OrderSchedule.template_order`-FK is sinds COMMIT_8 deprecated maar
wordt nog wel ingevuld bij nieuwe schedules voor backward-compat met de
unique-constraint en de "Op basis van bestelling X"-UI-display. Definitieve
verwijdering valt buiten dit plan-scope (audit-vangnet 6+ maanden).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.apps import apps as live_apps
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext, gettext_noop

from core.logging import get_logger
from customers.models import Customer
from notifications.email_queue.enqueue import enqueue
from orders.models import Order
from recurring_orders._backfill_schedule_templates import ensure_template_for_schedule
from recurring_orders.models import (
    FREQUENCY_CUSTOM_INTERVAL,
    FREQUENCY_SPECIFIC_WEEKDAYS,
    OrderSchedule,
    ScheduleOrderLink,
)
from recurring_orders.schedule_helpers import first_run_after
from recurring_orders.services.temporary_location import temporary_location_refusal

logger = get_logger(__name__)


def _log_schedule_activity(
    schedule: OrderSchedule,
    actor_user: Any | None,
    action: str,
) -> None:
    """Registreer een schedule-mutatie in de activity-log (support-snapshot).

    Betekenisvolle gebruikersactie op een herhaalafspraak (pauze/hervat/stop):
    landt via `core.log_activity` in het support-snapshot en de klant-timeline,
    zodat achteraf te achterhalen is wie/wanneer een herhaling wijzigde. Faalt
    nooit de mutatie: log-fouten worden geslikt en gelogd.
    """
    from core.services.activity_log import log_activity

    try:
        log_activity(
            tenant=schedule.tenant,
            actor=actor_user,
            action=action,
            target_type="order_schedule",
            target_id=schedule.pk,
            target_label=schedule.customer.name,
        )
    except Exception:
        logger.exception("schedule_activity_log_failed", schedule_id=schedule.pk, action=action)


def _na_commit_vaste_mail(
    schedule: OrderSchedule,
    *,
    mail_type: str,
    recipient: str,
    context_ids: dict[str, Any],
    idempotency_key: str,
) -> None:
    """Enqueue na commit, in de taal van de vaste bestelling (COMMIT_78C001).

    Event-ID is de bestaande idempotentiesleutel; met de uitrolvlag uit of bij een fout
    gaat precies dezelfde mail als vroeger (NL, zonder referentie).
    """

    def _na_commit() -> None:
        from notifications.services.communication_context import context_voor_queue

        context = context_voor_queue(
            tenant=schedule.tenant,
            event_key=idempotency_key,
            recipient=recipient,
            schedule=schedule,
            customer=schedule.customer,
        )
        enqueue(
            tenant_id=schedule.tenant_id,
            mail_type=mail_type,
            recipient=recipient,
            context_ids=context_ids,
            idempotency_key=idempotency_key,
            communication_context=context,
        )

    transaction.on_commit(_na_commit)


def _enqueue_schedule_created(schedule: OrderSchedule, *, via_mandate: bool) -> None:
    """Bevestig een nieuwe rekening-afspraak na commit, eenmaal per schedule.

    Het incassopad heeft een eigen bevestigmail zodra de machtiging geldig is.
    Zonder e-mailadres blijft de afspraak geldig en wordt niets ingepland.
    """
    if via_mandate:
        return
    email = (schedule.customer.email or "").strip()
    if not email:
        logger.warning("schedule_created_mail_skipped_no_email", schedule_id=schedule.pk)
        return

    _na_commit_vaste_mail(
        schedule,
        mail_type="recurring_schedule_created",
        recipient=email,
        context_ids={"schedule_id": schedule.pk},
        idempotency_key=f"recurring-schedule-created:{schedule.pk}",
    )


def _enqueue_schedule_stopped(schedule: OrderSchedule) -> None:
    """Zet de mail "Je vaste bestelling is gestopt" in de queue, na commit.

    Contract: één mail per vaste bestelling (idempotency-key op het id; stoppen
    gebeurt één keer). De inhoud (wat nog doorgaat) wordt bij verzenden gelezen.
    Zonder e-mailadres gebeurt er niets. Zelfde pad voor klant en bakker.
    """
    email = (schedule.customer.email or "").strip()
    if not email:
        logger.warning("schedule_stopped_mail_skipped_no_email", schedule_id=schedule.pk)
        return
    _na_commit_vaste_mail(
        schedule,
        mail_type="recurring_schedule_stopped",
        recipient=email,
        context_ids={"schedule_id": schedule.pk},
        idempotency_key=f"recurring-schedule-stopped:{schedule.pk}",
    )


def venster_links(
    schedule: OrderSchedule, boundary_date: date, *, only_run_date: bool = False
) -> list[ScheduleOrderLink]:
    """De klaarstaande links die pauzeren (t/m `boundary_date`) of overslaan (precies die run) raakt.

    Eén bron voor het annuleren (`_cancel_window_orders`) en de pauze-preview, zodat
    de bevestiging nooit iets anders belooft dan er gebeurt. Of een order echt
    vervalt beslist daarna `OrderEditService.can_edit`.
    """
    from recurring_orders.services.order_link import afhaaldag

    if only_run_date:
        return list(
            schedule.links.filter(run_date=boundary_date)
            .select_related("order")
            .order_by("run_date")
        )
    # Pauze: op de echte leverdag. Een bestelling die naar ná de pauze verzet is, valt er
    # niet onder, ook al ligt zijn ritmedag erin (koude blik ronde 3).
    kandidaten = schedule.links.filter(
        Q(run_date__lte=boundary_date)
        | Q(order__pickup_date__lte=boundary_date)
        | Q(order__delivery_date__lte=boundary_date)
    ).select_related("order")
    return sorted(
        (link for link in kandidaten if afhaaldag(link) <= boundary_date),
        key=lambda link: link.run_date,
    )


def _cancel_window_orders(
    schedule: OrderSchedule,
    boundary_date: date,
    actor_user: Any | None,
    *,
    only_run_date: bool = False,
) -> int:
    """Annuleer al-aangemaakte venster-orders die nog vóór hun cutoff vallen.

    Bij pauzeren/skippen maakt het systeem soms al orders (7 dagen vooruit) voor
    afhaaldagen binnen het venster (`run_date <= boundary_date`). Die ruimen we
    op zodat de bakker geen brood bakt dat niemand ophaalt. Criterium: alleen
    orders waarvoor `OrderEditService.can_edit` True is (nog vóór de cutoff,
    niet-terminaal, geen open bijbetaling). Orders ná de cutoff zitten al in de
    productie-pipeline en blijven staan. Annuleren gebeurt zonder de per-order
    klant-mail (de klant krijgt in plaats daarvan één pauze-bevestiging).

    `only_run_date=True` (overslaan): alleen de order van precies die run. Een
    eerdere run die al klaarstaat is een andere levering; met het venster-filter
    vielen bij één klik op Sla over twee leveringen weg.

    Retourneert het aantal geannuleerde orders.
    """
    from core.services.activity_log import log_activity
    from orders.services.order_cancel import OrderCancelService
    from recurring_orders.services.levering import mag_vervallen

    cancel_svc = OrderCancelService()
    cancelled = 0
    links = venster_links(schedule, boundary_date, only_run_date=only_run_date)
    for link in links:
        order = link.order
        # Ook de klant-cutoff op de bezorgdag (koude blik 29 sep): een bezorging die
        # al onderweg is vervalt niet door een pauze.
        # Online betaald gaat altijd door: annuleren betaalt niets terug (koude blik 2).
        if not mag_vervallen(order):
            continue
        cancel_svc.cancel(
            order,
            actor=actor_user,
            reason="Herhaling gepauzeerd",
            notify_customer=False,
        )
        # Extra's in die bestelling schuiven mee naar de keer na de pauze (beslissing 1,
        # koude blik ronde 2), net als bij Sla over.
        from recurring_orders.services.skip_levering import _heropen_extras

        _heropen_extras(order)
        log_activity(
            tenant=schedule.tenant,
            actor=actor_user,
            action="recurring_order_cancelled_by_pause",
            target_type="order",
            target_id=order.pk,
            target_label=order.order_number or "",
        )
        cancelled += 1
    return cancelled


def _enqueue_pause_confirmation(
    schedule: OrderSchedule,
    resume_date: date,
    idempotency_key: str,
    *,
    overgeslagen: date | None = None,
    vervallen: list[date] | None = None,
) -> None:
    """Enqueue één pauze-bevestiging naar de klant (na commit).

    `vervallen`: datums van eenmalige aanpassingen die door de pauze wegvallen; de
    mail noemt ze (COMMIT_15).

    Geen mail als de klant geen e-mailadres heeft (fail-safe: geen crash op een
    lege recipient). context_ids bevat alleen ids/datum, geen klantdata.
    """
    recipient = schedule.customer.email if schedule.customer else ""
    if not recipient:
        logger.info("pause_confirmation_skipped_no_email", schedule_id=schedule.pk)
        return
    _na_commit_vaste_mail(
        schedule,
        mail_type="auto_recurring_paused",
        recipient=recipient,
        context_ids={
            "schedule_id": schedule.id,
            "resume_date": resume_date.isoformat(),
            **({"skipped_date": overgeslagen.isoformat()} if overgeslagen else {}),
            **({"vervallen": [d.isoformat() for d in vervallen]} if vervallen else {}),
        },
        idempotency_key=idempotency_key,
    )


class ScheduleValidationError(Exception):
    """Business-rule overtreding bij schedule-create/update/pause."""


DUPLICATE_SCHEDULE_MESSAGE = gettext_noop(
    "Er bestaat al een herhaling voor deze bestelling. Stop de bestaande "
    "herhaling eerst of pas hem aan via 'Mijn herhalingen'."
)
# Fulfilment-datum, niet afhaaldatum: een bezorgbestelling heeft geen
# `pickup_date`, en de oude vergelijking sloeg daardoor stil over. Een startdatum
# op de bezorgdag van de bronbestelling levert dan een tweede bestelling voor
# diezelfde dag.
START_DATE_AFTER_TEMPLATE_MESSAGE = (
    "start_date moet na de afhaal- of bezorgdatum van de bronbestelling liggen."
)
# Eigen verkooppunt: geen omzet, dus nooit een vaste bestelling (die zou retailprijs
# rekenen). Zie docs/features/eigen-verkooppunten.md.
INTERN_NIET_HERHALEN = "Een interne bestelling voor een eigen verkooppunt kan niet herhaald worden."


def _customer_allows_on_account(
    *, customer: Customer, tenant: Any, template_order: Order | None = None
) -> bool:
    """Mag deze klant in deze tenant zonder incasso een vaste bestelling starten?

    Waarheids-contract: True als het account op rekening koopt, of als deze
    bronbestelling de klant echt niets kost (``self_start.nulpad_voor_bestelling``:
    100% korting, afhalen, live bedrag nul); die kan niet via incasso en loopt
    daarom op rekening. Geen account, of een account van een andere tenant: False.

    Via ``account_for_customer`` zodat het account daarna in het geheugen van het
    klantobject zit; ``_zet_op_rekening_als_klant_niets_betaalt`` leest het dan
    zonder tweede query.
    """
    from accounts.utils import account_for_customer
    from recurring_orders.services.self_start import nulpad_voor_bestelling

    account = account_for_customer(customer)
    if account is None or account.tenant_id != tenant.id:
        return False
    return bool(account.allows_on_account or nulpad_voor_bestelling(account, template_order))


def _validate_schedule_inputs(
    *,
    tenant: Any,
    customer: Customer,
    template_order: Order | None,
    frequency: str,
    weekday_mask: list[int],
    interval_days: int | None,
    start_date: date,
    created_by_tenant: bool,
    via_mandate: bool = False,
) -> None:
    """Centrale business-rule check, gebruikt door create en update.

    `template_order` is sinds COMMIT_8 nullable. Bij `create_schedule` wordt
    het door de API verplicht, bij `update_schedule` kan de schedule een
    None-template_order hebben en wordt de tenant/customer-koppeling
    overgeslagen (gegarandeerd door schedule.tenant + customer FKs).
    """
    if template_order is not None:
        if template_order.tenant_id != tenant.id:
            raise ScheduleValidationError("template_order behoort tot een andere bakkerij.")
        if template_order.customer_id != customer.id:
            raise ScheduleValidationError("template_order behoort tot een andere klant.")
        if template_order.is_intern:
            raise ScheduleValidationError(INTERN_NIET_HERHALEN)
        bron_datum = template_order.fulfilment_date
        if bron_datum is not None and start_date <= bron_datum:
            raise ScheduleValidationError(START_DATE_AFTER_TEMPLATE_MESSAGE)
        location_refusal = temporary_location_refusal(template_order.pickup_location)
        if location_refusal is not None:
            raise ScheduleValidationError(location_refusal)
        from gifts.services.order_policy import ensure_order_not_gift_template

        try:
            ensure_order_not_gift_template(template_order)
        except ValueError as exc:
            raise ScheduleValidationError(str(exc)) from exc

    if frequency == FREQUENCY_SPECIFIC_WEEKDAYS and not weekday_mask:
        raise ScheduleValidationError(
            "Bij specific_weekdays moet weekday_mask minimaal een weekdag bevatten."
        )
    if frequency == FREQUENCY_CUSTOM_INTERVAL:
        if interval_days is None or interval_days < 1 or interval_days > 365:
            raise ScheduleValidationError(
                "Bij custom_interval moet interval_days tussen 1 en 365 liggen."
            )

    if start_date < timezone.localdate():
        raise ScheduleValidationError("start_date mag niet in het verleden liggen.")

    if (
        not created_by_tenant
        and not via_mandate
        and not _customer_allows_on_account(
            customer=customer, tenant=tenant, template_order=template_order
        )
    ):
        raise ScheduleValidationError(
            "Klant-initiated herhaling vereist een rekeningbestel-account "
            "(CustomerAccount.allows_on_account=True)."
        )


def _schedule_already_exists(*, tenant: Any, customer: Customer, template_order: Order) -> bool:
    """Een lopende of nog te bevestigen afspraak blokkeert een duplicaat.

    Inactieve (gestopte) schedules mogen vervangen worden door een nieuwe.
    """
    return (
        OrderSchedule.objects.filter(
            tenant=tenant,
            customer=customer,
            template_order=template_order,
        )
        .filter(Q(is_active=True) | Q(awaiting_confirmation=True))
        .exists()
    )


REASON_TEMPLATE_COUNTER = gettext_noop(
    "Van een verkoop aan de toonbank kan geen vaste bestelling gemaakt worden. "
    "Kies een bestelling die je afhaalt of laat bezorgen."
)
REASON_TEMPLATE_NO_PICKUP_LOCATION = gettext_noop(
    "Een vaste bestelling kan alleen op een bestelling met een afhaalpunt. Bij "
    "deze bestelling staat geen afhaalpunt."
)
REASON_TEMPLATE_NO_DELIVERY_ADDRESS = gettext_noop(
    "Deze bestelling wordt bezorgd, maar er staat nergens een bezorgadres. Vul "
    "eerst een bezorgadres in op de klantkaart."
)
REASON_TEMPLATE_NO_SHIPPING_PRODUCT = gettext_noop(
    "Deze bakkerij heeft nog geen verzendkostenproduct ingesteld. Zonder dat kan "
    "een bezorging niet automatisch terugkomen."
)
REASON_TEMPLATE_ONBEKEND = gettext_noop(
    "Van deze bestelling kan geen vaste bestelling gemaakt worden. Neem contact op met de bakkerij."
)

# Elke statuscode uit `ensure_template_for_schedule` heeft hier een tekst. Komt er
# een status bij zonder tekst, dan valt hij terug op REASON_TEMPLATE_ONBEKEND en
# leest de klant een nietszeggende zin; daarom hoort een nieuwe status en zijn
# tekst in dezelfde commit.
_TEMPLATE_WEIGERINGEN = {
    "skipped_counter": REASON_TEMPLATE_COUNTER,
    "skipped_no_pickup_location": REASON_TEMPLATE_NO_PICKUP_LOCATION,
    "skipped_no_delivery_address": REASON_TEMPLATE_NO_DELIVERY_ADDRESS,
    "skipped_no_shipping_product": REASON_TEMPLATE_NO_SHIPPING_PRODUCT,
}


def _ensure_schedule_template_link(schedule: OrderSchedule) -> None:
    """Maak (of vind) een ScheduleTemplate en koppel aan schedule.template-FK.

    Sinds COMMIT_8: altijd actief (geen feature-flag meer). De dual-write-fase
    is voltooid en het nieuwe template-pad is de standaard. Idempotent via
    `legacy_schedule_id`: bij her-runs wordt geen duplicaat aangemaakt.

    Waarheids-contract: er is na afloop een template gekoppeld, of er is een
    `ScheduleValidationError` met een reden die de klant kan lezen. Er bestaat
    geen derde uitkomst meer. Tot 1 sep 2026 logde deze functie de weigering
    alleen en gaf hij `None` terug; de afspraak bleef dan staan met
    `template=None` en `generate_due_order` sloeg hem elke week stil over
    (`services/generate.py`). Dat is een doodgeboren afspraak die de klant
    nergens ziet, en die is niet meer acceptabel nu de knop in de checkout
    staat. Bestaande rijen met `template=None` blijven staan zoals ze staan:
    dit dicht alleen het aanmaakpad.
    """
    template, status = ensure_template_for_schedule(live_apps, schedule)
    if template is None:
        logger.info(
            "schedule_template_link_refused",
            extra={"schedule_id": schedule.id, "status": status},
        )
        raise ScheduleValidationError(_TEMPLATE_WEIGERINGEN.get(status, REASON_TEMPLATE_ONBEKEND))
    if schedule.template_id != template.id:
        schedule.template = template
        schedule.save(update_fields=["template", "updated_at"])


def _zet_op_rekening_als_klant_niets_betaalt(schedule: OrderSchedule) -> None:
    """Een bestelling die de klant niets kost, wordt een afspraak op rekening.

    Waarheids-contract: kost de bronbestelling de klant echt niets
    (``nulpad_voor_bestelling``: 100% korting, afhalen, live bedrag nul), dan staat
    de template na afloop op ``on_account``, wat de bronbestelling ook had. Zonder
    deze stap nam de template de ``mollie`` van de webshopbestelling over en maakte
    de generator elke week een onbetaalbare Mollie-order van nul euro met
    betaalherinnering. Kost hij wel iets, of is het een andere klant, dan verandert
    er niets. Eén plek voor alle ingangen, want die lopen allemaal door
    ``create_schedule``. De afspraak krijgt dan ook het kenmerk
    ``zonder_betaalweg_bedoeld``: valt een latere order toch niet op nul uit
    (korting gedaald), dan maakt de generator geen order op rekening maar meldt hij
    het de bakker (``generate._zonder_betaalweg``), wie de afspraak ook maakte.
    """
    # audit: geen gebruikersactie - onderdeel van create_schedule, dat zelf logt
    from accounts.utils import account_for_customer
    from recurring_orders.services.self_start import nulpad_voor_bestelling

    template = schedule.template
    if template is None:
        return
    account = account_for_customer(schedule.customer)
    if not nulpad_voor_bestelling(account, schedule.template_order):
        return
    if template.payment_method != "on_account":
        template.payment_method = "on_account"
        template.save(update_fields=["payment_method"])
    # Met rekening-vinkje is er een betaalweg (de factuur): dan geen kenmerk.
    if account is not None and not account.allows_on_account:
        _zet_kenmerk(schedule, True)


def _zet_betaalwijze_die_doorloopt(schedule: OrderSchedule, *, door_bakker: bool) -> None:
    """Schrijf ``betaalwijze_voor_afspraak`` op de template, alleen als hij verandert."""
    # audit: geen gebruikersactie - onderdeel van create_schedule, dat zelf logt
    template = schedule.template
    if template is None:
        return
    from recurring_orders.services.betaalwijze_afspraak import betaalwijze_voor_afspraak

    doel = betaalwijze_voor_afspraak(
        template.payment_method, door_bakker=door_bakker, tenant=schedule.tenant
    )
    if template.payment_method == doel:
        return
    template.payment_method = doel
    template.save(update_fields=["payment_method"])


def _zet_kenmerk(schedule: OrderSchedule, waarde: bool) -> None:
    """Schrijf ``zonder_betaalweg_bedoeld`` alleen als hij verandert."""
    if schedule.zonder_betaalweg_bedoeld == waarde:
        return
    schedule.zonder_betaalweg_bedoeld = waarde
    schedule.save(update_fields=["zonder_betaalweg_bedoeld", "updated_at"])


def kenmerk_na_betaalwijze(schedule: OrderSchedule) -> None:
    """Werk ``zonder_betaalweg_bedoeld`` bij nadat iemand de betaalwijze koos.

    Waarheids-contract (keuze van de productowner 1a, koude blik 3): het kenmerk volgt een
    bewuste keuze, niet de accountstand van later.
    - Template op incasso: kenmerk uit (er is een betaalweg).
    - Template op rekening voor een klant zonder rekening-vinkje, en de afspraak kost
      hem echt niets (``nulpad_voor_afspraak``: 100% korting, afhalen, live bedrag
      nul): kenmerk aan. Kost hij iets, dan geen kenmerk: dan is het een gewone
      afspraak op rekening, en de generator maakt gewoon de order.
    - Anders: ongewijzigd.
    Voor de bakkerspaden (``mandate_switch``, de expliciete keuze bij aanmaken) en
    de checkout-activatie. Muteert alleen het kenmerk.
    """
    # audit: geen gebruikersactie - onderdeel van een betaalwijze-wissel die zelf logt
    from accounts.utils import account_for_customer
    from recurring_orders.services.self_start import nulpad_voor_afspraak

    template = schedule.template
    if template is None:
        return
    if template.payment_method == "direct_debit":
        _zet_kenmerk(schedule, False)
        return
    if template.payment_method != "on_account":
        return
    account = account_for_customer(schedule.customer)
    if (
        account is not None
        and not account.allows_on_account
        and nulpad_voor_afspraak(account, schedule)
    ):
        _zet_kenmerk(schedule, True)


def wis_kenmerk_bij_rekening(customer: Customer) -> int:
    """De bakker zette het rekening-vinkje aan: het kenmerk gaat van al zijn afspraken af.

    Waarheids-contract: na afloop draagt geen vaste bestelling van deze klant (in
    zijn eigen tenant) meer ``zonder_betaalweg_bedoeld``; er is nu een betaalweg (de
    factuur). Geeft het aantal gewijzigde afspraken terug.
    """
    # audit: geen gebruikersactie - gevolg van de instelling-wijziging, die de view logt
    gewijzigd: int = (
        OrderSchedule.objects.for_tenant(customer.tenant)
        .filter(customer=customer, zonder_betaalweg_bedoeld=True)
        .update(zonder_betaalweg_bedoeld=False, updated_at=timezone.now())
    )
    return gewijzigd


def create_schedule(
    *,
    tenant: Any,
    customer: Customer,
    template_order: Order,
    frequency: str,
    weekday_mask: list[int],
    interval_days: int | None,
    start_date: date,
    created_by_tenant: bool,
    via_mandate: bool = False,
    actor_user: Any | None = None,
    language: str = "",
    recorded_language: str = "",
) -> OrderSchedule:
    """Maak een nieuwe schedule aan na validatie van business rules.

    Taal (COMMIT_56): `language` is de keuze van een klant die zelf start en moet een
    vrijgegeven taal van deze tenant zijn (anders `ValueError`, er ontstaat niets). Zonder
    keuze de opgeslagen klantvoorkeur, anders de tenantstandaard of NL; dezelfde regel als
    de ordertaal. De taal van een medewerker telt nooit mee.

    `recorded_language` (COMMIT_57) is een al vastgelegde keuze uit een onveranderlijke
    checkout (de taal van de bronorder). Die wordt alleen op ondersteuning getoetst, niet
    opnieuw op vrijgave: een latere activatie houdt de oorspronkelijke keuze. Beide
    tegelijk meegeven is een fout.

    `next_run_date` wordt initieel gelijkgesteld aan `start_date`. De echte
    berekening (volgende run-datum na een run) komt in commit 3 via
    `schedule_helpers.calculate_next_run_date`.

    Dual-write: als `RECURRING_TEMPLATE_DUAL_WRITE` aan staat wordt direct na
    create een `ScheduleTemplate` aangemaakt en aan `schedule.template` gekoppeld.
    """
    from core.language_policy import (
        require_selectable_language,
        require_supported_language,
        resolve_interactive_language,
    )

    if language and recorded_language:
        raise ValueError("language_conflict")
    if recorded_language:
        schedule_language = require_supported_language(recorded_language)
    elif language:
        schedule_language = require_selectable_language(tenant, language)
    else:
        schedule_language = resolve_interactive_language(tenant, customer.language_preference)
    _validate_schedule_inputs(
        via_mandate=via_mandate,
        tenant=tenant,
        customer=customer,
        template_order=template_order,
        frequency=frequency,
        weekday_mask=weekday_mask,
        interval_days=interval_days,
        start_date=start_date,
        created_by_tenant=created_by_tenant,
    )
    # De eerste dag (en de vaste weekdagen) moet echt kunnen: afhaalpunt open, producten
    # te krijgen; anders een afspraak die nooit levert (E2E Fase B). Alleen bij aanmaken:
    # bij een update hoort de toets bij de huidige afspraak, niet bij de oude bron.
    from recurring_orders.services.eerste_dag import toets_eerste_dag

    toets_eerste_dag(template_order, start_date, frequency, weekday_mask)
    # "Herhaal automatisch" kopieert elke orderregel naar de afspraak. Een oude
    # regel op een hoofdproduct dat nu alleen via een variant te bestellen is,
    # zou elke generatie stil laten mislukken: nu direct een nette weigering.
    from products.services.bestelbaar import weiger_hoofdproduct_met_varianten

    try:
        weiger_hoofdproduct_met_varianten(
            tenant,
            template_order.lines.filter(product__isnull=False).values_list("product_id", flat=True),
        )
    except ValueError as err:
        raise ScheduleValidationError(str(err)) from err
    # Eén transactie: weigert `_ensure_schedule_template_link` de bestelling
    # (bezorging, of geen afhaalpunt), dan rolt de zojuist aangemaakte
    # OrderSchedule mee terug. Zonder dit bleef er een afspraak zonder template
    # staan, en dat is precies de doodgeboren rij die deze weigering afschaft.
    try:
        with transaction.atomic():
            # Serialiseer alle aanmaakpogingen voor dezelfde bronbestelling. De
            # databaseconstraint beschermt actieve afspraken; deze rij-lock
            # beschermt ook de korte overgang naar awaiting_confirmation bij
            # een incasso-aanvraag.
            # tenant-unscoped: template_order is hierboven door _validate_schedule_inputs aan tenant en klant gebonden.
            Order.objects.select_for_update().only("pk").get(pk=template_order.pk)
            if _schedule_already_exists(
                tenant=tenant, customer=customer, template_order=template_order
            ):
                raise ScheduleValidationError(DUPLICATE_SCHEDULE_MESSAGE)
            schedule = OrderSchedule.objects.create(
                tenant=tenant,
                customer=customer,
                template_order=template_order,
                frequency=frequency,
                weekday_mask=weekday_mask,
                interval_days=interval_days,
                start_date=start_date,
                next_run_date=start_date,
                created_by_tenant=created_by_tenant,
                language=schedule_language,
            )
            _ensure_schedule_template_link(schedule)
            if not via_mandate:
                _zet_op_rekening_als_klant_niets_betaalt(schedule)
                _zet_betaalwijze_die_doorloopt(schedule, door_bakker=created_by_tenant)
    except IntegrityError as exc:
        if _schedule_already_exists(
            tenant=tenant, customer=customer, template_order=template_order
        ):
            raise ScheduleValidationError(DUPLICATE_SCHEDULE_MESSAGE) from exc
        raise
    _log_schedule_activity(schedule, actor_user, "recurring_schedule_created")
    _enqueue_schedule_created(schedule, via_mandate=via_mandate)
    return schedule


def update_schedule(schedule: OrderSchedule, **fields: Any) -> OrderSchedule:
    """Update mutable velden op een bestaande schedule met fail-closed validatie.

    Toegestane velden: frequency, weekday_mask, interval_days, start_date.
    Niet via deze functie: pause/resume/stop (eigen helpers), tenant/customer/
    template_order (immutable na create), is_active (alleen via stop_schedule).
    """
    allowed = {"frequency", "weekday_mask", "interval_days", "start_date"}
    invalid = set(fields) - allowed
    if invalid:
        raise ScheduleValidationError(
            f"Velden niet toegestaan via update_schedule: {sorted(invalid)}"
        )

    merged = {
        "frequency": fields.get("frequency", schedule.frequency),
        "weekday_mask": fields.get("weekday_mask", schedule.weekday_mask),
        "interval_days": fields.get("interval_days", schedule.interval_days),
        "start_date": fields.get("start_date", schedule.start_date),
    }
    _validate_schedule_inputs(
        tenant=schedule.tenant,
        customer=schedule.customer,
        template_order=schedule.template_order,
        frequency=merged["frequency"],
        weekday_mask=merged["weekday_mask"],
        interval_days=merged["interval_days"],
        start_date=merged["start_date"],
        created_by_tenant=schedule.created_by_tenant,
    )

    for field, value in merged.items():
        setattr(schedule, field, value)
    schedule.save(update_fields=[*merged.keys(), "updated_at"])
    return schedule


def pause_schedule(
    schedule: OrderSchedule,
    *,
    until_date: date,
    actor_user: Any | None = None,
    actor_type: str | None = None,
    skip_kind: str = "window_pause",
    verwacht_vervalt: list[str] | None = None,
) -> OrderSchedule:
    """Pauzeer schedule "tot en met" until_date en schuif door op afhaaldatum.

    Zet `next_run_date` op de eerste afhaal strikt na until_date, bewaart
    `paused_until = until_date` als marker voor de cron-gate, annuleert de
    al-aangemaakte venster-orders die nog vóór hun cutoff vallen (zonder
    per-order klant-mail), en stuurt de klant één pauze-bevestiging met de
    nieuwe afhaaldatum. Schrijft `core.AuditLog` (`schedule_paused`) plus een
    `log_activity` voor het support-snapshot. Hele operatie in één transactie.
    """
    from core.models.audit_log import ActorType
    from recurring_orders.services.audit import log_schedule_paused

    if until_date <= timezone.localdate():
        raise ScheduleValidationError("Pauze-datum moet in de toekomst liggen.")
    if verwacht_vervalt is not None:
        # De pauze-bevestiging noemde deze bestellingen onder "Dit vervalt"; is dat
        # intussen anders (cutoff voorbij), dan niets doen (koude blik ronde 2).
        from recurring_orders.services.levering import VERANDERD_MELDING, LeveringVeranderdError
        from recurring_orders.services.levering_preview import pauze_preview

        vervalt = pauze_preview(schedule, until_date)["vervalt"]
        if sorted(k["order_number"] for k in vervalt) != sorted(verwacht_vervalt):
            raise LeveringVeranderdError(gettext(VERANDERD_MELDING))

    with transaction.atomic():
        old_until = schedule.paused_until
        # Doorschuiven op afhaaldatum ("tot en met"): eerste afhaal strikt na
        # until_date. paused_until blijft als marker voor de cron-gate (COMMIT_6).
        resume_date = first_run_after(
            frequency=schedule.frequency,
            weekday_mask=schedule.weekday_mask,
            interval_days=schedule.interval_days,
            from_date=schedule.next_run_date,
            until_date=until_date,
        )
        schedule.next_run_date = resume_date
        schedule.paused_until = until_date
        schedule.save(update_fields=["next_run_date", "paused_until", "updated_at"])

        _cancel_window_orders(schedule, until_date, actor_user)
        # Uitzonderingen binnen de pauze vervallen mee en staan in de pauzemail (COMMIT_15).
        from recurring_orders.services.uitzondering_opruimen import ruim_uitzonderingen_op

        opgeruimd = ruim_uitzonderingen_op(schedule)

        log_schedule_paused(
            schedule=schedule,
            old_until=old_until,
            new_until=until_date,
            skip_kind=skip_kind,
            actor_user=actor_user,
            actor_type=actor_type or ActorType.SYSTEM,
        )
        _log_schedule_activity(schedule, actor_user, "recurring_schedule_paused")
        _enqueue_pause_confirmation(
            schedule,
            resume_date,
            idempotency_key=f"recurring-paused:{schedule.id}:{until_date.isoformat()}",
            vervallen=opgeruimd.dagen,
        )
    return schedule


def skip_next_run(
    schedule: OrderSchedule,
    *,
    actor_user: Any | None = None,
    actor_type: str | None = None,
    verwacht_datum: date | None = None,
) -> OrderSchedule:
    """Sla precies de eerstvolgende geplande afhaal over.

    Schuift `next_run_date` één afhaal door (via `first_run_after`) en annuleert
    de al-aangemaakte order voor de overgeslagen afhaal als die nog vóór de
    cutoff valt (zit hij al in de pipeline, dan blijft hij staan). De klant
    krijgt dezelfde pauze-bevestiging met de nieuwe afhaaldatum.
    """
    from core.models.audit_log import ActorType
    from recurring_orders.services.audit import log_next_run_date_changed
    from recurring_orders.services.skip_levering import sla_klaarstaande_over

    # Eerstvolgende levering klaar en te wijzigen: die bestelling vervalt (beslissing 3).
    # `verwacht_datum`: wat de bevestiging liet zien; wijkt dat af, dan niets doen.
    if sla_klaarstaande_over(
        schedule, actor_user=actor_user, actor_type=actor_type, verwacht_datum=verwacht_datum
    ):
        schedule.refresh_from_db()
        return schedule

    from recurring_orders.services.overgeslagen import (
        overgeslagen_dagen,
        volgende_niet_overgeslagen,
    )

    with transaction.atomic():
        # Een al overgeslagen levering (uitzondering) sla je niet nog eens over (COMMIT_18).
        overgeslagen = overgeslagen_dagen(schedule)
        skipped_date = volgende_niet_overgeslagen(schedule, schedule.next_run_date, overgeslagen)
        if verwacht_datum is not None and verwacht_datum != skipped_date:
            from recurring_orders.services.levering import (
                VERANDERD_MELDING,
                LeveringVeranderdError,
            )

            raise LeveringVeranderdError(gettext(VERANDERD_MELDING))
        resume_date = first_run_after(
            frequency=schedule.frequency,
            weekday_mask=schedule.weekday_mask,
            interval_days=schedule.interval_days,
            from_date=skipped_date,
            until_date=skipped_date,
        )
        overgeslagen = {*overgeslagen, skipped_date}
        resume_date = volgende_niet_overgeslagen(schedule, resume_date, overgeslagen)
        # De dag zelf onthouden als uitzondering, niet door `next_run_date` door te
        # schuiven: anders brengt pauze + Hervat hem terug, en ruimt de opruimstap hem
        # weg als "vervallen" (koude blik F, 4 okt). Generator, agenda en
        # `volgende_levering` slaan een overslaan-uitzondering al over (COMMIT_13/18).
        _onthoud_overgeslagen(schedule, skipped_date, actor_type or ActorType.SYSTEM, overgeslagen)

        _cancel_window_orders(schedule, skipped_date, actor_user, only_run_date=True)

        log_next_run_date_changed(
            schedule=schedule,
            old_date=skipped_date,
            new_date=resume_date,
            actor_user=actor_user,
            actor_type=actor_type or ActorType.SYSTEM,
        )
        _log_schedule_activity(schedule, actor_user, "recurring_schedule_skipped")
        _enqueue_pause_confirmation(
            schedule,
            resume_date,
            idempotency_key=f"recurring-skip:{schedule.id}:{skipped_date.isoformat()}",
            overgeslagen=skipped_date,
        )
    return schedule


def _onthoud_overgeslagen(
    schedule: OrderSchedule, dag: date, actor_type: str, overgeslagen: set[date]
) -> None:
    """Leg een overgeslagen levering vast als `ScheduleRunException(soort=overslaan)`.

    Een bestaande niet-toegepaste uitzondering op die dag (eenmalig anders) wordt
    overslaan; de cache van `overgeslagen` op het object loopt mee.
    """
    # audit: geen gebruikersactie - onderdeel van skip_next_run, dat zelf logt
    from recurring_orders.models import SOORT_OVERSLAAN, ScheduleRunException
    from recurring_orders.services.overgeslagen import _CACHE

    ScheduleRunException.objects.update_or_create(
        tenant=schedule.tenant,
        schedule=schedule,
        run_date=dag,
        defaults={"soort": SOORT_OVERSLAAN, "regels": [], "created_by_actor": actor_type},
    )
    if getattr(schedule, _CACHE, None) is not None:
        setattr(schedule, _CACHE, overgeslagen)


def resume_schedule(
    schedule: OrderSchedule,
    *,
    actor_user: Any | None = None,
    actor_type: str | None = None,
) -> OrderSchedule:
    """Hervat een gepauzeerde vaste bestelling: pauze weg, ritme weer vanaf nu.

    Contract: alleen een lopende pauze (`paused_until` vandaag of later), anders
    `ScheduleValidationError` (fail-closed, de API geeft 400). Wist `paused_until`
    en zet `next_run_date` terug op `ritme_start.eerste_dag_na_hervatten` (eerste
    geldige ritmedag na vandaag, nooit later dan gepland). Zonder geldige dag blijft
    de geplande dag staan. Wat de pauze annuleerde komt niet terug: die dagen zijn
    bezet. Schrijft AuditLog bij een datumwijziging plus `log_activity`.
    """
    from core.models.audit_log import ActorType
    from recurring_orders.services.audit import log_next_run_date_changed
    from recurring_orders.services.ritme_start import GeenStartdagError, eerste_dag_na_hervatten

    if schedule.paused_until is None or schedule.paused_until < timezone.localdate():
        raise ScheduleValidationError("Deze vaste bestelling is niet gepauzeerd.")
    with transaction.atomic():
        schedule.paused_until = None
        oud = schedule.next_run_date
        try:
            nieuw = eerste_dag_na_hervatten(schedule)
        except GeenStartdagError:
            nieuw = oud
        schedule.next_run_date = min(nieuw, oud)
        schedule.save(update_fields=["paused_until", "next_run_date", "updated_at"])
        if schedule.next_run_date != oud:
            log_next_run_date_changed(
                schedule=schedule,
                old_date=oud,
                new_date=schedule.next_run_date,
                actor_user=actor_user,
                actor_type=actor_type or ActorType.SYSTEM,
            )
        _log_schedule_activity(schedule, actor_user, "recurring_schedule_resumed")
    return schedule


def stop_schedule(
    schedule: OrderSchedule,
    *,
    actor_user: Any | None = None,
    mandaat_reden: str = "klant",
    annuleer_klaarstaande: bool = False,
    verwacht_vervalt: list[str] | None = None,
) -> OrderSchedule:
    """Stop schedule permanent (soft-delete via is_active=False).

    Waarheids-contract: de herhaling komt uit als gestopt, dus ``is_active`` en
    ``awaiting_confirmation`` allebei False. Stond hij te wachten op een
    machtiging, dan wordt die aanvraag ook ingetrokken: een gestopte herhaling
    mag niet later alsnog via de bevestiglink tot leven komen. De check gaat
    bewust op ``awaiting_confirmation`` en niet op de betaalwijze; juist die
    heuristiek maakte gestopt en wachtend ononderscheidbaar.

    Een lopende incasso-herhaling raakt de machtiging niet kwijt. Daar kunnen
    nog openstaande facturen aan hangen die geincasseerd moeten worden.

    ``mandaat_reden`` bepaalt alleen welke mail de klant krijgt als de aanvraag
    daadwerkelijk wordt ingetrokken: hij deed het zelf, of de termijn liep af
    (``recurring_orders.services.mandate_switch.REDEN_*``).
    """
    from recurring_orders.services.extra_lines import remove_extra_lines_for_stop
    from recurring_orders.services.mandate_switch import withdraw_mandate_request
    from recurring_orders.services.stop_levering import annuleer_klaarstaande_bij_stop

    if annuleer_klaarstaande and verwacht_vervalt is not None:
        # De stop-bevestiging noemde deze bestellingen; is dat intussen anders, niets doen.
        from recurring_orders.services.levering import VERANDERD_MELDING, LeveringVeranderdError
        from recurring_orders.services.stop_levering import klaarstaande_bij_stop

        vervalt, _door = klaarstaande_bij_stop(schedule)
        if sorted(o.order_number or "" for o in vervalt) != sorted(verwacht_vervalt):
            raise LeveringVeranderdError(gettext(VERANDERD_MELDING))
    # Eén transactie: de stopmail (on_commit) gaat pas weg als ook het annuleren
    # gedaan is, anders noemt hij een vervallen bestelling "gaat nog door" (koude
    # blik 4 okt, bevinding B).
    with transaction.atomic():
        stond_te_wachten = schedule.awaiting_confirmation
        schedule.is_active = False
        schedule.awaiting_confirmation = False
        schedule.save(update_fields=["is_active", "awaiting_confirmation", "updated_at"])
        if stond_te_wachten:
            withdraw_mandate_request(schedule, actor=actor_user, reden=mandaat_reden)
        else:
            # Een ingetrokken aanvraag krijgt al de intrekmail; geen tweede mail.
            _enqueue_schedule_stopped(schedule)
        # Klaarstaande bestellingen vóór de cutoff vervallen mee (beslissing 6, 29 sep),
        # alleen als de klant dat in de stop-bevestiging zag. De backoffice toont die
        # bevestiging niet, dus daar blijven ze staan (de stopmail noemt ze dan).
        if annuleer_klaarstaande:
            annuleer_klaarstaande_bij_stop(schedule, actor_user)
        # Eenmalige extra's hangen aan "de volgende keer"; die komt niet meer.
        remove_extra_lines_for_stop(schedule, actor_user)
        _log_schedule_activity(schedule, actor_user, "recurring_schedule_stopped")
    return schedule
