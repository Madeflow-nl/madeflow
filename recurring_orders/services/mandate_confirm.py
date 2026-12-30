"""Wat er gebeurt als de klant op "Bevestig" drukt.

De klant ziet een kaart, vinkt de belofte aan en drukt op de knop. Vanaf daar:
vastleggen wat hij bevestigde, een Mollie-klant zorgen, de eerste bestelling
aanmaken voor de eerste haalbare afhaaldag, en een iDEAL-betaling starten met
``sequenceType: first``. Die betaling is de machtiging; hij wordt pas geldig als
Mollie hem betaald meldt (COMMIT_7).

Eigen module naast ``mandate.py``: dat bestand gaat over de aanvraag door de
bakker, dit over de bevestiging door de klant. Samen zouden ze ruim over de
400 regels gaan.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from django.conf import settings
from django.db import transaction
from django.utils import timezone, translation
from django.utils.translation import gettext, gettext_noop
from mollie.api.error import Error as MollieError

from accounts.utils import account_for_customer
from core.language_policy import normalize_language
from core.logging import get_logger
from core.services.host_urls import host_url
from orders.models import Order, OrderCreatedVia
from orders.services.order_create import OrderLineInput, create_order
from payments.models import DirectDebitMandate
from payments.services_direct_debit import ensure_mollie_customer
from recurring_orders.models import ScheduleOrderLink
from recurring_orders.services.consent import getoonde_taal
from recurring_orders.services.fulfilment_kwargs import fulfilment_kwargs_for_template
from recurring_orders.services.mandate import log_mandate_activity
from recurring_orders.services.mandate_invite import make_mandate_return_token
from recurring_orders.services.mandate_overview import (
    build_mandate_overview,
    first_confirmable_run_date,
    format_amount,
)
from recurring_orders.services.schedule_state import schedule_state

if TYPE_CHECKING:
    from recurring_orders.models import OrderSchedule

logger = get_logger(__name__)

#: Order-statussen waarna een nieuwe poging nodig is: de vorige eerste
#: bestelling komt er niet meer.
_DEAD_ORDER_STATUSES = frozenset({"cancelled", "failed", "refunded"})

RESULT_OK = "ok"
RESULT_ALREADY_CONFIRMED = "already_confirmed"
#: De aanvraag is ingetrokken of de herhaling is gestopt: er valt niets meer te
#: bevestigen. De pagina toont dezelfde neutrale tekst als bij elke andere
#: weigering; het aparte antwoord staat alleen in de log.
RESULT_WITHDRAWN = "withdrawn"
RESULT_NO_DATE = "no_date"
RESULT_ZERO_AMOUNT = "zero_amount"
RESULT_ERROR = "error"

#: De belofte op de bevestigpagina, in de taal van het scherm. Het bewijs bewaart precies deze
#: zin, met naam en taal (61T030). Wijzig je de zin, verhoog dan de versie.
MANDATE_PROMISE = gettext_noop(
    "Ik geef %(bakkerij)s toestemming om de bedragen van mijn vaste bestelling "
    "automatisch af te schrijven."
)
MANDATE_PROMISE_VERSION = "2026-11-18"


def mandate_promise_text(tenant: object) -> str:
    """De belofte zoals de klant hem leest: actieve taal, met de naam van de bakkerij."""
    return gettext(MANDATE_PROMISE) % {"bakkerij": getattr(tenant, "name", "")}


@dataclass(frozen=True)
class MandateConfirmResult:
    """Uitkomst van een bevestiging, in de woorden van de pagina."""

    status: str
    order: Order | None = None
    checkout_url: str = ""


def first_order_idempotency_key(mandate: DirectDebitMandate, attempt: int) -> uuid.UUID:
    """De sleutel van de eerste bestelling van deze poging.

    Deterministisch uit mandaat en pogingnummer: twee gelijktijdige kliks komen
    op dezelfde sleutel uit en leveren dus één bestelling. Een nieuwe poging
    (vorige bestelling geannuleerd of mislukt) krijgt een nieuw nummer en dus
    een nieuwe sleutel.
    """
    return uuid.uuid5(uuid.NAMESPACE_DNS, f"mandate-first:{mandate.pk}:{attempt}")


def _existing_first_order(mandate: DirectDebitMandate, attempt: int) -> Order | None:
    key = first_order_idempotency_key(mandate, attempt)
    order: Order | None = (
        Order.objects.for_tenant(mandate.tenant).filter(idempotency_key=key).first()
    )
    return order


def _link_first_order(schedule: OrderSchedule, run_date: date, order: Order) -> None:
    """Hang de eerste bestelling van deze poging aan de afhaaldag van de herhaling.

    Er is één link per (herhaling, afhaaldag). Staat daar nog de dode bestelling
    van een vorige poging, dan verhuist de link naar de nieuwe: anders ziet de
    klant de bestelling van die week niet in Mijn herhalingen en kan hij hem daar
    niet verzetten. Een link naar een levende bestelling blijft staan.
    """
    link, created = ScheduleOrderLink.objects.select_for_update().get_or_create(
        schedule=schedule,
        run_date=run_date,
        defaults={"order": order},
    )
    if created or link.order_id == order.pk:
        return
    if link.order.status in _DEAD_ORDER_STATUSES:
        link.order = order
        link.save(update_fields=["order"])


def _line_inputs(schedule: OrderSchedule, run_date: date) -> list[OrderLineInput]:
    """De regels van de eerste bestelling: die van `run_date` (`vaste_regels_voor`)."""
    from recurring_orders.services.regels_voor import vaste_regels_voor

    template = schedule.template
    if template is None:
        return []
    return [
        OrderLineInput(
            product_id=line.product_id,
            quantity=line.quantity,
            selected_option_ids=[
                int(item["id"])
                for item in (line.selected_options or [])
                if isinstance(item, dict) and str(item.get("id", "")).isdigit()
            ],
            custom_text=line.custom_text,
        )
        for line in vaste_regels_voor(template.lines.all(), run_date).regels
    ]


def _build_snapshot(mandate: DirectDebitMandate, run_date: object) -> dict[str, object]:
    """Leg vast wat de klant op dit moment las, niet wat later te herleiden is."""
    overview = build_mandate_overview(mandate)
    return {
        "bevestigd_op": timezone.now().isoformat(),
        "eerste_afhaaldag": str(run_date),
        "ritme": overview.ritme_label,
        # De sleutel heet historisch "afhaalpunt" en blijft zo, want oude
        # snapshots dragen hem al. De waarde is wat de klant las: bij bezorgen
        # het adres, bij afhalen het afhaalpunt.
        "afhaalpunt": overview.locatie_waarde,
        "fulfilment": overview.fulfilment_type,
        "periode": overview.period_label,
        "bedrag": format_amount(overview.total),
        "regels": [
            {
                "aantal": line.quantity,
                "naam": line.product_name,
                "bedrag": format_amount(line.amount) if line.amount is not None else "",
            }
            for line in overview.lines
        ],
        # De zin die de klant aanvinkte, zoals de pagina hem toonde (met naam), met versie en
        # taal (61T030). Oudere bewijzen dragen een zin zonder naam en tekst_taal "nl".
        "belofte": mandate_promise_text(mandate.tenant),
        "belofte_versie": MANDATE_PROMISE_VERSION,
        "tekst_taal": getoonde_taal(MANDATE_PROMISE),
        "taal": normalize_language(translation.get_language()) or "nl",
    }


def _bewijs_uit_checkout(mandate: DirectDebitMandate) -> bool:
    """Komt het bewijs van deze machtiging uit de checkout (COMMIT_61)?

    Dan is het de toestemming die de klant bij het afrekenen gaf, in de taal van toen.
    Die wordt nooit opnieuw opgebouwd in de taal van een later scherm.
    """
    from payments.services_direct_debit_checkout import is_checkout_first_payment

    payment = mandate.first_payment
    return (
        bool(mandate.confirmation_snapshot)
        and payment is not None
        and (is_checkout_first_payment(payment))
    )


def confirm_mandate_request(
    mandate: DirectDebitMandate,
    *,
    ip: str | None = None,
) -> MandateConfirmResult:
    """Bevestig de vaste bestelling en start de eerste iDEAL-betaling.

    Waarheids-contract:
    - Alleen een mandaat op ``pending`` wordt bevestigd; al het andere geeft
      ``already_confirmed`` zonder iets te muteren.
    - Een gestopte herhaling wordt nooit bevestigd (``withdrawn``): geen order,
      geen betaling, geen link. Anders zou een oude mail-link een ingetrokken of
      beeindigde bestelling alsnog tot leven wekken. Een herhaling die loopt of
      wacht mag wel: die eerste is de bakker die een lopende afspraak omzet naar
      incasso.
    - Er is precies één eerste bestelling per poging (deterministische
      idempotency-key). Twee gelijktijdige kliks leveren dezelfde bestelling en
      dezelfde betaling op; het mandaat wordt met ``select_for_update`` gepakt.
    - Is de vorige eerste bestelling geannuleerd of mislukt, dan gaat het
      pogingnummer omhoog en komt er een nieuwe bestelling.
    - Geen haalbare afhaaldag of een bedrag van nul: weigering, geen order en
      geen betaling. Een machtiging zonder betaling bestaat niet bij Mollie.
    - De machtiging wordt hier NIET geldig. Dat gebeurt pas als Mollie de
      betaling als betaald meldt (COMMIT_7).
    - Een Mollie-fout geeft ``error``; de bestelling blijft staan en wordt bij
      de volgende klik hergebruikt.
    """
    with transaction.atomic():
        locked = (
            # tenant-unscoped: herlees het mandaat dat load_mandate_invite via getekend token en tenant selecteerde.
            DirectDebitMandate.objects.select_for_update(of=("self",))
            .select_related("tenant", "customer", "customer__price_category", "schedule")
            .filter(pk=mandate.pk)
            .first()
        )
        if locked is None or locked.status != DirectDebitMandate.STATUS_PENDING:
            return MandateConfirmResult(status=RESULT_ALREADY_CONFIRMED)

        schedule = locked.schedule
        if schedule is None or schedule.template is None:
            return MandateConfirmResult(status=RESULT_NO_DATE)

        # Fail-closed vangnet naast de check in load_mandate_invite: wie hier
        # binnenkomt met een gestopte herhaling krijgt geen bestelling en geen
        # betaling. Een lopende herhaling die naar incasso is omgezet mag hier
        # wel doorheen: die staat op is_active=True en moet nog een machtiging
        # ophalen.
        if schedule_state(schedule).gestopt:
            logger.warning("mandate_confirm_withdrawn", mandate_id=locked.pk)
            return MandateConfirmResult(status=RESULT_WITHDRAWN)

        run_date = first_confirmable_run_date(schedule)
        if run_date is None:
            return MandateConfirmResult(status=RESULT_NO_DATE)

        overview = build_mandate_overview(locked)
        if overview.total <= Decimal("0.00"):
            logger.warning("mandate_confirm_zero_amount", mandate_id=locked.pk)
            return MandateConfirmResult(status=RESULT_ZERO_AMOUNT)

        order = _existing_first_order(locked, locked.attempt)
        if order is not None and order.status in _DEAD_ORDER_STATUSES:
            locked.attempt += 1
            locked.save(update_fields=["attempt", "updated_at"])
            order = None

        if not _bewijs_uit_checkout(locked):
            locked.confirmation_snapshot = _build_snapshot(locked, run_date)
            locked.confirmed_ip = ip or None
            locked.save(update_fields=["confirmation_snapshot", "confirmed_ip", "updated_at"])

        if order is None:
            order, _token = create_order(
                customer=locked.customer,
                account=account_for_customer(locked.customer),
                lines=_line_inputs(schedule, run_date),
                payment_method="mollie",
                tenant=locked.tenant,
                price_category_slug=locked.customer.effective_price_category_slug,
                # Zelfde bron als de generator: afhalen of bezorgen, met de datum,
                # de locatie en het adres die daarbij horen.
                **fulfilment_kwargs_for_template(schedule.template, run_date),
                notes=schedule.template.notes,
                idempotency_key=str(first_order_idempotency_key(locked, locked.attempt)),
                skip_capacity_check=False,
                created_via=OrderCreatedVia.RECURRING_CRON,
                # COMMIT_58: zelfde taalbron als de generator.
                recorded_language=schedule.language,
            )
            _link_first_order(schedule, run_date, order)
            log_mandate_activity(locked, None, "recurring_mandate_confirmed_by_customer")

        mollie_customer_id = ensure_mollie_customer(locked.customer, locked.tenant)

    return _start_first_payment(locked, order, mollie_customer_id)


def _start_first_payment(
    mandate: DirectDebitMandate,
    order: Order,
    mollie_customer_id: str,
) -> MandateConfirmResult:
    """Start (of hergebruik) de iDEAL-betaling die de machtiging oplevert.

    Buiten de transactie: een netwerk-call hoort niet in een open transactie te
    hangen. Bestaat er al een openstaande betaling voor deze bestelling, dan
    krijgt de klant diezelfde betaallink terug (dubbelklik-pad).
    """
    from payments.services import PaymentService

    service = PaymentService(tenant=mandate.tenant)

    bestaande_url = service.get_pending_checkout_url(order)
    if bestaande_url:
        return MandateConfirmResult(status=RESULT_OK, order=order, checkout_url=bestaande_url)

    shop_domain = mandate.tenant.get_shop_domain()
    base = host_url(shop_domain) if shop_domain else settings.SITE_URL.rstrip("/")
    webhook_url = f"{base}/api/payments/webhook/"
    # Ondertekend token, geen oplopend id: de terugkeerpagina doet een
    # Mollie-call, dus een opsombare URL is een gratis rem-loos pad.
    terugkeer = make_mandate_return_token(mandate)
    redirect_url = f"{base}/herhaling/bevestigd/{terugkeer}/"

    try:
        payment, checkout_url = service.create_payment(
            order=order,
            redirect_url=redirect_url,
            webhook_url=webhook_url,
            description=f"Eerste bestelling {mandate.tenant.name}",
            sequence_type="first",
            mollie_customer_id=mollie_customer_id,
            method="ideal",
        )
    except (MollieError, ValueError):
        logger.exception("mandate_first_payment_failed", mandate_id=mandate.pk)
        return MandateConfirmResult(status=RESULT_ERROR, order=order)

    mandate.first_payment = payment
    mandate.save(update_fields=["first_payment", "updated_at"])
    return MandateConfirmResult(status=RESULT_OK, order=order, checkout_url=checkout_url)
